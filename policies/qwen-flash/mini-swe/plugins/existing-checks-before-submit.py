"""Completion patch: before stopping, run the project's own checks that cover what was changed."""
import re

from transharness.runtime.api import Effect, Event, Plugin

INTERVENTION = (
    "Before you stop: you changed existing files. For each one, find and run the project's own checks that "
    "cover it, on the final state. Your reproduction script and the tests you assumed were relevant do not "
    "show that nothing else broke. If you deleted or stopped what those checks need, restore it. "
    "Repair any behavior you broke by accident."
)

# A call that rewrites content instead of only reading it: an in-place editor, or a read-then-write script.
IN_PLACE = re.compile(
    r"\bsed\s+(?:-\S+\s+)*-i|\bperl\s+-\S*i\S*|\bapply_patch\b|\bpatch\s+(?:-|<)|\btee\s+-a\b"
)
WRITE_CALL = re.compile(
    r"open\s*\([^()]*,\s*[\"'][wa]\+?[\"']|\.write_text\s*\(|\.writelines\s*\(|writeFileSync\s*\("
)
READ_CALL = re.compile(r"\.read\s*\(\s*\)|\.read_text\s*\(|\.readlines\s*\(|open\s*\([^()]*,\s*[\"']r")
# A file written out by redirection; stream redirects (`2>`, `>&2`, `>>`) are not captured.
REDIRECT_WRITE = re.compile(r"(?:^|[^0-9A-Za-z&<>])>\s*(?!&)([^\s;|&<>]+)")
# The usual entry points of a project's own checks, in any language or ecosystem.
CHECK_RUN = re.compile(
    r"\bpytest\b|\bnosetests\b|-m\s+unittest\b|\bnode\s+--test\b|\bdeno\s+test\b|\bbun\s+test\b|"
    r"\bmocha\b|\bjest\b|\bvitest\b|\bkarma\b|\brspec\b|\bphpunit\b|\bartisan\s+test\b|\brails\s+test\b|"
    r"\bprove\b|\bbats\b|\bctest\b|\bsbt\s+test\b|\bswift\s+test\b|\bgo\s+test\b|"
    r"\bcargo\s+test\b|\bdotnet\s+test\b|\bmix\s+test\b|"
    r"\bnpm\s+(?:run\s+)?test\b|\b(?:pnpm|yarn)\s+(?:run\s+)?test\b|"
    r"\b(?:make|gradle\w*|mvn)\b[^;&|\n]*\btest\b"
)
PATH_TOKEN = re.compile(r"[\w.+-]*[\w+@-]+/[\w./+-]*|[\w+@-]+\.\w{1,6}")
SCRATCH = ("/tmp", "/var/tmp", "/dev", "/proc", "/sys", "tmp/", "./tmp", "/scratch", "/cache")


class Candidate(Plugin):
    def __init__(self):
        super().__init__("existing-checks-before-submit", "completion", INTERVENTION)
        self.steered = False

    def on_event(self, event: Event):
        if event.phase != "before_submit" or self.steered:
            return None
        changed = False
        checked = False
        for record in event.history:
            command = record.args["command"] if "command" in record.args else ""
            if not isinstance(command, str) or not command:
                continue
            if not checked and CHECK_RUN.search(command):
                checked = True
            if not changed and self.rewrites_project_file(command):
                changed = True
            if changed and checked:
                break
        # The run changed project files and used the project's own checks; what those checks cover is
        # the obligation it can still have left unmet, and stopping is the last moment it can be met.
        if not (changed and checked):
            return None
        self.steered = True
        return Effect("message", self.intervention)

    def rewrites_project_file(self, command):
        """True when the call edits or writes content outside the scratch directories."""
        inplace = IN_PLACE.search(command) is not None
        read_write = bool(WRITE_CALL.search(command)) and bool(READ_CALL.search(command))
        if (inplace or read_write) and self.is_project_path(PATH_TOKEN.findall(command)):
            return True
        return self.is_project_path(REDIRECT_WRITE.findall(command))

    def is_project_path(self, tokens):
        for token in tokens:
            if token.startswith(SCRATCH) or token.startswith(("&", ">", "<", "|", "$", "%", "'", "\"", "=", "-")):
                continue
            if "/" in token or "." in token:
                return True
        return False


def create():
    return Candidate()
