"""Put the working rule in front of the model at the step where it weighs a gap.

A run can end with a workspace whose dependency tree is incomplete: a module, package
or tool the project needs is absent, or the runner it used was a copy the package
manager fetched in place of the project's own.  The evidence for that reaches the agent
as one result, and it is easy to weigh it as unimportant and route around it instead of
closing it.  This plugin says the rule once, before the model step that decides what to
do with such a result.  It says it at most twice, so the agent is not nagged while
it is already acting on the evidence.
"""

import re

from transharness.runtime.api import Effect, Event, Plugin

INTERVENTION = (
    "A missing module, package or tool means this workspace's dependency tree is "
    "incomplete, not that your change is wrong. Install what is missing the way this "
    "project declares its dependencies, then re-run the command that failed and the "
    "checks that depended on it. Leave it unrepaired only if you can show it cannot "
    "affect what you changed."
)

# Generic shapes, common to many toolchains, of a result that reports something the
# project needs is not present in this workspace, or that a runner was replaced by a
# copy the package manager fetched instead.  Separators are kept flexible so spacing
# and punctuation do not decide whether a gap is seen.
GAP = re.compile(
    r"(?:cannot|can't|couldn't|could\s+not|unable\s+to)\s+(?:find|resolve|locate|load)\s+"
    r"(?:the\s+|a\s+)?(?:module|package|dependency|library|crate|gem|artifact|tool|"
    r"binary|command|config|preset|plugin)"
    r"|module(?:_|\s)not(?:_|\s)found"
    r"|modulenotfounderror"
    r"|no\s+(?:module|package|library)\s+named"
    r"|no\s+required\s+module\s+provides"
    r"|cannot\s+load\s+such\s+file"
    r"|unresolved\s+import"
    r"|command\s+not\s+found"
    r"|is\s+not\s+recognized\s+as\s+an?\s+internal\s+or\s+external\s+command"
    r"|was\s+not\s+found\s+and\s+will\s+be\s+installed"
    r"|could\s+not\s+find\s+a\s+version\s+that\s+satisfies"
    r"|\bnpx:\s*installed\b",
    re.IGNORECASE,
)

# A dependency install that succeeded closes the gap, so the rule is not repeated at it.
INSTALL = re.compile(
    r"\b(?:npm|yarn|pnpm|bun)\s+(?:install|add|ci|link)\b"
    r"|\bpip3?\s+install\b|\buv\s+(?:pip\s+)?install\b|\bpoetry\s+(?:install|add)\b"
    r"|\bconda\s+install\b|\bapt(?:-get)?\s+install\b|\bdnf\s+install\b|\byum\s+install\b"
    r"|\bapk\s+add\b|\bgem\s+install\b|\bbundle\s+install\b|\bcargo\s+add\b|\bgo\s+get\b"
    r"|\bcomposer\s+require\b|\bluarocks\s+install\b",
    re.IGNORECASE,
)


class CloseToolchainGap(Plugin):
    """agent_loop, before-step form: a kind of tool result marks the situation."""

    # One message per gap; the text stays in the conversation, so it is repeated only
    # when the same kind of result reappears well after the last one, and never twice
    # in a row while the agent is already reading the evidence.
    COOLDOWN = 6
    LIMIT = 2

    def __init__(self):
        super().__init__("close-toolchain-gap", "agent_loop", INTERVENTION)
        self.read = 0        # history records already examined
        self.open_gap = -1   # newest result showing a gap, no successful install after it
        self.said = 0
        self.armed_at = -self.COOLDOWN

    def on_event(self, event: Event):
        if event.phase != "before_query":
            return None
        records = event.history
        while self.read < len(records):
            record = records[self.read]
            if GAP.search(record.observation):
                self.open_gap = record.index
            elif record.ok and INSTALL.search(str(record.args.get("command", ""))):
                self.open_gap = -1
            self.read += 1
        ready = self.read - self.armed_at >= self.COOLDOWN
        if self.open_gap >= 0 and self.said < self.LIMIT and ready:
            self.said += 1
            self.armed_at = self.read
            self.open_gap = -1
            return Effect("message", self.intervention)
        return None


def create():
    return CloseToolchainGap()
