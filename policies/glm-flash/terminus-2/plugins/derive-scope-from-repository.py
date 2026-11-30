"""Session-start working rule: derive a requirement's scope from the repository.

The losing run of the pair scoped a requirement by the single example call named in the
task statement ("Requirements only raw") and by whether a visible test covered a path
("No GET default. Fine"), so it left a sibling endpoint of the same requirement class
unguarded and changed the behavior of an entry point the task never named. The winning
run enumerated the class in the repository and read the touched path's declared contract.
This plugin states that working rule once, at session start, before any planning
decision, for any task in any language or repository.
"""
from transharness.runtime.api import Effect, Plugin

NAME = "derive-scope-from-repository"
TEXT = (
    "Requirements can describe a whole class of code paths; examples name only one. "
    "Derive scope from the requirement: search the repository for every member of that "
    "class and every caller of what you change, check each, and when a change alters "
    "behavior on a path the task never names, read that path's declared contract first."
)


class ScopeFromRepository(Plugin):
    """One message at session start; the start itself is the trigger."""

    sent = False

    def on_event(self, event):
        if event.phase == "session_start" and not self.sent:
            self.sent = True
            return Effect("message", TEXT)
        return None


def create():
    return ScopeFromRepository(name=NAME, slot="agent_loop", intervention=TEXT)
