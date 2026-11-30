"""Session-start rule: the task's requirement list is the specification.

The flaw this addresses: when a stated requirement needs something the code as it
exists cannot express (a missing field, type or symbol), the agent shrinks the
requirement instead of growing the code, justifies that with predictions it never
tests, and then verifies only the option it chose. The message is delivered once,
at session start, so it shapes every later decision instead of arriving after the
work is done. It contains nothing task-specific: no language, file or identifier.
"""

from transharness.runtime.api import Plugin, Event, Effect

INTERVENTION = (
    "Treat every explicit requirement in the task statement as something your change must "
    "satisfy. If the existing code or its types cannot express one, change the code so it can "
    "rather than dropping or reinterpreting it. Prefer the smallest such change, and check the "
    "result with the repository's own compiler and tests, not only a script you wrote."
)


class Candidate(Plugin):
    def __init__(self):
        super().__init__("requirements-are-the-spec", "agent_loop", INTERVENTION)
        self.sent = False

    def on_event(self, event: Event):
        # agent_loop, session-start form: the trigger is the start itself, so the rule is a
        # working rule for any task and is shown once, before the agent acts.
        if event.phase == "session_start" and not self.sent:
            self.sent = True
            return Effect("message", self.intervention)
        return None


def create():
    return Candidate()
