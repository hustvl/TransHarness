import re
import json
from transharness.runtime.api import Plugin, Event, Effect

INTERVENTION = "Before finishing, rerun the project's existing tests after your final edit and exercise at least one malformed or boundary input for the changed behavior. A build or a test command that executes no tests does not verify the change."


class Candidate(Plugin):
    def __init__(self):
        super().__init__("post-edit-real-verification", "completion", INTERVENTION)

    def command(self, record):
        value = record.args.get("command", "")
        return value if isinstance(value, str) else ""

    def observation(self, record):
        value = record.observation
        return value if isinstance(value, str) else ""

    def edit_like(self, record):
        cmd = self.command(record)
        if not cmd:
            return False
        if "write_text(" in cmd or ".write_text" in cmd:
            return True
        if "open(" in cmd and ("'w'" in cmd or '"w"' in cmd or "'a'" in cmd or '"a"' in cmd):
            return True
        if re.search(r"(?:^|[;&|]\s*)sed\s+-i\b", cmd):
            return True
        if re.search(r"(?:^|[;&|]\s*)perl\s+-[a-zA-Z]*i\b", cmd):
            return True
        if re.search(r"(?:^|[;&|]\s*)(?:cat|printf)\s+(?:>>?|-a)\s*['\"]?([^\s;&|'\"<>]+)", cmd):
            target = re.search(r"(?:^|[;&|]\s*)(?:cat|printf)\s+(?:>>?|-a)\s*['\"]?([^\s;&|'\"<>]+)", cmd).group(1)
            if not target.startswith(("/tmp/", "/dev/")):
                return True
        return False

    def result_text(self, record):
        raw = self.observation(record)
        try:
            value = json.loads(raw)
            if isinstance(value, dict):
                output = value.get("output")
                if isinstance(output, str):
                    return output
                head = value.get("output_head")
                tail = value.get("output_tail")
                first = head if isinstance(head, str) else ""
                last = tail if isinstance(tail, str) else ""
                return first + "\n" + last
        except Exception:
            pass
        return raw

    def real_test_output(self, record):
        text = self.result_text(record)
        if not text:
            return False
        no_tests = re.search(r"no tests? to run|no test files|testing: warning: no tests|0 tests? (?:ran|executed)",
                             text, re.IGNORECASE)
        strong = re.search(
            r"=== RUN|--- (?:PASS|FAIL)|\btest result\s*:|\bTests run:\s*\d|"
            r"\brunning \d+ tests?\b|\bcollected \d+\b|\b\d+\s+passed\b|"
            r"\b\d+\s+failed\b|\bTests:\s+\d|\bexamples?,\s*\d+|"
            r"^ok\s+\S+",
            text,
            re.MULTILINE,
        )
        if strong:
            return True
        if no_tests:
            return False
        if re.search(r"^PASS\s*$", text, re.MULTILINE):
            return True
        return False

    def on_event(self, event):
        if event.phase != "before_submit":
            return None
        history = event.history
        last_edit = -1
        for record in history:
            if self.edit_like(record):
                last_edit = record.index
        if last_edit < 0:
            return None
        for record in history[last_edit:]:
            if self.real_test_output(record):
                return None
        return Effect("message", self.intervention)


def create():
    return Candidate()
