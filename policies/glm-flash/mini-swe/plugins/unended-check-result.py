"""Observation-slot patch: speak up when a "passed" result also shows the run did not end.

A check whose output prints a success summary and then an uncaught error, stack trace,
panic or traceback did not necessarily finish, and when the check was piped through
`tail`/`head` or wrapped in `|| true` its reported exit status says nothing about it.
The agent tends to take the summary and stop; this message asks it to re-check once.
"""

import json
import re

from transharness.runtime.api import Effect, Event, Plugin

INTERVENTION = (
    "A passing summary and error output appear in the same result, so the check may not have "
    "ended cleanly: part of it may not have run, and a pipeline can hide the real exit status. "
    "Run the check again with its exit status visible, and compare the number of checks it ran "
    "against the whole suite."
)

# A line that reports how many checks passed: a test-runner count summary ("all N X passed",
# "N passing", "N tests passed"), a TAP "ok N - ..." line, go test's per-package
# "ok  <pkg>  0.4s", or a bare success word.
SUMMARY_RE = re.compile(
    r"(?i)(?:"
    r"\ball\s+\d+\s+[\w./-]+\s+passed\b"
    r"|\d+\s+(?:tests?|specs?|examples?|assertions?|expectations?|checks?|scenarios?|suites?)\s+passed\b"
    r"|\d+\s+passing\b"
    r"|\d+\s+passed\b"
    r"|\bok\s+\d+\s+[-.]"
    r"|\bok\s+\S+\s+\d+(\.\d+)?\s*(ms|s)\b"
    r"|\bsuccess\b"
    r")"
)

# Evidence, on its own line, that the process raised or died rather than finished.
ERROR_RE = re.compile(
    r"(?im)^\s*(?:"
    r"at\s+\S+.*:\d+:\d+"                      # stack frame
    r"|throw\s+(?:new\s+)?[\w'\"]"
    r"|uncaught\s"
    r"|unhandled\s"
    r"|[\w-]*(?:error|exception)\s*[:]"
    r"|failed\b[^\n]{0,120}"
    r"|panic\s*[:\s]"
    r"|fatal\b"
    r"|traceback\s*\("
    r"|segmentation\s+fault"
    r"|core\s+dumped"
    r"|goroutine\s+\d+\s+\["
    r"|\+0x[0-9a-f]+\s*$"
    r")"
)


def result_text(observation):
    """The output the agent sees, from a short or an elided result."""
    try:
        data = json.loads(observation)
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    parts = []
    for key in ("output", "output_head", "output_tail"):
        value = data.get(key)
        if isinstance(value, str) and value:
            parts.append(value)
    return "\n".join(parts)


def ended_after_a_summary(text):
    """True when a success summary is followed by evidence the run raised instead of ending."""
    lines = text.splitlines()
    summary_at = None
    error_at = None
    for index, line in enumerate(lines):
        if summary_at is None and SUMMARY_RE.search(line):
            summary_at = index
        if error_at is None and ERROR_RE.search(line):
            error_at = index
    if summary_at is None or error_at is None or error_at <= summary_at:
        return False
    nonempty = [line for line in lines if line.strip()]
    # the evidence of a crashed run sits at the very end, possibly followed by a line or two
    # that the same command printed afterwards (a status echo, a listing)
    return any(ERROR_RE.search(line) is not None for line in nonempty[-3:])


class UnendedCheckResult(Plugin):
    def __init__(self):
        super().__init__("unended-check-result", "observation", INTERVENTION)

    def on_event(self, event: Event):
        if event.phase != "after_action" or not event.ok:
            return None
        text = result_text(event.observation)
        if not text or not ended_after_a_summary(text):
            return None
        return Effect("message", self.intervention)


def create():
    return UnendedCheckResult()
