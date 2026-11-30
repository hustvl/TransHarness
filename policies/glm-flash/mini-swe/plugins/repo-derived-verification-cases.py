"""Agent-loop patch: anchor the verification case list in the repository, not in the plan.

The recorded runs verified a change with a private reproduction script whose cases were
copied from the agent's own implementation plan, so the case the plan did not name (an
input absent entirely) and the sibling function the plan excluded were never tested, and a
green run of that script closed the verification. This plugin states the working rule once
at session start, and repeats it once at the moment the run first reads a passing check
after it has changed files, which is where the plan silently becomes the specification.
"""
import re

from transharness.runtime.api import Effect, Event, Plugin

INTERVENTION = (
    "Before trusting a passing check, build the case list from the repository, not "
    "from your plan: read the existing tests and every caller and sibling of "
    "the code you changed, and add the extremes your plan omits - above all the "
    "input missing entirely (no argument, null, empty) - then hold each case to the behaviour required."
)

# A command that writes or rewrites a file, told from its shape alone: an in-place sed, a
# tee into a file, a script that opens a path for writing or appending, a generated patch
# applied. Mini has no separate write tool, so this is the only signal there is.
EDIT = re.compile(
    r"\bsed\s+-[a-zA-Z]*i"
    r"|\btee\s+(?:-a\s+)?[\"']?[\w./~\-]"
    r"|\bopen\s*\([^)]*['\"][wax][b+x]?['\"]"
    r"|\bwrite_text\(|\bwrite_bytes\("
    r"|writeFileSync\("
    r"|\bgit\s+apply\b"
    r"|\bpatch\s+-[pP]\d"
)

# A heredoc fed to a command that redirects into a file (`cat <<'EOF' > path`, and the
# reverse order `cat > path <<'EOF'`). The marker must also close on a line of its own
# later in the command, so a shift operator or a diff hunk is not read as a write.
HEREDOC_START = re.compile(r"<<-?\s*['\"]?([A-Za-z_][\w-]*)['\"]?")
REDIRECT = re.compile(r">{1,2}\s*[\"']?[\w./~\-]")

# A path inside a test directory: changing such a file is not changing the code the task is
# about (agents routinely bump a mock's timeout for a local run).
TEST_DIR = re.compile(
    r"(?:^|[\s'\"/(=,])(?:\.{0,2}/)?(?:test|tests|spec|specs|__tests__|e2e|features)/"
)

# A summary a test runner prints for a run it finished, with no failure count in it.
# The forms are mocha/jest ("N passing"), pytest/rust ("N passed"), go ("ok <pkg> <time>"),
# and the junit/ant ("Tests run: N, Failures: 0, Errors: 0") families.
GREEN = re.compile(
    r"\b\d+\s+(?:passing|passed)\b"
    r"|\ball tests passed\b"
    r"|\bOK \("
    r"|^ok\s+\S+\s+[\d.]+s?\s*$"
    r"|Tests run: \d+, Failures: 0, Errors: 0"
    , re.MULTILINE
)
FAILURES = re.compile(
    r"\b[1-9]\d*\s+(?:failing|failed)\b"
    r"|\bFailures?:\s*[1-9]"
    r"|AssertionError|Traceback|\bFAIL\b"
)


def top_level_segments(command):
    """Each shell command of the line with its offset, split outside quoted strings."""
    segments = []
    start = 0
    quote = ""
    index = 0
    length = len(command)
    while index < length:
        char = command[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char in "\n;|&":
            segments.append((start, command[start:index]))
            while index + 1 < length and command[index + 1] in "|&":
                index += 1
            start = index + 1
        index += 1
    segments.append((start, command[start:]))
    return segments


def is_edit(command):
    """True when any command of the line writes a file outside a test directory."""
    for start, segment in top_level_segments(command):
        if TEST_DIR.search(segment):
            continue
        if EDIT.search(segment):
            return True
        marker = HEREDOC_START.search(segment)
        if marker and REDIRECT.search(segment) and re.search(
                r"(?m)^[ \t]*" + re.escape(marker.group(1)) + r"[ \t]*$",
                command[marker.start() + start:]):
            return True
    return False


def edited_then_green(history, edits):
    """True once a failure-free runner summary follows a command that changed a file."""
    seen_edit = False
    for record in history:
        command = record.args.get("command", "")
        if command not in edits:
            edits[command] = is_edit(command)
        if edits[command]:
            seen_edit = True
        elif seen_edit and record.ok and GREEN.search(record.observation) \
                and not FAILURES.search(record.observation):
            return True
    return False


class Candidate(Plugin):
    def __init__(self):
        super().__init__("repo-derived-verification-cases", "agent_loop", INTERVENTION)
        self.sent_at_start = False
        self.sent_before_step = False
        self.edits = {}

    def on_event(self, event: Event):
        if event.phase == "session_start" and not self.sent_at_start:
            self.sent_at_start = True
            return Effect("message", INTERVENTION)
        if event.phase == "before_query" and not self.sent_before_step \
                and edited_then_green(event.history, self.edits):
            self.sent_before_step = True
            return Effect("message", INTERVENTION)
        return None


def create():
    return Candidate()
