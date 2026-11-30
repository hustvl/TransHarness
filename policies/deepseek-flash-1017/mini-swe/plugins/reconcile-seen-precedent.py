import re
from transharness.runtime.api import Plugin, Event, Effect

INTERVENTION = "Before finishing, reconcile every exact value, format, signature, or default you inferred with the existing implementation, library, or example you already consulted. Explicit task requirements and given tests take precedence. A check you wrote yourself can share your assumptions. If that evidence contradicts your choice, fix and rerun; otherwise keep your work and submit."

SOURCE_EXT = (
    "go|py|js|jsx|ts|tsx|java|kt|kts|rb|rs|c|cc|cpp|h|hpp|cs|php|swift|"
    "scala|sh|bash|ex|exs|erl|hs|ml|clj|dart|lua|pl|r|jl|vue|svelte|sql|"
    "proto|tf|yaml|yml|json|toml|ini|cfg|md"
)

PATH_RE = re.compile(r"[A-Za-z0-9_./-]+\.(?:" + SOURCE_EXT + r")\b")
INPLACE_RE = re.compile(
    r"\bsed\s+-i\b|\b(?:perl|ruby)\s+-[A-Za-z]*i[A-Za-z]*\b|"
    r"\bapply_patch\b|\bgit\s+apply\b|\bpatch\s+-p\d*\b|"
    r"\btruncate\s+-s\b"
)
PY_WRITE_RE = re.compile(
    r"\bwrite_text\s*\(|\bwrite_bytes\s*\(|\.write\s*\(|"
    r"\bopen\s*\([^)\n]*['\"](?:w|a|w\+|a\+)['\"]"
)
MOVE_RE = re.compile(r"\b(?:cp|mv|install)\s+[^\s;&|]+\s+[^\s;&|]+")
WRITE_TARGET_RE = re.compile(
    r"(?<![0-9&])>{1,2}\s*([^\s;&|<>]+)|"
    r"\btee\s+(?:-a\s+)?([^\s;&|<>]+)"
)
CHECK_RE = re.compile(
    r"\b(?:go\s+(?:test|build|vet|run)|"
    r"pytest|py\.test|unittest|"
    r"cargo\s+(?:test|build|check|run)|"
    r"npm\s+(?:test|run)|yarn\s+(?:test|run)|pnpm\s+(?:test|run)|"
    r"mvn\b|mvnw\b|gradle\b|gradlew\b|"
    r"dotnet\s+(?:test|build)|"
    r"make\b|ctest\b|bazel\s+test|meson\s+test|"
    r"rspec\b|phpunit\b|javac\b|tsc\b|eslint\b|"
    r"ruff\s+check|flake8\b|mypy\b|golangci-lint\b|"
    r"python[0-9.]*\s+-m\s+(?:pytest|unittest)|"
    r"python[0-9.]*\s+\S+\.py|node\s+\S+\.js|ruby\s+\S+\.rb|"
    r"bash\s+\S+\.sh|sh\s+\S+\.sh)"
)
EXTERNAL_RE = re.compile(
    r"(?:/pkg/mod\b|site-packages\b|dist-packages\b|node_modules\b|"
    r"\.cargo/registry\b|\.m2/repository\b|\.gradle/caches\b|"
    r"/gems/\b|\.nuget/packages\b|\.pub-cache\b|vendor/bundle\b|"
    r"go\s+env\s+gomodcache|go\s+env\s+gopath|"
    r"/usr/local/go/src\b|/usr/lib/(?:python|node)\b|"
    r"\.venv/|/venv/|/vendor/)"
)
READ_RE = re.compile(
    r"\b(?:cat|sed|grep|rg|head|tail|less|nl|awk|find|ls|"
    r"python[0-9.]*|go\s+(?:doc|list)|dotnet\s+list)\b"
)


def command_of(record):
    try:
        value = record.args.get("command", "")
        if isinstance(value, str):
            return value
    except Exception:
        return ""
    return ""


def is_scratch(path):
    if path.startswith(("&", "/tmp/", "/dev/", "/proc/")):
        return True
    return path in ("/tmp", "/dev/null", "/proc")


def has_repo_path(command):
    for match in PATH_RE.finditer(command):
        if not is_scratch(match.group(0)):
            return True
    return False


def is_source_edit(command):
    repo_path = has_repo_path(command)
    if not repo_path and not (INPLACE_RE.search(command) and "/tmp/" not in command):
        return False
    if PY_WRITE_RE.search(command) or INPLACE_RE.search(command):
        return True
    if repo_path and MOVE_RE.search(command):
        return True
    for match in WRITE_TARGET_RE.finditer(command):
        target = match.group(1)
        if target is None:
            target = match.group(2)
        if target and not is_scratch(target):
            return True
    return False


def ran_check(command):
    return CHECK_RE.search(command) is not None


def inspected_external_source(command):
    return EXTERNAL_RE.search(command) is not None and READ_RE.search(command) is not None


class Candidate(Plugin):
    def __init__(self):
        super().__init__("reconcile-seen-precedent", "completion", INTERVENTION)
        self.sent = False

    def on_event(self, event):
        if self.sent or event.phase != "before_submit":
            return None

        edited = False
        checked = False
        external = False
        for record in event.history:
            command = command_of(record)
            if not command:
                continue
            if is_source_edit(command):
                edited = True
            if ran_check(command):
                checked = True
            if inspected_external_source(command):
                external = True

        if not (edited and checked and external):
            return None

        self.sent = True
        return Effect("message", self.intervention)


def create():
    return Candidate()
