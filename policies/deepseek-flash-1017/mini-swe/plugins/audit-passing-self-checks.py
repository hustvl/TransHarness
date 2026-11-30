import re
import json
from transharness.runtime.api import Plugin, Event, Effect

INTERVENTION = "A passing self-authored check only proves the expectations you encoded. Re-read each requirement and exercise every branch; when a branch should reuse or match existing behavior, compare its output directly with that reference instead of trusting hand-computed expected values."

WRITE_RE = re.compile(
    r"(?:write_text|writeFile(?:Sync)?|createWriteStream|fs\.write|"
    r"open\s*\([^\n]{0,160}[\"']w|"
    r"cat\s*>>?\s*[^\s|&;]+|tee\s+|sed\s+-[a-zA-Z]*i|perl\s+-[a-zA-Z]*i|"
    r"apply_patch|git\s+apply|"
    r"(?:echo|printf)[^\n]{0,200}>>?\s*[^\s|&;]+)"
)

RUNNER_RE = re.compile(
    r"(?i)\b(?:pytest|py\.test|jest|vitest|mocha|ava|tape|unittest|"
    r"npm|npx|yarn|pnpm|bun|deno|cargo|go\s+test|mvn|maven|gradle|make|"
    r"ctest|rspec|phpunit|dotnet|tox|node|python3?|ruby|perl|tsc|eslint|"
    r"lint|check|assert|verify|test)\b"
)

PASS_PATTERNS = (
    r"(?i)\b(?:tests?|assertions?|checks?|specs?|cases?|properties)\b[^\n]{0,80}\b(?:pass(?:ed|es)?|ok|success(?:ful)?)\b",
    r"(?i)\b\d+\s+(?:passed|ok)\b",
    r"(?im)^\s*(?:pass|ok|success|all good)\b",
)


def output_text(observation):
    try:
        data = json.loads(observation)
    except Exception:
        return str(observation)
    if isinstance(data, dict):
        if isinstance(data.get("output"), str):
            return data["output"]
        head = data.get("output_head", "")
        tail = data.get("output_tail", "")
        return str(head) + "\n" + str(tail)
    return str(observation)


def edited_before(history):
    for record in history:
        command = str(record.args.get("command", ""))
        if WRITE_RE.search(command):
            return True
    return False


def verification_command(command):
    return RUNNER_RE.search(command) is not None


def passed_output(text):
    for pattern in PASS_PATTERNS:
        if re.search(pattern, text):
            return True
    return False


class Candidate(Plugin):
    def __init__(self):
        super().__init__("audit-passing-self-checks", "observation", INTERVENTION)
        self.sent = False

    def on_event(self, event: Event):
        if self.sent or event.phase != "after_action" or not event.ok:
            return None
        command = str(event.args.get("command", ""))
        if not edited_before(event.history):
            return None
        if not verification_command(command):
            return None
        if not passed_output(output_text(event.observation)):
            return None
        self.sent = True
        return Effect("message", self.intervention)


def create():
    return Candidate()
