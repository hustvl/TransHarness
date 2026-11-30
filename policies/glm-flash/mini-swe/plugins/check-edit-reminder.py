"""Speak up right after the agent edits a check that has been failing.

Losing runs do not only miss requirements; sometimes they answer a disagreement
between their own check and their own code by bending the check.  The moment that
can be recognised from the outside is a command that touches a check while a
recent run of that same check failed: the decision is made in the reasoning that
follows the result of that command, so the message has to arrive there.
"""
import re

from transharness.runtime.api import Effect, Plugin

INTERVENTION = (
    "You are editing a check that has been failing. Decide from the requirements, not from what "
    "the code just printed: re-derive the expected value first. If the requirements support the "
    "check, change the code instead. Change the check only where the requirements do not settle "
    "the value."
)

# Real file paths (at least one directory separator) in a command; used only to link a command
# to an earlier command about the same file.
PATH = re.compile(r"[A-Za-z0-9_.]+(?:/[A-Za-z0-9_.-]+)+\.[A-Za-z0-9]{1,8}")

# Sinks a command may write its output to, not files a check lives in.
SINKS = (".log", ".out", ".txt", ".err", ".tmp")

# A result that reports a failing check.  Only a nonzero count counts as one.
FAILS = re.compile(
    r"assertionerror|assertionfailed|assertionerr|\bfailing\b|\b[1-9]\d* (?:failing|failed)\b"
    r"|--- fail:|\bfailures: [1-9]|^\s*\d{1,2}\) |\u2717",
    re.IGNORECASE | re.MULTILINE,
)

# A command that changes a file rather than only reading or running one.
WRITES = ("<<", ">", "sed -i", "open(", "write_text", "tee ", "patch ", "install ", "cp ", "mv ")

# Wording that says the file being changed holds checks rather than code under test.
ASSERTS = ("assert", "expect(", "assertequal", "assertthat", "asserttrue", "t.run(", "describe(")

# Look this many earlier results back for the failing run of the same file.
WINDOW = 6
MAX_MESSAGES = 3
GAP = 3


def paths_of(text):
    found = set(PATH.findall(text.lower()))
    return set(path for path in found if not path.endswith(SINKS))


def failed_before(history, tool_step, paths):
    """True when a recent result reported a failing check on one of these files."""
    for record in history:
        if record.index < tool_step - WINDOW:
            continue
        if record.index >= tool_step:
            continue
        if not record.ok:
            continue
        if not FAILS.search(record.observation or ""):
            continue
        record_paths = paths_of(str(record.args.get("command", "") if record.args else ""))
        if record_paths & paths:
            return True
    return False


class Candidate(Plugin):
    def __init__(self):
        super().__init__("check-edit-reminder", "observation", INTERVENTION)
        self.sent = 0
        self.last_step = -10

    def on_event(self, event):
        if event.phase != "after_action" or not event.ok or self.sent >= MAX_MESSAGES:
            return None
        if event.tool_step - self.last_step < GAP:
            return None
        command = str(event.args.get("command", "") if event.args else "")
        low = command.lower()
        if not any(marker in low for marker in WRITES):
            return None
        if not any(marker in low for marker in ASSERTS):
            return None
        paths = paths_of(low)
        if not paths or not failed_before(event.history, event.tool_step, paths):
            return None
        self.sent += 1
        self.last_step = event.tool_step
        return Effect("message", INTERVENTION)


def create():
    return Candidate()
