import re

from transharness.runtime.api import Plugin, Event, Effect

INTERVENTION = (
    "Existing tests, specs, snapshots, or fixtures are evidence about intended behavior. "
    "If your edits would change one, run its focused test and compare every mismatch "
    "with the task's explicit requirements. A checked-in test may be stale: do not "
    "edit tests or revert required behavior merely to make it pass."
)

READ_VERB = re.compile(
    r"^\s*(?:(?:timeout|nice|time)\s+\S+\s+)?(?:sudo\s+)?"
    r"(?:cat|head|tail|less|more|nl|bat|sed|grep|rg|awk|cut|tac|strings|xxd|od)\b"
)

TEST_EVIDENCE = re.compile(
    r"(?i)(?:"
    r"[^\s'\";&|]*(?:/|^)(?:tests?|__tests__|specs?|__snapshots__|fixtures?|testdata)/[^\s'\";&|]+"
    r"|[^\s'\";&|]*\.snap\b"
    r"|[^\s'\";&|]*\.(?:test|spec)\.[A-Za-z0-9]+"
    r"|[^\s'\";&|]*[-_](?:test|spec)\.[A-Za-z0-9]+"
    r"|[^\s'\";&|]*_test\.(?:py|go|rb|rs|java|cs|kt|swift|c|cpp)"
    r"|[^\s'\";&|]*test_[^\s/'\";&|]+\.py"
    r"|[^\s'\";&|]*Tests?\.(?:java|cs|kt|swift)"
    r"|[^\s'\";&|]*_spec\.rb"
    r"|[^\s'\";&|]*\.feature"
    r")"
)

WRITE_MARKERS = (
    ".write_text(",
    "write_text(",
    "writefilesync(",
    "writefile(",
    "sed -i",
    "sed -i'",
    "perl -pi",
    "perl -i",
    "git apply",
    "apply_patch",
    "prettier --write",
    "truncate -s",
)

QUOTED_PATH = re.compile(r"['\"]([^'\"]+)['\"]")
REDIRECT = re.compile(r"(?<![0-9&=<>])>>?\s*([^\s;&|'\"{}()]+)")


def command_text(record):
    if record.tool != "bash":
        return ""
    return str(record.args.get("command", ""))


def is_scratch_or_device(path):
    low = path.lower()
    return (
        low.startswith("/tmp/")
        or low.startswith("/dev/")
        or low.startswith("/proc/")
        or low.startswith("http://")
        or low.startswith("https://")
    )


def writes_repository(text):
    low = text.lower()
    marker = ""
    for candidate in WRITE_MARKERS:
        if candidate in low:
            marker = candidate
            break
    if marker:
        if marker in ("git apply", "apply_patch", "prettier --write"):
            return True
        wrote_elsewhere = False
        for token in QUOTED_PATH.findall(text):
            token = token.strip()
            if not token or " " in token or "\t" in token:
                continue
            if "://" in token:
                continue
            if is_scratch_or_device(token):
                wrote_elsewhere = True
                continue
            if "/" in token or "." in token:
                return True
        if marker in ("sed -i", "sed -i'", "perl -pi", "perl -i") and not wrote_elsewhere:
            return True
    for target in REDIRECT.findall(text):
        if target.startswith("&") or target.isdigit():
            continue
        if not is_scratch_or_device(target):
            return True
    return False


def reads_test_evidence(text):
    for segment in re.split(r"(?:&&|\|\||;|\n|\|)", text):
        segment = re.sub(r"\d?>\s*/dev/null", "", segment)
        segment = re.sub(r"\d?>&\d", "", segment)
        if not segment.strip():
            continue
        if ">" in segment:
            continue
        if re.search(r"\bsed\s+-i\b|\bperl\s+-[^\s]*i\b", segment):
            continue
        if not READ_VERB.match(segment):
            continue
        if TEST_EVIDENCE.search(segment):
            return True
    return False


class Candidate(Plugin):
    def __init__(self):
        super().__init__("reconcile-existing-test-expectations", "observation", INTERVENTION)
        self.sent = False

    def on_event(self, event: Event):
        if event.phase != "after_action" or not event.ok or self.sent:
            return None
        if event.tool != "bash":
            return None
        if not reads_test_evidence(str(event.args.get("command", ""))):
            return None
        edited = False
        for record in event.history:
            if writes_repository(command_text(record)):
                edited = True
                break
        if not edited:
            return None
        self.sent = True
        return Effect("message", INTERVENTION)


def create():
    return Candidate()
