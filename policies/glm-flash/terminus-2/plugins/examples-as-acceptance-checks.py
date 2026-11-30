"""Terminus2 agent_loop patch: the statement's examples are acceptance checks.

Slot agent_loop, session-start form. One working rule, delivered once on a fresh
run, before the agent acts. It addresses a recurring decision flaw: an agent can
resolve an ambiguous requirement by the shape of its own implementation, confirm
that reading with a script whose expectations it copied from the implementation,
and finish even though a requirement-listed example demonstrably fails. The rule
re-aims verification at the only ground truth the agent has - the statement.
"""

from transharness.runtime.api import Effect, Plugin

NAME = "examples-as-acceptance-checks"
INTERVENTION = "The task statement's examples are acceptance checks. For each, reproduce the behaviour it implies and compare it with what your code does, taking expected values from the statement rather than from your own implementation. If a listed example errors or disagrees with your reading, treat your interpretation as the first suspect and resolve the conflict before finishing."


class _StatementExamplesFirst(Plugin):
    """One working rule, stated once when the run starts."""

    def __init__(self) -> None:
        super().__init__(name=NAME, slot="agent_loop", intervention=INTERVENTION)
        self.delivered = False

    def on_event(self, event):
        if event.phase == "session_start" and not self.delivered:
            self.delivered = True
            return Effect("message", self.intervention)
        return None


def create():
    return _StatementExamplesFirst()
