"""Completion plugin: before the run stops, make it execute the behavior it changed."""
from transharness.runtime.api import Plugin, Event, Effect

INTERVENTION = "Before you stop: for each behavior your edits changed, run a check that exercises it against the files' final state. A case you only reasoned about, or that your check skipped or worked around, is untested. If it disagrees with what the task requires, fix the source; change the check only if it misreads the task."

# Generic shapes of a step that puts content into a file: in-place editors, heredoc-fed writers,
# patch appliers, and interpreter calls that open a file for writing. Process only, no run content.
WRITE_MARKERS = (
    "sed -i",
    "perl -pi",
    "perl -e",
    "tee ",
    "<<",
    "patch -p",
    "git apply",
    "awk -i",
    "truncate",
    "open(",
    "write_text",
    "writeFileSync",
    "fprintf",
    ">>",
)


def command_of(record):
    args = dict(record.args or {})
    return str(args.get("command", ""))


def edited_files(history):
    for record in history:
        command = command_of(record)
        for marker in WRITE_MARKERS:
            if marker in command:
                return True
    return None


class Candidate(Plugin):
    def __init__(self):
        super().__init__("run-requirement-checks-before-submit", "completion", INTERVENTION)

    def on_event(self, event: Event):
        if event.phase != "before_submit":
            return None
        if len(event.history) < 2:
            return None
        if not edited_files(event.history):
            return None
        return Effect("message", self.intervention)


def create():
    return Candidate()
