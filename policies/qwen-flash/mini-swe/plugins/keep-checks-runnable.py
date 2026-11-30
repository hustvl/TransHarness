"""Agent-loop patch: keep the run's own per-requirement checks alive until the state it delivers is checked."""
import re

from transharness.runtime.api import Effect, Plugin

INTERVENTION = (
    "Verification is a loop, not a step. Keep one executed check per requirement in a script that stays runnable "
    "to the end; re-run it after your last change, then clear it from the delivered files. Count a requirement "
    "met only by an executed result whose expectation came from the task, never from the code you just wrote."
)

EXT = ("py|pyi|js|mjs|cjs|jsx|ts|tsx|rb|go|php|sh|bash|zsh|pl|pm|lua|java|kt|scala|cpp|cc|cxx|cs|rs|swift|sql|m")
FILE = r"[A-Za-z0-9_@+~/.-]*[A-Za-z0-9+~-]\.(?:" + EXT + r")\b"
RUN = (r"(?:^|[\s;&|`(])(?:npx|npm|yarn|pnpm|node|nodejs|python3|python2|python|pipenv|poetry|tox|pytest|"
       r"nosetests|mocha|jest|vitest|karma|phpunit|artisan|rspec|prove|ctest|dotnet|sbt|gradle|mvn|cargo|go|"
       r"ruby|perl|php|bun|deno|Rscript|java|make|bash|sh|zsh)(?:\s|$)")
REMOVE = r"(?:^|[\s;&|`(])(?:rm|unlink|erase|shred|remove-item)(?:\s|$)"
STORE = r"(?:^|[\s;&|`(])(?:cp|mv|install|rsync)(?:\s|$)"
WRITE_CODE = r"open\([^)]{0,80}['\"][wa]|write_text|write_bytes|filewrite|>\s*[a-z_]+,\s*['\"]w"
VERDICT = re.compile(
    r"\d+\s+(?:passing|passed|passed\.|failing|failed|failures|errors|tests)\b"
    r"|(?:^|\n)\s*(?:not )?ok\b|[\u2714\u2713\u2717\u2716\u00d7]|assertionerror|traceback",
    re.I)
LINT = (r"(?:^|[\s;&|`(])(?:eslint|prettier|flake8|pylint|mypy|rubocop|gofmt|clang-format|ruff|black|isort|"
        r"tslint|tsc|shellcheck|phpcs)(?:$|[\s;&|)])|--check\b|\bphp -l\b")


def segments(command):
    return [part for part in re.split(r"\n|&&|\|\||[|;&]", command) if part.strip()]


def files_in(text):
    return [path for path in re.findall(FILE, text) if not path.startswith("-")]


def name_of(path):
    return path.split("/")[-1]


def written_by(command):
    """Paths this command creates or overwrites."""
    out = []
    for part in segments(command):
        out += re.findall(r">>?\s*(" + FILE + r")", part)
        words = part.split()
        if "sed" in words and any(word.startswith("-") and "i" in word for word in words):
            out += files_in(part)[-1:]
        if re.search(STORE, part):
            out += files_in(part)[-1:]
    if re.search(WRITE_CODE, command):
        out += files_in(command)
    return out


def executed_by(command):
    """Paths this command runs and reports a verdict on; lint and syntax checks are not checks."""
    out = []
    for part in segments(command):
        if re.search(RUN, part) and not re.search(LINT, part):
            out += files_in(part)
    return out


def removed_by(command):
    """Live paths this command unlinks; copies parked in the system temp area are not a loss."""
    out = []
    for part in segments(command):
        if not re.search(REMOVE, part):
            continue
        for path in files_in(part):
            if re.search(r"(?:^|/)tmp/", path) or path.startswith("tmp/"):
                continue
            out.append(path)
    return out


def stored_by(command):
    """Basenames copied or moved somewhere else, so a later removal keeps them re-runnable."""
    out = set()
    for part in segments(command):
        if not re.search(STORE, part):
            continue
        hits = files_in(part)
        if len(hits) > 1:
            out.update(name_of(path) for path in hits[:-1])
    return out


class Candidate(Plugin):
    def __init__(self):
        super().__init__("keep-checks-runnable", "agent_loop", INTERVENTION)
        self.opened = False
        self.warned = False

    def command_of(self, record):
        try:
            command = record.args["command"]
        except Exception:
            return ""
        return command if isinstance(command, str) else ""

    def checks_of(self, records):
        """Per-requirement check files this run wrote itself and then ran and got a verdict from."""
        authored = {}
        ran = {}
        stored = set()
        for record in records:
            command = self.command_of(record)
            for path in written_by(command):
                authored.setdefault(name_of(path), record.index)
            stored.update(stored_by(command))
            if VERDICT.search(record.observation or ""):
                for path in executed_by(command):
                    base = name_of(path)
                    if base in authored and authored[base] <= record.index:
                        ran[base] = record.index
        return authored, ran, stored

    def on_event(self, event):
        if event.phase == "session_start":
            if self.opened:
                return None
            self.opened = True
            return Effect("message", self.intervention)
        if event.phase != "before_query" or self.warned or not len(event.history):
            return None
        last = event.history[-1]
        if last.returncode != 0 or last.exception_info:
            return None
        doomed = removed_by(self.command_of(last))
        if not doomed:
            return None
        authored, ran, stored = self.checks_of(event.history)
        for path in doomed:
            base = name_of(path)
            if base in ran and base in authored and base not in stored:
                self.warned = True
                return Effect("message", self.intervention)
        return None


def create():
    return Candidate()
