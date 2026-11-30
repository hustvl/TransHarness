from transharness.runtime.api import Effect, Plugin


_INTERVENTION = (
    "Before finalizing, check whether your implementation parses records whose optional "
    "field can be empty. If so, inspect the task evidence and final code path that selects "
    "a layout, and test a known ordinary record plus a known empty-field record. Correct a "
    "path that rejects a valid ordinary value only because it is absent from an internal "
    "value set; preserve logic that determines the layout from unambiguous record evidence. "
    "Otherwise preserve the current work. Do not change tests or expectations."
)


class Candidate(Plugin):
    def __init__(self):
        super().__init__("final-record-layout-check", "completion", _INTERVENTION)

    def on_event(self, event):
        if event.phase != "before_submit":
            return None
        if not event.history:
            return None
        return Effect("message", self.intervention)


def create():
    return Candidate()
