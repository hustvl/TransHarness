"""Tell the agent when a terminal screen may predate its last command's output.

Native Terminus2 sends keystrokes, waits the requested seconds and returns one
screen snapshot, and it reports no shell return code. A command that is still
printing therefore leaves a screen with no trailing shell prompt, and output
that has not arrived yet looks exactly like "this command printed nothing".
The reminder is shown before the model step that has to interpret such a screen,
so the agent polls and reads the finished output instead of acting on an absence.
"""
import re

from transharness.runtime.api import Effect, Plugin

NAME = "stale-screen-wait"

INTERVENTION = (
    "That screen may be a snapshot taken before your last command finished, and the "
    "terminal reports no exit status. If it does not end at a fresh shell prompt, send "
    "empty keystrokes with a short duration and read the complete output before "
    "concluding that a command produced nothing or failed."
)

# A shell prompt is a short line ending in "#" or "$", optionally trailed by blanks.
PROMPT = re.compile(r"[#$] *$")
PROMPT_MAX_CHARS = 200


def _field(mapping, key):
    try:
        return mapping[key]
    except (KeyError, IndexError, TypeError):
        return None


def _ends_at_prompt(observation):
    text = observation.rstrip()
    if not text:
        return False
    last = text.splitlines()[-1]
    return len(last) <= PROMPT_MAX_CHARS and bool(PROMPT.search(last))


def _submitted_commands(args):
    commands = _field(args, "commands")
    if not commands:
        return False
    for command in commands:
        keystrokes = _field(command, "keystrokes")
        if isinstance(keystrokes, str) and keystrokes.strip():
            return True
    return False


class StaleScreenWait(Plugin):
    """agent_loop plugin for the step that must interpret a lagging screen."""

    # Armed while a fresh prompt has been seen since the last reminder, so one
    # long-running command is reminded about once instead of at every poll.
    # Per-run instance state: every fire rebinds it on the instance.
    armed = True

    def on_event(self, event):
        if event.phase != "before_query" or not event.history:
            return None
        last = event.history[-1]
        if _ends_at_prompt(last.observation):
            self.armed = True
            return None
        if last.tool != "terminal_batch" or not _submitted_commands(last.args):
            return None
        if not self.armed:
            return None
        self.armed = False
        return Effect("message", self.intervention)


def create():
    return StaleScreenWait(NAME, "agent_loop", INTERVENTION)
