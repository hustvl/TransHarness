import json
import re

from transharness.runtime.api import Effect, Event, Plugin

INTERVENTION = (
    "An empty or failed result may mean this try failed, not that the source is "
    "unreachable. Retry once with one thing changed: follow redirects, another host or "
    "mirror, a longer timeout, or a background run whose file you read. If you fall back "
    "to memory, say which values you recalled, not read; nothing you can run confirms them."
)

# Commands that reach for something outside the repository: any URL scheme, or a generic
# fetch/query tool. Deliberately generic; nothing here is taken from a particular run.
_OUTSIDE = re.compile(
    r"(?:[a-z][a-z0-9+.\-]*://"
    r"|\bcurl\b|\bwget\b|\bping\d?\b|\bdig\b|\bnslookup\b|\bgetent\b|\bresolvectl\b"
    r"|\bgit\s+(?:clone|fetch|ls-remote|pull|push)\b"
    r"|\bpip3?\s+(?:download|install)\b"
    r"|\bnpm\s+(?:install|ci|view|pack)\b"
    r"|\bapt(?:-get)?\s+(?:install|download|update)\b"
    r"|\bgo\s+(?:get|install)\b"
    r"|\bdocker\s+(?:pull|fetch)\b)",
    re.IGNORECASE,
)

# A result that tells the agent nothing about whether the source exists: silent success,
# or a kill on a command that had not yet printed anything.
_MIN_CONTENT = 20
_RECENT = 6


def _output_text(observation: str) -> str:
    """The output exactly as the agent sees it (harness.md section 3)."""
    try:
        data = json.loads(observation)
    except Exception:
        return observation
    if not isinstance(data, dict):
        return observation
    if "output" in data:
        return str(data["output"])
    return str(data.get("output_head", "")) + "\n" + str(data.get("output_tail", ""))


def _silent(record) -> bool:
    """True when this attempt came back with nothing the agent could read."""
    if record.exception_info:
        return "timed out" in record.exception_info
    if record.returncode != 0:
        return False
    return len(_output_text(record.observation).strip()) < _MIN_CONTENT


def _attempts(history) -> list:
    return [r for r in history if _OUTSIDE.search(str(r.args.get("command", "")))]


def _situation(history) -> bool:
    """Two outside attempts in a row, both silent, the latest one recent."""
    attempts = _attempts(history)
    if len(attempts) < 2:
        return False
    if not (_silent(attempts[-1]) and _silent(attempts[-2])):
        return False
    return history[-1].index - attempts[-1].index <= _RECENT


class RetryWithOneChange(Plugin):
    def __init__(self):
        super().__init__("vary-the-failed-attempt", "agent_loop", INTERVENTION)
        self.sent = False

    def on_event(self, event: Event):
        if self.sent or event.phase != "before_query":
            return None
        if _situation(event.history):
            self.sent = True
            return Effect("message", INTERVENTION)
        return None


def create():
    return RetryWithOneChange()
