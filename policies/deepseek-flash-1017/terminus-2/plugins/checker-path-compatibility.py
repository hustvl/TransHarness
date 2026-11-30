from transharness.runtime.api import Plugin, Effect

_INTERVENTION = """Before finishing, revisit any conclusion that example inputs or edge-case behavior are compatible with a conditional checker. Re-inspect the checker's full control flow: distinguish checks of what was declared from assertions about the actual result; a declared error outcome does not by itself bypass a separate success assertion. Run the available check where possible. If evidence shows a mismatch, correct the inputs or state, or establish a genuine task/checker conflict; otherwise preserve verified work and leave tests unchanged unless the task requires otherwise."""


class Candidate(Plugin):
    def __init__(self):
        super().__init__("checker-path-compatibility", "completion", _INTERVENTION)
        self.scheduled = False

    def on_event(self, event):
        if self.scheduled or event.phase != "before_submit":
            return None
        if event.tool or event.args or not event.history:
            return None
        self.scheduled = True
        return Effect("message", self.intervention)


def create():
    return Candidate()
