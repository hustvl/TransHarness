import json
import re

from transharness.runtime.api import Plugin, Event, Effect

INTERVENTION = "An earlier test, linter, or build was left without a confirmed pass. Before stopping, rerun that actual check\u2014longer timeout or narrower scope\u2014and read its final output and exit status. Do not substitute an approximate check or unrelated passing tests."

LINT_START = r"^(?:(?:npx|yarn|pnpm|poetry|uv|pipenv|bundle)\s+(?:run\s+|exec\s+)?)?(?:[^\s;&|]*/)?(?:eslint|ruff|flake8|pylint|mypy|rubocop|stylelint|golangci-lint|clippy|swiftlint|checkstyle|tsc)(?=\s|$)"
TEST_START = r"^(?:(?:npx|yarn|pnpm|npm\s+run|poetry|uv|pipenv|bundle)\s+(?:run\s+|exec\s+)?)?(?:[^\s;&|]*/)?(?:mocha|jest|vitest|ava|pytest|unittest|rspec|phpunit|ctest|tox|nox|node\s+--test)(?=\s|$)|^(?:npm|yarn|pnpm)\s+(?:run\s+)?test(?=\s|$)|^(?:go|cargo|dotnet|gradle|mvn|mvnw|gradlew)\s+test(?=\s|$)|^python3?\s+-m\s+(?:pytest|unittest)(?=\s|$)|^(?:make|rake)\s+test(?=\s|$)"
BUILD_START = r"^(?:(?:npx|yarn|pnpm|poetry|uv|pipenv|bundle)\s+(?:run\s+|exec\s+)?)?(?:[^\s;&|]*/)?(?:webpack|tsc|make|cmake|ninja|build|compile|gradle|mvn|mvnw|gradlew|dotnet|swift)(?=\s|$)|^(?:npm|yarn|pnpm)\s+(?:run\s+)?build(?=\s|$)|^(?:cargo|go)\s+(?:build|check|vet)(?=\s|$)|^(?:mvn|mvnw|gradle|gradlew|dotnet)\s+(?:build|package|verify)(?=\s|$)"
WRAPPERS = ("setsid ", "nohup ", "exec ", "command ", "sudo ", "timeout ", "then ", "do ", "else ", "{ ", "env ")
BACKGROUND_RE = r"(?:^|[\s;])&(?=\s|$)"
EXIT_RE = r"\b(?:exited|exit|eslint[_\s-]*exit)\b(?:\s+(?:with\s+)?(?:code|status))?[\s:=\-]{0,8}(-?\d+)"
ZERO_FAIL_RE = r"\b0\s+(?:failed|failing|failures?|errors?|problems?|warnings?)\b|\bno\s+(?:failures?|errors?|problems?|issues?)\b"
FAIL_RE = r"\b[1-9]\d*\s+(?:tests?\s+)?(?:failed|failing|failures?|errors?|problems?)\b|\b(?:assertion|type|reference|syntax|import|module|value|key|index|runtime|name|os|permission|json|database|network|panic)error\b|\bpanic\s*:|\btraceback\s+\(most recent call last\)|(?:^|\n)\s*(?:fail|failed)\b|(?:^|\n)\s*not\s+ok\b|\berror\s*(?:\[|:|\s+(?:TS|CS|E)\d+)|\bnpm\s+err!|\bbuild\s+failure\b|\b(?:build|compilation)\s+failed\b|\b\*\*\*.*\berror\b|\u2716"
PASS_RE = r"\b[1-9]\d*\s+(?:passing|passed)\b|\b0\s+(?:failed|failing|failures?|errors?|problems?|warnings?)\b|\b(?:all\s+)?(?:tests?|checks?)\s+(?:passed|ok)\b|\b(?:build|compilation)\s+(?:succeeded|success(?:ful(?:ly)?)?)\b|\bbuild\s+success\b|\bcompiled\s+successfully\b|\bno\s+(?:issues?|problems?|errors?|failures?)\b|(?:^|\n)\s*(?:ok|pass|passed|success|successful|succeeded|clean)\s*(?=\n|$)|\btest result:\s*ok\b"



