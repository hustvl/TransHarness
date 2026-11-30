"""One-shot pre-submission audit of rejection-condition scope."""
from transharness.runtime.api import Plugin, Effect


INTERVENTION = "If you added a rejection or error condition, audit its scope before final confirmation. Compare it with the task's stated valid-input classes and malformed-input boundary, using concrete examples. Check whether it rejects a valid input because of a property the task never excludes, or is broader than the malformed class. Correct only a supported overbroad rejection, narrowing it to genuinely malformed inputs. If the condition is task-grounded, keep it and preserve all correct work. Do not change tests or expectations unless the task explicitly requires it."


class Candidate(Plugin):
    """Schedule one conditional scope audit at the native completion boundary."""

    def __init__(self):
        super().__init__("rejection-scope-audit", "completion", INTERVENTION)
        self.scheduled = False

    def on_event(self, event):
        if event.phase != "before_submit":
            return None
        if self.scheduled:
            return None
        has_terminal_batch = False
        for record in event.history:
            if record.tool == "terminal_batch":
                has_terminal_batch = True
                break
        if not has_terminal_batch:
            return None
        self.scheduled = True
        return Effect("message", self.intervention)


def create():
    return Candidate()
