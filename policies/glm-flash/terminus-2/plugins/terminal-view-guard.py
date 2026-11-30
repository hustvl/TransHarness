"""Flag the moment a shared terminal view silently drops most of a batch's output.

The target reader returns one shared view per provider reply. When a reply runs
several printing commands, the reader can fall back to the visible screen, so
only the tail of what the agent asked for stays visible and nothing marks the
rest as missing. The model then reasons from output it never received, and can
report a review it did not see. This plugin recognises that shape from the tool,
the form of its arguments and the size of the returned view - never from the
content of a particular run - and, before the next model step, asks the agent to
re-request the missing pieces in separate bounded commands.

The rule is stated once at session start and then repeated a few times, never
twice in a row, so a run that keeps every view small is not nagged and a run
that never batches commands is not touched.
"""

import json
import re

from transharness.runtime.api import Effect, Plugin

INTERVENTION = (
    "Each reply gets one shared terminal view back, so when several commands print "
    "together the view may hold only the last screen. If output you asked for is "
    "missing from a view, re-run just that part in its own bounded command (narrow "
    "line range, head, tail, or grep) before you base any conclusion on it."
)

MAX_ACTIVATIONS = 7
MIN_STEP_GAP = 15
MAX_VIEW_LINES = 45
MIN_STATEMENTS = 2
MIN_RANGE_LINES = 100
MIN_REPORTED_STATEMENTS = 4
MAX_TAIL_RECORDS = 6

_NEW_OUTPUT = "New Terminal Output:"
_HEREDOC = re.compile(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_.-]*)")
_SED_RANGE = re.compile(r"\bsed\s+(?:[^'\"]*?)-n\s+(?:'[^']*'|\"[^\"]*\")")
_LINE_SPAN = re.compile(r"(\d+)\s*,\s*(\d+)\s*p")
_SPLITTERS = re.compile(r";|&&|\|\|")
_KEYS = ("keystrokes", "command")


def statements(keystrokes):
    """Count the printed statements of one batch; heredoc bodies are not commands."""
    total = 0
    pending = None
    for line in keystrokes.split("\n"):
        stripped = line.strip()
        if pending is not None:
            if stripped == pending:
                pending = None
            continue
        if not stripped:
            continue
        marker = _HEREDOC.search(stripped)
        if marker:
            pending = marker.group(1)
        total += len([part for part in _SPLITTERS.split(stripped) if part.strip()])
    return total


def range_lines(keystrokes):
    """Lines an explicit ``sed -n 'a,bp'``-style range asks a listing to print."""
    total = 0
    for chunk in _SED_RANGE.findall(keystrokes):
        for first, last in _LINE_SPAN.findall(chunk):
            total += max(0, int(last) - int(first) + 1)
    return total


def _key_of(mapping):
    for key in _KEYS:
        value = mapping.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def keystrokes_of(args):
    """Keystrokes of one recorded action, in any native argument shape."""
    if not isinstance(args, dict):
        return ""
    direct = _key_of(args)
    if direct:
        return direct
    commands = args.get("commands")
    if isinstance(commands, str):
        return commands
    if isinstance(commands, (list, tuple)):
        parts = []
        for item in commands:
            if isinstance(item, dict):
                part = _key_of(item)
                if part:
                    parts.append(part)
            elif isinstance(item, str) and item:
                parts.append(item)
        return "\n".join(parts)
    return ""


def view_text(observation):
    """Model-visible text of one result, unwrapped when it is recorded as JSON."""
    text = observation or ""
    stripped = text.lstrip()
    if not stripped.startswith("{") or '"results"' not in stripped:
        return text
    data = None
    try:
        data = json.loads(stripped)
    except:
        return text
    if not isinstance(data, dict):
        return text
    for key in ("content", "observation"):
        single = data.get(key)
        if isinstance(single, str) and single:
            return single
    results = data.get("results")
    if not isinstance(results, list):
        return text
    parts = []
    for item in results:
        if isinstance(item, dict):
            parts.append(str(item.get("content") or ""))
        else:
            parts.append(str(item))
    return "\n".join(parts)


def tail_records(history):
    """The most recent records: one reply, or the last few calls of one."""
    if not history:
        return []
    count = 0
    tail = []
    index = len(history) - 1
    while index >= 0 and count < MAX_TAIL_RECORDS:
        record = history[index]
        tail.append(record)
        count += 1
        if record.model_step != history[-1].model_step:
            break
        index -= 1
    tail.reverse()
    return tail


class TerminalViewGuard(Plugin):
    def __init__(self):
        super().__init__(
            name="terminal-view-guard",
            slot="agent_loop",
            intervention=INTERVENTION,
        )
        self.started = False
        self.sent = 0
        self.last_step = None

    def on_event(self, event):
        if event.phase == "session_start":
            if self.started:
                return None
            self.started = True
            self.sent += 1
            return Effect("message", INTERVENTION)
        if event.phase != "before_query" or not event.history:
            return None
        if self.sent >= MAX_ACTIVATIONS:
            return None
        if self.last_step is not None and event.tool_step - self.last_step < MIN_STEP_GAP:
            return None
        tail = tail_records(event.history)
        if not tail:
            return None
        view = view_text(tail[-1].observation)
        if not view:
            return None
        batch = "\n".join(keystrokes_of(record.args) for record in tail)
        asked = statements(batch)
        wide = range_lines(batch)
        lines = view.count("\n")
        if lines > MAX_VIEW_LINES:
            if wide < 3 * lines or view.startswith(_NEW_OUTPUT):
                return None
        if not batch:
            # The reader kept no arguments: only a fallback screen counts, because
            # that is the reader's own "I could not tell what is new" signal.
            if view.startswith(_NEW_OUTPUT):
                return None
        elif asked < MIN_STATEMENTS and wide < MIN_RANGE_LINES:
            return None
        elif (not view.startswith(_NEW_OUTPUT)) and asked < MIN_REPORTED_STATEMENTS and wide < MIN_RANGE_LINES:
            return None
        self.sent += 1
        self.last_step = event.tool_step
        return Effect("message", INTERVENTION)


def create():
    return TerminalViewGuard()
