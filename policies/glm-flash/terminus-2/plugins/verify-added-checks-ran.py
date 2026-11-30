"""One agent_loop rule for Terminus2-style terminal runs.

A verification run whose pass summary is textually unchanged from an earlier
run cannot carry information about the files edited in between.  On this target
the native terminal reader shows only an aggregate summary line of such a run
and never a shell exit status, so this rule surfaces that gap once, at the step
where the agent is about to read the repeated summary.

Allowed imports only (re, json, transharness.runtime.api); state lives on the
per-run plugin instance; no file, process or environment access.
"""
import re

from transharness.runtime.api import Effect, Plugin

INTERVENTION = "This run's pass summary is identical to one you saw earlier, so it may not exercise what you changed since. Before relying on it, confirm a check that covers your change actually ran after your last edit: its own name, count, or result should appear in that run's output. If it does not, run that check standalone."

# A pass or fail summary line of a test or check runner: a count followed by a
# unit or status word, the shape every common runner uses to close a run.
# Deliberately generic: no runner name, no runner output format from any
# particular repository, and no value seen in a run.
SUMMARY_LINE = re.compile(
    r"(?im)\b\d[\d,]*(?:\.\d+)?\s*"
    r"(?:assertions?|tests?|specs?|examples?|expectations?|checks?|scenarios?|cases?"
    r"|passing|failing|passed|failed|ok)\b"
)

# Redirections and commands that change files.  Arrow characters that appear in
# printed source are removed first so writing code out does not count as a write.
REDIRECT_NOISE = ("2>&1", "&>", "1>", "2>", "=>", "->", ">=", "<<=")
MUTATING_TOKENS = (
    ">>", "tee ", "touch ", "truncate ", "mkfifo", "sed -i", "sed --in-place",
    " rm ", "rmdir ", " mv ", " cp ", " ln ", "patch ", "git apply", "git commit",
    "git checkout", "git restore", "git stash", "git reset", "git merge",
    "npm install", "npm add", "pnpm add", "yarn add", "pip install",
    "pip3 install", "make install", "cmake --install", "write_text(",
    "write_bytes(", "writeFileSync", "writeFile(", "os.replace(",
)
# A helper script that opens a file for writing, as heredoc patches do.
SCRIPT_WRITE = re.compile(r"\bopen\s*\([^)]*['\"]w[b+]?['\"]")


class SummaryUnchanged(Plugin):
    """Fire once, before the model step that follows a repeated pass summary."""

    def __init__(self, name, slot, intervention):
        super().__init__(name=name, slot=slot, intervention=intervention)
        self.fired = False

    def on_event(self, event):
        if event.phase != "before_query" or self.fired:
            return None
        if not self.repeatAfterEdit(event.history):
            return None
        self.fired = True
        return Effect("message", self.intervention)

    def repeatAfterEdit(self, history):
        """True when a summary line reappears after files were edited in between."""
        writes = []
        first = {}
        last = {}
        for record in history:
            for key in self.summaries(record.observation):
                first.setdefault(key, record.index)
                last[key] = record.index
            if self.mutating(record.args):
                writes.append(record.index)
        for key, seen in first.items():
            end = last[key]
            if end > seen and any(seen < index < end for index in writes):
                return True
        return False

    def summaries(self, observation):
        if not observation:
            return ()
        return {match.strip().lower() for match in SUMMARY_LINE.findall(observation)}

    def mutating(self, args):
        for text in self.argStrings(args):
            cleaned = text
            for noise in REDIRECT_NOISE:
                cleaned = cleaned.replace(noise, " ")
            if ">" in cleaned:
                return True
            if any(token in cleaned for token in MUTATING_TOKENS):
                return True
            if SCRIPT_WRITE.search(cleaned):
                return True
        return False

    def argStrings(self, args):
        if not args:
            return ()
        for name in ("keystrokes", "command", "commands", "script", "code"):
            if name in args:
                return self.flatten(args[name])
        return self.flatten(args.values())

    def flatten(self, value):
        if value is None:
            return ()
        if isinstance(value, str):
            return (value,)
        if isinstance(value, dict):
            return sum((self.flatten(item) for item in value.values()), ())
        if isinstance(value, (list, tuple, set)):
            return sum((self.flatten(item) for item in value), ())
        return (str(value),)


def create():
    return SummaryUnchanged("verify-added-checks-ran", "agent_loop", INTERVENTION)
