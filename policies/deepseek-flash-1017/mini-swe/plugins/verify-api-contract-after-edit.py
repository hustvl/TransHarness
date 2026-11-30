import re

from transharness.runtime.api import Plugin, Event, Effect

INTERVENTION = (
    "Before treating this edit as final, verify each existing API against the "
    "repository's own callers and tests, not only its type signature or your memory. "
    "Exercise the public entry point real callers use; a scratch test can repeat your misreading."
)

TEMP_PREFIXES = (
    "/tmp/",
    "/dev/",
    "/proc/",
    "/sys/",
    "/var/tmp/",
    "/run/",
    "/private/tmp/",
    "/var/folders/",
)


class Candidate(Plugin):
    def __init__(self):
        super().__init__("verify-api-contract-after-edit", "agent_loop", INTERVENTION)
        self.sent = False

    def on_event(self, event: Event):
        if event.phase != "before_query" or self.sent:
            return None
        for record in event.history:
            if record.tool != "bash" or not record.ok:
                continue
            command = record.args.get("command", "")
            if self.command_writes_repo_file(command):
                self.sent = True
                return Effect("message", INTERVENTION)
        return None

    def command_writes_repo_file(self, command) -> bool:
        if not isinstance(command, str) or not command:
            return False

        shell_lines, bodies = self.split_heredocs(command)
        shell_text = "\n".join(shell_lines)
        if self.shell_writes_repo(shell_text):
            return True

        if self.looks_like_python(shell_text) and self.python_writes_repo(shell_text):
            return True
        if self.looks_like_javascript(shell_text) and self.javascript_writes_repo(shell_text):
            return True

        for header, body in bodies:
            if re.search(r"\bpython[0-9.]*\b", header) and self.python_writes_repo(body):
                return True
            if re.search(r"\bnode\b", header) and self.javascript_writes_repo(body):
                return True
            if "apply_patch" in header and self.patch_writes_repo(body):
                return True
        return False

    def looks_like_python(self, text) -> bool:
        if re.search(r"\bpython[0-9.]*\b", text):
            return True
        return bool(re.search(
            r"^\s*(?:from\s+pathlib\b|import\s+pathlib\b|open\s*\(|(?:pathlib\s*\.\s*)?Path\s*\()",
            text,
            re.M,
        ))

    def looks_like_javascript(self, text) -> bool:
        if re.search(r"\bnode\b", text):
            return True
        return bool(re.search(r"^\s*(?:const\s|let\s|var\s|require\s*\(|fs\s*\.|Deno\s*\.)", text, re.M))

    def split_heredocs(self, command):
        lines = command.splitlines()
        shell_lines = []
        bodies = []
        index = 0
        while index < len(lines):
            line = lines[index]
            shell_lines.append(line)
            match = re.search(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_.-]*)\1", line)
            if not match:
                index += 1
                continue
            delimiter = match.group(2)
            body = []
            next_index = index + 1
            while next_index < len(lines) and lines[next_index].strip() != delimiter:
                body.append(lines[next_index])
                next_index += 1
            bodies.append((line, "\n".join(body)))
            index = next_index + 1
        return shell_lines, bodies

    def shell_writes_repo(self, text) -> bool:
        for line in text.splitlines():
            for target in self.redirection_targets(line):
                if self.is_repo_target(target):
                    return True
            if self.writer_targets_repo(line):
                return True
        return False

    def redirection_targets(self, line):
        targets = []
        index = 0
        quote = ""
        while index < len(line):
            char = line[index]
            if quote:
                if char == quote:
                    quote = ""
                index += 1
                continue
            if char in ("'", '"'):
                quote = char
                index += 1
                continue
            if char != ">":
                index += 1
                continue

            after = index + 1
            if after < len(line) and line[after] == ">":
                after += 1
            if after < len(line) and line[after] == "|":
                after += 1
            if after < len(line) and line[after] in ("&", "("):
                index = after + 1
                continue
            while after < len(line) and line[after] in (" ", "\t"):
                after += 1

            if after < len(line) and line[after] in ("'", '"'):
                target_quote = line[after]
                finish = after + 1
                while finish < len(line) and line[finish] != target_quote:
                    finish += 1
                targets.append(line[after + 1 : finish])
                index = finish + 1
                continue

            finish = after
            while finish < len(line) and line[finish] not in " \t;&|<>()":
                finish += 1
            targets.append(line[after:finish])
            index = finish
        return targets

    def writer_targets_repo(self, line) -> bool:
        for match in re.finditer(r"(?:^|[|;&]\s*)tee\b([^;&|]*)", line):
            tail = match.group(1)
            for token_match in re.finditer(r"[^\s]+", tail):
                token = self.clean_target(token_match.group(0))
                if not token or token == "-" or token.startswith("-"):
                    continue
                if self.is_repo_target(token):
                    return True
                break

        for match in re.finditer(r"(?:^|[;&|]\s*|\s)touch\s+([^;&|]+)", line):
            for token_match in re.finditer(r"[^\s]+", match.group(1)):
                token = self.clean_target(token_match.group(0))
                if token and not token.startswith("-") and self.is_repo_target(token):
                    return True

        for match in re.finditer(r"\bsed\b[^\n;&|]*\s-i\S*[^\n;&|]*", line):
            target = self.last_target(match.group(0))
            if target and self.is_repo_target(target):
                return True

        for match in re.finditer(r"\bperl\b[^\n;&|]*\s-[a-zA-Z]*i[a-zA-Z]*\S*[^\n;&|]*", line):
            target = self.last_target(match.group(0))
            if target and self.is_repo_target(target):
                return True

        for match in re.finditer(r"\b(?:cp|mv|install|truncate)\b([^;&|]*)", line):
            tokens = [self.clean_target(item) for item in re.findall(r"[^\s]+", match.group(1))]
            candidates = [item for item in tokens if item and not item.startswith("-")]
            if candidates and self.is_repo_target(candidates[-1]):
                return True

        for match in re.finditer(r"\bof=([^\s;&|]+)", line):
            if self.is_repo_target(self.clean_target(match.group(1))):
                return True

        for match in re.finditer(r"\b(?:curl\b[^\n;&|]*?\s-o|wget\b[^\n;&|]*?\s-O)\s+([^\s;&|]+)", line):
            if self.is_repo_target(self.clean_target(match.group(1))):
                return True
        return False

    def last_target(self, text):
        stripped = re.sub(r"'[^']*'", " ", text)
        stripped = re.sub(r'"[^"]*"', " ", stripped)
        tokens = [self.clean_target(item) for item in re.findall(r"[^\s]+", stripped)]
        candidates = [item for item in tokens if item and not item.startswith("-")]
        if candidates:
            return candidates[-1]
        return ""

    def clean_target(self, target):
        if not isinstance(target, str):
            return ""
        return target.strip().strip("'\"").rstrip(";,)")

    def is_repo_target(self, target) -> bool:
        target = self.clean_target(target)
        if not target:
            return False
        if target in (".", "..", "/", "-"):
            return False
        if "://" in target or "$" in target or "`" in target:
            return False
        if target.startswith(TEMP_PREFIXES):
            return False
        if target.startswith("node_modules/") or "/node_modules/" in target:
            return False
        if target.startswith(".git/") or "/.git/" in target:
            return False
        return True

    def python_writes_repo(self, code) -> bool:
        path_vars = {}
        for match in re.finditer(
            r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:pathlib\s*\.\s*)?Path\s*\(\s*(['\"])([^'\"\n]+)\2\s*\)",
            code,
        ):
            path_vars[match.group(1)] = match.group(3)

        for match in re.finditer(
            r"(?:pathlib\s*\.\s*)?Path\s*\(\s*(['\"])([^'\"\n]+)\1\s*\)\s*\.\s*(?:write_text|write_bytes|touch)\s*\(",
            code,
        ):
            if self.is_repo_target(match.group(2)):
                return True

        for match in re.finditer(
            r"(?:pathlib\s*\.\s*)?Path\s*\(\s*(['\"])([^'\"\n]+)\1\s*\)\s*\.\s*open\s*\(\s*(?:mode\s*=\s*)?['\"]([^'\"]*)['\"]",
            code,
        ):
            if any(mode in match.group(3) for mode in ("w", "a", "x", "+")) and self.is_repo_target(match.group(2)):
                return True

        for name in path_vars:
            path = path_vars[name]
            if not self.is_repo_target(path):
                continue
            if re.search(r"\b" + re.escape(name) + r"\s*\.\s*(?:write_text|write_bytes|touch)\s*\(", code):
                return True
            if re.search(
                r"\b" + re.escape(name) + r"\s*\.\s*open\s*\(\s*(?:mode\s*=\s*)?['\"][^'\"]*[wax+][^'\"]*['\"]",
                code,
            ):
                return True
            if re.search(
                r"\bopen\s*\(\s*" + re.escape(name) + r"\s*,\s*(?:mode\s*=\s*)?['\"][^'\"]*[wax+][^'\"]*['\"]",
                code,
            ):
                return True

        for match in re.finditer(
            r"\bopen\s*\(\s*(['\"])([^'\"\n]+)\1\s*,\s*(?:mode\s*=\s*)?['\"]([^'\"]*)['\"]",
            code,
        ):
            if any(mode in match.group(3) for mode in ("w", "a", "x", "+")) and self.is_repo_target(match.group(2)):
                return True
        return False

    def javascript_writes_repo(self, code) -> bool:
        for match in re.finditer(
            r"(?:writeFileSync|writeFile|appendFileSync|appendFile|createWriteStream|writeTextFile)\s*\(\s*(['\"])([^'\"\n]+)\1",
            code,
        ):
            if self.is_repo_target(match.group(2)):
                return True
        return False

    def patch_writes_repo(self, body) -> bool:
        for match in re.finditer(r"^\*\*\* (?:Add|Update|Delete) File:\s*(\S+)", body, re.M):
            if self.is_repo_target(match.group(1)):
                return True
        for match in re.finditer(r"^\+\+\+ b/(\S+)", body, re.M):
            if self.is_repo_target(match.group(1)):
                return True
        return False


def create():
    return Candidate()
