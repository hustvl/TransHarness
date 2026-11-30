"""agent_loop patch: nudge a run that has only been reading to put a change on disk.

The trigger reads only the shape of the run so far - how many tool steps it has
spent, and whether any command in any of those steps could have created or
changed file content.  It says nothing about which task, repository, language,
file or tool is involved, so it holds for any change-imposing task.
"""
import re

from transharness.runtime.api import Effect, Plugin

INTERVENTION = (
    "Many steps have passed and nothing on disk has changed. If the task asks "
    "for a change, stop settling open questions by reading: write your best "
    "current version to disk now, then check and improve it by running it "
    "there. A revisable draft beats another search, and less time may remain "
    "than you assume."
)

# Read-only steps with no artifact before the run is nudged, at most once.
MIN_STEPS_WITHOUT_ARTIFACT = 10

# Generic shapes of "this command could have put content on disk": output
# redirection to a file, in-place editors and patching, file copy/move,
# interactive editors, extraction and download to a file, and write-mode file
# APIs in an inline script.  Any hit means the run is producing something, so
# the nudge is withheld.  \x22 and \x27 are the two quote characters.
WRITE_SHAPES = (
    r"\s>>?\s*(?!/dev/null|/dev/stdout)[\x22\x27]?[\w.~/$@{%-]",
    r"\btee\b",
    r"\bsed\b[^\n|;&]*\s-i\b",
    r"\bperl\b[^\n|;&]*\s-i\b",
    r"\bpatch\b\s*[-<]",
    r"\b(cp|mv|rsync|install)\s+\S",
    r"\bgit\s+(apply|checkout|switch|restore|commit|revert|cherry-pick|am|stash)\b",
    r"\b(vi|vim|nvim|nano|pico|emacs|joe)\s+\S",
    r"\btar\s+-?[a-z]*[xa][a-z]*\s",
    r"\b(unzip|unrar|gunzip|bunzip2|unxz)\b",
    r"\b(wget|curl)\b[^\n|;&]*\s(-O|--output)\b",
    r"open\s*\([^()\n]*,\s*[\x22\x27][wax]",
    r"\.(write|writelines|save|dump|to_csv|to_json)\s*\(",
    r"\b(writeFile|WriteAllText|SaveAs)\b",
)

SHELL_TOOLS = ("terminal_batch", "bash", "bash_command", "shell", "")


def _payloads(args):
    """Every command text this recorded step asked the harness to run."""
    texts = []
    try:
        batch = args.get("commands")
    except AttributeError:
        batch = None
    if isinstance(batch, (list, tuple)):
        for item in batch:
            if isinstance(item, str):
                texts.append(item)
                continue
            try:
                value = item.get("keystrokes") or item.get("command") or item.get("input")
            except AttributeError:
                value = None
            if isinstance(value, str):
                texts.append(value)
        return texts
    for key in ("keystrokes", "command", "input", "text"):
        try:
            value = args.get(key)
        except AttributeError:
            value = None
        if isinstance(value, str):
            texts.append(value)
    return texts


def _changes_files(record):
    """True when this tool step could have written content to disk."""
    if record.tool not in SHELL_TOOLS:
        return False
    for text in _payloads(record.args):
        for shape in WRITE_SHAPES:
            if re.search(shape, text):
                return True
    return False


def _inspected_only(history):
    for record in history:
        if _changes_files(record):
            return False
    return True


class WriteEarly(Plugin):
    """One message, at the first step after the reading has stopped paying off."""

    sent = False

    def on_event(self, event):
        if event.phase != "before_query" or self.sent:
            return None
        if len(event.history) < MIN_STEPS_WITHOUT_ARTIFACT:
            return None
        if not _inspected_only(event.history):
            return None
        self.sent = True
        return Effect("message", self.intervention)


def create(*args, **kwargs):
    return WriteEarly(name="write-your-change-now", slot="agent_loop",
                      intervention=INTERVENTION)
