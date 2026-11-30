"""Agent-loop patch: end a read-only survey with a first draft change on disk."""
import re

from transharness.runtime.api import Effect, Plugin

INTERVENTION = (
    "If this task still needs a change that is not yet in the repository, write your "
    "best-effort version of it now: a session can be cut off by its time budget at any "
    "moment, and work never written to disk counts as nothing. Then let running code "
    "settle what reading cannot, and revise the draft in place."
)

# Discards that carry no content: sending stderr to a sink is not a change to the work.
SINKS = re.compile(r"\d*\s*>&{1,2}\s*(?:/dev/\w+|\d+)|\d+>\s*/dev/\w+")

# Anything in a call that creates or alters a file, in whatever shell or tool dialect.
MODIFIES = re.compile(
    r"""
      >>                                                  # append redirect
    | (?<![=<>!\-])>(?![=&])                              # output redirect
    | \btee\b
    | \b(?:sed|perl)\s+-\S*i                              # in-place rewriting
    | \b(?:patch|apply_patch|truncate|install|touch|mkdir|rmdir|rm|ln|chmod|chown)\b
    | \b(?:vim|vi|nano|emacs|jed)\b
    | \bopen\s*\([^()\n]*['\"][wax+]                      # file opened for writing
    | \b(?:write_text|write_bytes|writeFileSync|savefig)\b
    | \b(?:write_file|create_file|edit_file|str_replace|multi_edit|notebook_edit)\b
    """,
    re.X | re.I,
)


def alters_files(history):
    """True once any call of the run has created or altered a file."""
    for record in history:
        # The call's text: tool name plus its arguments, whatever their shape or dialect.
        if MODIFIES.search(SINKS.sub(" ", f"{record.tool} {record.args}")):
            return True
    return False


class DraftThenVerify(Plugin):
    """Steers a run that has only ever inspected toward a first written change."""

    def __init__(self):
        Plugin.__init__(self, "draft-then-verify", "agent_loop", INTERVENTION)
        self.acted = 0

    def on_event(self, event):
        if event.phase != "before_query" or self.acted >= 2:
            return None
        steps = 0
        for record in event.history:
            steps += 1
        if steps < 12 * (self.acted + 1) or alters_files(event.history):
            return None
        self.acted += 1
        return Effect("message", self.intervention)


def create():
    return DraftThenVerify()
