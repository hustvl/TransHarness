"""agent_loop patch: break a silent wait loop before the next empty poll.

A reply whose every command is an empty keystroke is a pure wait: nothing is sent to
the terminal, so the step only buys time. Two such steps in a row mean a slow job is
holding the single persistent terminal and the agent is paying one model step per poll
for no information, instead of changing how the command runs.
"""
from transharness.runtime.api import Effect, Plugin

INTERVENTION = "Two waits in a row produced nothing new: a slow job holds the terminal, and silence does not tell you whether it is running, stuck, or finished. If it may take minutes, interrupt it and rerun it in the background with output redirected to a log file, then continue the task and check that log with cheap commands."

NAME = "silent-wait-loop"
SLOT = "agent_loop"
_UNKNOWN = "\x00"


def _keystrokes_of(record):
    """Keystroke strings of one recorded action, whatever argument shape the harness uses."""
    args = record.args
    if not args:
        return []
    try:
        batch = args.get("commands")
    except AttributeError:
        batch = None
    if batch is None:
        try:
            single = args.get("keystrokes")
        except AttributeError:
            single = None
        return [single] if isinstance(single, str) else []
    if not isinstance(batch, (list, tuple)):
        return []
    keys = []
    for item in batch:
        try:
            value = item.get("keystrokes", "")
        except AttributeError:
            return []
        keys.append(value if isinstance(value, str) else _UNKNOWN)
    return keys


def _is_pure_wait(record):
    """True when the action sent nothing to the terminal and only waited."""
    keys = _keystrokes_of(record)
    return bool(keys) and all(key == "" for key in keys)


def _waiting_loop(history):
    """True when the run just spent two consecutive actions waiting instead of acting."""
    if len(history) < 2:
        return False
    return _is_pure_wait(history[-1]) and _is_pure_wait(history[-2])


class SilentWaitLoop(Plugin):
    def __init__(self):
        Plugin.__init__(self, NAME, SLOT, INTERVENTION)
        self.sent = False

    def on_event(self, event):
        if self.sent or event.phase != "before_query":
            return None
        if _waiting_loop(event.history):
            self.sent = True
            return Effect("message", INTERVENTION)
        return None


def create():
    return SilentWaitLoop()
