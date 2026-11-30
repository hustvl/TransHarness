"""Agent-loop gate for the native Terminus 2 target: a capture the shell had not finished.

The recorded failure was not in the feature logic.  Terminus 2 returns the terminal screen
captured after each command's own duration, so a capture can end before the command
finished, and nothing in the harness marks that.  In the losing run a 0.3 s grep came back
as a screen that stopped inside the preceding command's output; the agent read the missing
output as "no results", proposed completion on it, and when the real output arrived one
capture later it read the contradiction as confirmation and stopped.  The winning run's
policy at those same moments was to poll and re-read.

This plugin adds one user message before the model step that reads such a capture -- the
moment the false belief is formed -- asking for one poll and for reconciling a result that
contradicts a choice already made.  The text states the mechanism and the conditional
action rather than a claim about this screen, because the trigger can also hold while the
agent is waiting on purpose.

Target facts used (harness.md / plugin.md): before_action is tool ``bash_command`` with
args ``{keystrokes, duration}``; a recorded after_action history row is tool
``terminal_batch`` with args ``{commands: [{keystrokes, duration}, ...]}``, one shared
observation and returncode None.  Nothing here reads the task, files, process or
environment, and no task identifier, literal or code pattern from any run appears.
"""
import re

from transharness.runtime.api import Effect, Plugin

INTERVENTION = (
    "A capture can end before the shell prompt returns, so missing output "
    "is not an empty result. If output you expected is not on this screen, "
    "poll once with an empty keystroke and a longer duration, then read it "
    "again before you conclude. If the result contradicts a choice you made, "
    "resolve it rather than restate it."
)

# A line carrying nothing after the prompt character is a shell prompt: the command that
# produced this capture has finished.  Permissive on purpose -- a line of output that
# happens to end this way only costs the message, never a wrong conclusion.
PROMPT_LINE = re.compile(r"[#%>$]$")
MAX_PROMPT_LINE = 200


def prompt_returned(observation):
    """True when the capture holds a bare shell-prompt line."""
    for line in observation.splitlines():
        text = line.strip()
        if text and len(text) <= MAX_PROMPT_LINE and PROMPT_LINE.search(text):
            return True
    return False


def last_keystrokes(record):
    """Keystrokes of the last command the record ran, in either native argument shape.

    History rows are ``{commands: [{keystrokes, duration}, ...]}``; a replay may hand the
    raw single-call arguments ``{keystrokes, duration}`` instead.
    """
    args = record.args
    if not isinstance(args, dict):
        return None
    commands = args.get("commands")
    if isinstance(commands, list):
        if not commands:
            return None
        last = commands[-1]
        return last.get("keystrokes") if isinstance(last, dict) else None
    return args.get("keystrokes")


def already_polling(record):
    """True when the run's last sent action was an empty keystroke used only to wait.

    The message asks for exactly that poll, so it stays quiet while the agent is already
    waiting and speaks on captures that follow real work.
    """
    keystrokes = last_keystrokes(record)
    return isinstance(keystrokes, str) and not keystrokes.strip()


class IncompleteCapture(Plugin):
    """One message before the model step that reads a capture the shell had not finished."""

    def on_event(self, event):
        if event.phase != "before_query" or not event.history:
            return None
        last = event.history[-1]
        if last.tool != "terminal_batch" or already_polling(last):
            return None
        if prompt_returned(last.observation):
            return None
        return Effect("message", self.intervention)


def create():
    return IncompleteCapture("incomplete-capture", "agent_loop", INTERVENTION)
