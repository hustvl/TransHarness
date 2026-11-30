"""Session-start working rule: the requirement's own wording is the acceptance test.

Slot: agent_loop. The message is added once, when the run starts (session_start) or, if a
target harness emits no start event, on the first model step while the run has done nothing
yet. It never replaces or removes anything.
"""

from transharness.runtime.api import Effect, Plugin

NAME = "requirement-wording-as-acceptance-test"

INTERVENTION = (
    "When a requirement states an exact behaviour, timing or mechanism, follow that wording "
    "rather than an idiom you consider equivalent. Derive the expected result of each check you "
    "write from the requirement text, not from what your change produces, and confirm each check "
    "can fail when a stated clause is unmet."
)


class RequirementWordingAsAcceptanceTest(Plugin):
    """Deliver the working rule once, before the agent designs a change or a check."""

    def __init__(self):
        super().__init__(NAME, "agent_loop", INTERVENTION)
        self.sent = False

    def on_event(self, event):
        if self.sent:
            return None
        if event.phase == "session_start" or (
            event.phase == "before_query" and not event.history
        ):
            self.sent = True
            return Effect("message", self.intervention)
        return None


def create():
    return RequirementWordingAsAcceptanceTest()
