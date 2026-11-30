from transharness.runtime.api import Plugin, Event, Effect
import re
import json

INTERVENTION = "Before submitting, re-read the task's explicit acceptance criteria. Where it names exact error strings, status codes, route or parameter names, permissions, or edge cases, those words override analogous existing code or guessed upstream behavior. Verify the implementation and your tests use exactly those values; a passing test only confirms the expectations it encodes. Fix implementation mismatches, then stop."

PASS_SUMMARY = re.compile(
    r"(?:\b[1-9]\d*\s+(?:passing|passed)\b"
    r"|\ball\s+tests?\s+passed\b|\bOK\s*\(|\bPASSED\b)",
    re.IGNORECASE,
)
FAIL_SUMMARY = re.compile(
    r"(?:\b[1-9]\d*\s+(?:failing|failed)\b"
    r"|\bFAILED\b|\bpanic:\s|AssertionError|Traceback \(most recent call last\))",
    re.IGNORECASE,
)
PATH_TOKEN = re.compile(
    r"[A-Za-z0-9_./-]+\.(?:py|js|mjs|cjs|ts|tsx|jsx|java|kt|go|rb|rs|c|cc|cpp|h|hpp"
    r"|cs|php|swift|scala|lua|pl|sh|bash|yaml|yml|json|toml|cfg|ini|md|html|css|scss"
    r"|sql|xml|vue|svelte|txt|tpl|lock)"
)
REDIRECT = re.compile(r"(?<![0-9&])>>?\s*([A-Za-z0-9_./-]+)")
SCRATCH_PREFIXES = ("/tmp/", "/dev/", "/proc/", "/var/tmp/", "/work/out/")


def command_of(record):
    try:
        value = record.args["command"]
    except Exception:
        return ""
    if isinstance(value, str):
        return value
    return ""


def output_of(record):
    text = record.observation
    try:
        value = json.loads(text)
    except Exception:
        value = None
    if isinstance(value, dict):
        output = value.get("output")
        if isinstance(output, str):
            return output
        head = value.get("output_head") or ""
        tail = value.get("output_tail") or ""
        if isinstance(head, str) and isinstance(tail, str):
            return head + "\n" + tail
    if isinstance(text, str):
        return text
    return ""


def is_scratch(path):
    clean = path.strip("'\"")
    if clean.startswith(SCRATCH_PREFIXES):
        return True
    if clean.startswith("tmp/"):
        return True
    return False


def has_repo_write(cmd):
    low = cmd.lower()
    marker = (
        "write_text(" in cmd or ".write(" in cmd or ".write_text(" in cmd
        or "sed -i" in low or "tee " in low or "apply_patch" in low
        or "git apply" in low or "patch -p" in low or "perl -pi" in low
        or "ruby -i" in low
        or ("open(" in cmd and ("'w'" in cmd or '"w"' in cmd))
    )
    if marker:
        for match in PATH_TOKEN.finditer(cmd):
            if not is_scratch(match.group(0)):
                return True
    for match in REDIRECT.finditer(cmd):
        if not is_scratch(match.group(1)):
            return True
    return False


def passing_check_after_edit(history):
    edited = False
    for record in history:
        command = command_of(record)
        if has_repo_write(command):
            edited = True
        if not edited:
            continue
        output = output_of(record)
        if PASS_SUMMARY.search(output) and not FAIL_SUMMARY.search(output):
            return True
    return False


class Candidate(Plugin):
    def __init__(self):
        super().__init__("audit-explicit-criteria-before-submit", "completion", INTERVENTION)

    def on_event(self, event: Event):
        if event.phase != "before_submit":
            return None
        if passing_check_after_edit(event.history):
            return Effect("message", INTERVENTION)
        return None


def create():
    return Candidate()