class Candidate(Plugin):
    def __init__(self):
        super().__init__("unresolved-check-before-submit", "completion", INTERVENTION)
        self.fired = False

    def strip_wrappers(self, text):
        value = text.strip().lstrip("('\"" + " ")
        changed = True
        while changed:
            changed = False
            for wrapper in WRAPPERS:
                if value.startswith(wrapper):
                    value = value[len(wrapper):].lstrip()
                    changed = True
            if value.startswith("sh -c ") or value.startswith("bash -c "):
                value = value.split("-c ", 1)[1].strip().lstrip("('\" ")
                changed = True
            match = re.match(r"(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)", value)
            if match:
                value = value[match.end():].lstrip()
                changed = True
        return value

    def segments(self, command):
        lines = str(command).replace("\\\n", " ").splitlines()
        kept = []
        marker = ""
        for line in lines:
            if marker:
                if line.strip().strip("'\"") == marker:
                    marker = ""
                continue
            match = re.search(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1", line)
            if match:
                kept.append(line[:match.start()])
                marker = match.group(2)
            else:
                kept.append(line)
        return re.split(r"&&|\|\||;|\||\n", "\n".join(kept))

    def family(self, command):
        for segment in self.segments(command):
            text = self.strip_wrappers(segment)
            if re.search(LINT_START, text):
                return "lint"
            if re.search(TEST_START, text):
                return "test"
            if re.search(BUILD_START, text):
                return "build"
        return ""

    def background(self, command):
        text = str(command).strip()
        if "setsid" in text or "nohup" in text:
            return True
        if text.endswith("&"):
            return True
        return re.search(BACKGROUND_RE, text) is not None

    def redirection_paths(self, command):
        found = re.findall(r">{1,2}\s*([^\s;&|]+)", str(command))
        result = []
        for item in found:
            path = item.strip().strip("'\"")
            if not path or path in ("/dev/null", "&1", "1"):
                continue
            if any(char in path for char in "{}()<>"):
                continue
            if "/" in path or path.endswith((".log", ".txt", ".out", ".err")):
                result.append(path)
        return result

    def outcome(self, observation):
        raw = str(observation)
        text = raw.lower()
        error = ""
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                output = parsed.get("output")
                if not isinstance(output, str):
                    output = str(parsed.get("output_head", "")) + str(parsed.get("output_tail", ""))
                error = str(parsed.get("exception_info", ""))
                text = (output + "\n" + error).lower()
        except Exception:
            pass
        if "timed out" in error.lower() or "command timed out" in text:
            return "unknown"
        clear = re.sub(ZERO_FAIL_RE, " ", text)
        if re.search(FAIL_RE, clear):
            return "fail"
        statuses = re.findall(EXIT_RE, text)
        if statuses:
            status = int(statuses[-1])
            return "pass" if status == 0 else "fail"
        if re.search(PASS_RE, text):
            return "pass"
        return "unknown"

    def unresolved(self, history):
        states = {}
        latest = {}
        jobs = []
        for record in history:
            command = str(record.args.get("command", ""))
            outcome = self.outcome(record.observation)
            for job in jobs:
                if job[1] and any(path in command for path in job[1]):
                    if latest.get(job[0]) != job[2]:
                        continue
                    if outcome == "pass":
                        states[job[0]] = "pass"
                    elif outcome == "fail":
                        states[job[0]] = "fail"
            family = self.family(command)
            if not family:
                continue
            latest[family] = record.index
            if self.background(command):
                states[family] = "open"
                jobs.append((family, self.redirection_paths(command), record.index))
            elif outcome == "pass":
                states[family] = "pass"
            elif outcome == "fail":
                states[family] = "fail"
            else:
                states[family] = "open"
        return any(state != "pass" for state in states.values())

    def on_event(self, event: Event):
        if event.phase != "before_submit" or self.fired:
            return None
        if self.unresolved(event.history):
            self.fired = True
            return Effect("message", self.intervention)
        return None


def create():
    return Candidate()
