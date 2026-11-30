"""Disclose the harness's fixed per-command time limit the first time a command hits it.

The harness kills every command after 30 seconds and never says so in the prompt, so the
agent budgets past the limit (its own `timeout N` wrappers), loses whole commands, and can
read the kill as the tool failing. This plugin speaks once, before the model step that
follows the first killed command - exactly when that decision is being made again.
"""
from transharness.runtime.api import Effect, Event, Plugin

INTERVENTION = "The harness stops every command after 30 seconds; no `timeout` wrapper raises it and a long `sleep` will not survive it either. The kill is not the tool failing: whatever the command printed is kept in its result. For builds, test suites and wide searches run detached (`nohup CMD > /tmp/run.log 2>&1 &`) and read the file later."

TIMEOUT_MARK = "timed out"


class KilledCommandTimeLimit(Plugin):
    """agent_loop: one message before the step that follows a command the harness killed."""

    def __init__(self):
        super().__init__("killed-command-time-limit", "agent_loop", INTERVENTION)
        self.sent = False

    def on_event(self, event: Event):
        if self.sent or event.phase != "before_query":
            return None
        killed = False
        for record in event.history:
            info = record.exception_info or ""
            if record.returncode == -1 and TIMEOUT_MARK in info.lower():
                killed = True
        if not killed:
            return None
        self.sent = True
        return Effect("message", self.intervention)


def create():
    return KilledCommandTimeLimit()
