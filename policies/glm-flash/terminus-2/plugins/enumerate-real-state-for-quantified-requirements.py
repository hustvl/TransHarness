"""Session-start working rule: cover every instance a quantified requirement demands.

Defect addressed (agent_loop, session_start): when a task text quantifies over a set of
artefacts ("all", "none left", "every case"), the agent built the set from the cases the text
names, refused to enumerate the real state as "not minimal" or as something the wording "does
not mention", and verified only with checks derived from that same enumeration. The harness
delivers the instruction verbatim at session start, so the counter-rule is delivered at session
start too.
"""
from transharness.runtime.api import Effect, Plugin

NAME = "enumerate-real-state-for-quantified-requirements"
SLOT = "agent_loop"
INTERVENTION = (
    "Minimal changes bounds code touched, not cases covered. "
    'When a requirement is quantified ("all", "none left", "every case"), its named cases do '
    "not bound the set: enumerate the set from the real state - list directories, keys, rows "
    "or call sites - keep to what the predicate covers, verify with a case it did not name."
)


class QuantifiedRule(Plugin):
    """Say the rule once, when the run starts; never again."""

    def __init__(self, name, slot, intervention):
        self.name = name
        self.slot = slot
        self.intervention = intervention
        self.sent = False

    def on_event(self, event):
        if event.phase == "session_start" and not self.sent:
            self.sent = True
            return Effect("message", self.intervention)
        return None


def create():
    return QuantifiedRule(name=NAME, slot=SLOT, intervention=INTERVENTION)
