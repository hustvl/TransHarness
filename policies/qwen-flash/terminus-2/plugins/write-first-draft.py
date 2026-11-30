"""agent_loop patch: tell a run that has spent many steps inspecting and has put no change
into the project, before its next model step, to land a first draft instead."""

import re

from transharness.runtime.api import Effect, Plugin

PLUGIN_NAME = "write-first-draft"

INTERVENTION = (
    "Many steps have passed. If nothing so far has changed a project file, make the first "
    "change now: where reading cannot settle a question, choose the answer the task statement "
    "implies, however incomplete, and write it. Then keep reading, testing and correcting that "
    "draft - a change in the tree yields evidence inspection cannot."
)

# Investigation has had room to work; after this many finished tool steps a run that has
# still written nothing is spending its budget on context instead of on a change.
STEP_THRESHOLD = 20

# A throwaway file outside the working tree is not a change to the project.
SCRATCH_TARGET = re.compile(
    r"^(?:/tmp\b|/var/tmp\b|/private/tmp\b|/dev\b|/proc\b|/sys\b|\$\{?\w*TMPDIR)",
    re.I,
)

# Where a command can begin inside a proposed call: start of the text, or after a shell
# separator, quote or substitution. Anchoring verbs here keeps a search word such as
# "install" or "patch" inside a grep pattern from being read as an action.
CMD = r"(?:^|[\s;&|`(])"

# Call forms that can put bytes into project files: in-place editors, writers, removers,
# copy/move/link, VCS mutations, interactive editors, archive unpacking, saved downloads,
# formatters run in write mode, code opening a handle for writing, and scripts being
# executed. Build, test and vet invocations are deliberately not writes: they do not change
# sources. Generic call syntax only - no task, file, identifier or value of any run.
MUTATING_FORMS = (
    CMD + r"sed\b[^\n]*?(?:\s-i\b|\s--in-place\b)",
    CMD + r"(?:perl|ruby|python3?|node|awk|gawk)\b[^\n]*?\s-i(?:\S+)?\b",
    CMD + r"(?:tee|patch|diff3)\s+\S",
    CMD + r"(?:truncate|touch|mkdir|rmdir|rsync|unlink|shred|install)\s+\S",
    CMD + r"(?:cp|mv|ln|rm)\s+\S",
    CMD + r"dd\b[^\n]*\bof=\S",
    CMD + r"git\s+(?:add|am|apply|checkout|commit|merge|mv|rebase|restore|revert|stash|clean)\b",
    CMD + r"(?:svn|hg)\s+(?:add|commit|mv|rm|copy)\b",
    CMD + r"(?:vim|vi|nvim|nano|pico|edit|emacs|helix|micro|ex|ed)\s+\S",
    CMD + r"tar\b\s+(?:-\S*[xX]\S*|[a-zA-Z]*x[a-zA-Z]*)(?:\s|$)",
    CMD + r"(?:7z|bsdtar|cpio|jar|xar)\s+x\b",
    CMD + r"(?:unzip|gunzip|bunzip2|uncompress)\b(?!\s*-l\b)",
    CMD + r"(?:curl|wget)\b[^\n]*?(?:\s-o\b|\s-O\b|--output)",
    CMD + r"(?:gofmt|black|isort|prettier|rustfmt|clang-format|yapf|autopep8|eslint|buf)\b[^\n]*?(?:\s-w\b|--write\b|--fix\b)",
    CMD + r"go\s+generate\b",
    CMD + r"(?:python3?|pypy|node|deno|bun|ruby|perl|php|bash|zsh|sh|dash|tclsh|Rscript)\s+[\w./~$-]*\.(?:py|js|mjs|ts|rb|pl|php|sh|bash|zsh|tcl|r)\b",
    CMD + r"\.(?:/|\\)[\w./\\-]+\.(?:sh|bash|zsh|py|rb|pl|php|js|exe|out|bat)\b",
    CMD + r"(?:source)\s+\S+\.(?:sh|bash|zsh)\b",
    CMD + r"(?:Set-Content|Out-File|Add-Content|Remove-Item|New-Item|Move-Item|Copy-Item)\b",
    r"--in-place\b",
    # code that opens a handle for writing, wherever it appears (script bodies typed inline)
    r"\b(?:write_text|write_bytes|fwrite|writefile|saveas|savefig|to_csv|to_json)\s*\(",
    r"\b\w*(?:f|fp|fh|file|handle|out|dst|target|src)\w*\s*\.\s*write\s*\(",
    r"open\s*\([^()\n]*(?:[\"'][rwa+t]*[wa][br+t]*[\"']|\bmode\s*=)",
)
MUTATING_FORM = re.compile("(?:%s)" % "|".join("(?:%s)" % one for one in MUTATING_FORMS), re.I)

# Output redirection "> path" / ">> path"; stderr merges ("2>", "&>") and quoted prose are
# not writes, so the captured target must still look like a path.
REDIRECT_TARGET = re.compile(r"(?<![0-9&<>])>{1,2}[ \t]*([^\s;&|<>\"']+)")
PATHLIKE = re.compile(r"^(?:\S*[/\\]|\S*\.[A-Za-z])")


def text_of(value):
    if isinstance(value, str):
        return value
    return ""


def call_text(record):
    """The commands a call proposed, whatever shape the native schema has."""
    parts = []
    args = record.args
    for key in ("command", "keystrokes", "input", "code"):
        parts.append(text_of(args.get(key, "")))
    for item in args.get("commands", ()) or ():
        if isinstance(item, str):
            parts.append(item)
            continue
        for key in ("keystrokes", "command", "input", "code"):
            parts.append(text_of(item.get(key, "")))
    joined = "\n".join(piece for piece in parts if piece)
    return joined if joined else "%r" % (args,)


def changes_a_file(text):
    if MUTATING_FORM.search(text):
        return True
    for match in REDIRECT_TARGET.finditer(text):
        target = match.group(1)
        if PATHLIKE.match(target) and not SCRATCH_TARGET.match(target):
            return True
    return False


def produced_any_change(history):
    for record in history:
        if changes_a_file(call_text(record)):
            return True
    return False


class WriteFirstDraft(Plugin):
    sent = False

    def on_event(self, event):
        if event.phase != "before_query" or self.sent:
            return None
        if len(event.history) < STEP_THRESHOLD:
            return None
        if produced_any_change(event.history):
            return None
        self.sent = True
        return Effect("message", self.intervention)


def create(intervention=None):
    text = intervention if isinstance(intervention, str) and intervention.strip() else INTERVENTION
    return WriteFirstDraft(PLUGIN_NAME, "agent_loop", text)
