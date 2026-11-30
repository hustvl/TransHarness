"""Fire once, the first time a test run comes back fully green."""
import json
import re

from transharness.runtime.api import Effect, Event, Plugin

INTERVENTION = (
    "A green test run shows only that the repository's current tests pass, not that a stated "
    "requirement is already implemented. Check each requirement against the code. When a "
    "requirement conflicts with what a passing test asserts, that test may predate the required "
    "change: re-derive the behaviour from the requirement, state the conflict, and follow the "
    "requirement."
)

# (pattern, needs the word "test" somewhere in the output)
# Summary lines of common runners that count passing tests (jest, vitest, pytest, cargo, ...).
_COUNTING = (
    (re.compile(r"(?im)^\s*(?:tests?|test suites|test files|specs?|suites|files)\s*[:=\s]\s*(?P<n>\d[\d,]*)\s+passed\b"), True),
    (re.compile(r"(?im)^\s*=*\s*(?P<n>\d[\d,]*)\s+passed\b(?:\s*[,;]|\s+in\s|\s*$)"), True),
    (re.compile(r"(?i)test result:\s*ok\b"), True),
    (re.compile(r"(?im)^ok\s+\S+\s+[0-9.]+s\s*$"), False),
    (re.compile(r"(?i)\b(?:all|every)\s+tests?\s+(?:passed|green)\b"), True),
)
# Something in the same output says the run was not all green.
_FAILURE = (
    re.compile(r"(?im)^\s*(?:FAIL|FAILED|ERROR|FATAL)\b"),
    re.compile(r"(?i)\b[1-9]\d*\s+fail(?:ed|ure|ures|ing)?\b"),
    re.compile(r"(?i)\b[1-9]\d*\s+(?:test\s+)?errors?\b"),
    re.compile(r"(?i)\bno\s+tests?\s+(?:ran|found|collected)\b"),
)


def _text(observation: str) -> str:
    """The part of the result the agent actually sees."""
    try:
        data = json.loads(observation)
    except (ValueError, TypeError):
        return observation
    if not isinstance(data, dict):
        return ""
    if isinstance(data.get("output"), str):
        return data["output"]
    parts = [part for part in (data.get("output_head"), data.get("output_tail")) if isinstance(part, str)]
    return "\n".join(parts)


def _all_green(text: str) -> bool:
    for pattern in _FAILURE:
        if pattern.search(text):
            return False
    for pattern, needs_test_word in _COUNTING:
        match = pattern.search(text)
        if not match:
            continue
        if needs_test_word and "test" not in text.lower():
            continue
        count = match.groupdict().get("n")
        if count is None or count.replace(",", "") != "0":
            return True
    return False


class Candidate(Plugin):
    def __init__(self):
        super().__init__("green-run-not-authoritative", "observation", INTERVENTION)
        self.sent = False

    def on_event(self, event: Event):
        if self.sent or event.phase != "after_action" or not event.ok:
            return None
        if not _all_green(_text(event.observation)):
            return None
        self.sent = True
        return Effect("message", self.intervention)


def create():
    return Candidate()
