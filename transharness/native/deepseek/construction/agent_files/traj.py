#!/usr/bin/env python3
"""Read the pair's raw DSH event logs by tool step.

Tool steps are numbered from 0 by the project's own parser
(lib/construction/trajectory.py: pack_dsh_events), the numbering the checker
and the defect's wrong_action_steps use.

  traj task                          the task statement
  traj list RUN [--from A] [--to B]  one line per tool step
  traj show RUN K [K2] [--max N]     steps K..K2 in full, with the reasoning and text before each
  traj grep RUN REGEX                matching lines of each step's call, result, or preceding reasoning
  traj messages RUN                  task, harness and plugin messages, and turn ends
  traj dump RUN                      the whole run as text (redirect it to a file under /tmp)

RUN is win or lose.
"""
from __future__ import annotations

import argparse
import json
import re
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))

from construction.trajectory import (  # noqa: E402
    _arguments, _blocks_text, _data, _tool_result, _tool_result_call_id, _type, full_transcript, notification_events)

# /work/tools/traj reads /work/pair.
PAIR = Path(__file__).resolve().parent.parent / "pair"


def events(run: str) -> list[dict]:
    if run not in ("win", "lose"):
        sys.exit("RUN must be win or lose")
    return notification_events(PAIR / run / "notifications.jsonl")


def entries(run: str) -> list[dict]:
    """The run in order, as full_transcript reads it: messages, model text, and numbered tool steps."""
    out: list[dict] = []
    pending: dict[str, dict] = {}
    index = 0
    for event in events(run):
        kind, data = _type(event), _data(event)
        if kind == "user/message":
            source = data.get("source") if isinstance(data.get("source"), dict) else {}
            label = " ".join(str(source[k]) for k in ("kind", "plugin") if source.get(k))
            out.append({"kind": "message", "label": label, "text": _blocks_text(data.get("content"))})
        elif kind == "assistant/message":
            message = data.get("message") if isinstance(data.get("message"), dict) else {}
            blocks = [b for b in message.get("content") or []
                      if not (isinstance(b, dict) and b.get("type") == "tool-call")]
            if blocks:
                out.append({"kind": "assistant", "turn": data.get("turn"), "step": data.get("step"),
                            "text": _blocks_text(blocks)})
        elif kind in {"tool/call", "tool-call", "assistant/tool-call"}:
            pending[str(data.get("callId") or "")] = {
                "tool": str(data.get("name") or data.get("tool") or ""), "args": _arguments(data.get("arguments")),
                "model_step": data.get("step")}
        elif kind in {"tool/result", "tool-result", "tools/result"}:
            call = pending.pop(_tool_result_call_id(data), None) or {"tool": "", "args": {}, "model_step": None}
            result, ok = _tool_result(data)
            out.append({"kind": "tool", "index": index, **call, "obs": result, "ok": ok})
            index += 1
        elif kind == "turn/end":
            out.append({"kind": "turn_end", "text": json.dumps(data.get("reason"), ensure_ascii=False)})
    return out


def clip(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n...[{len(text) - 2 * half} chars omitted; use --max 0 for all]...\n{text[-half:]}"


def one_line(value: object, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def show_tool(entry: dict, limit: int) -> str:
    return (f"=== step {entry['index']}  tool={entry['tool']}  ok={entry['ok']}  model_step={entry['model_step']}\n"
            f"args: {clip(json.dumps(entry['args'], ensure_ascii=False), limit)}\n"
            f"result:\n{clip(entry['obs'], limit)}")


def main() -> None:
    # Output piped into head or tail ends quietly, as a shell command's would.
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("task", "list", "show", "grep", "messages", "dump"))
    ap.add_argument("args", nargs="*")
    ap.add_argument("--from", dest="start", type=int, default=0)
    ap.add_argument("--to", dest="end", type=int, default=None)
    ap.add_argument("--max", type=int, default=4000, help="characters per text field; 0 for no limit")
    a = ap.parse_args()
    if a.cmd == "task":
        first = next(e for e in entries("lose") if e["kind"] == "message")
        print(first["text"])
        return
    if not a.args:
        sys.exit("give RUN (win or lose)")
    run = a.args[0]
    if a.cmd == "dump":
        print(full_transcript(events(run)))
        return
    rows = entries(run)
    if a.cmd == "messages":
        for e in rows:
            if e["kind"] in ("message", "turn_end"):
                print(f"=== {e['kind']} {e.get('label', '')}\n{clip(e['text'], a.max)}\n")
        return
    if a.cmd == "list":
        for e in rows:
            if e["kind"] == "tool" and a.start <= e["index"] and (a.end is None or e["index"] <= a.end):
                print(f"[{e['index']}] m{e['model_step']} {e['tool']}{'' if e['ok'] else ' (failed)'} "
                      f"{one_line(e['args'], 140)} | {one_line(e['obs'], 90)}")
        return
    if a.cmd == "show":
        if len(a.args) < 2:
            sys.exit("give RUN K [K2]")
        lo = int(a.args[1])
        hi = int(a.args[2]) if len(a.args) > 2 else lo
        before: list[dict] = []
        for e in rows:
            if e["kind"] != "tool":
                before.append(e)
                continue
            if lo <= e["index"] <= hi:
                for b in before:
                    head = (f"assistant turn {b['turn']} step {b['step']}" if b["kind"] == "assistant"
                            else f"{b['kind']} {b.get('label', '')}")
                    print(f"--- {head}\n{clip(b['text'], a.max)}")
                print(show_tool(e, a.max) + "\n")
            before = []
        return
    if a.cmd == "grep":
        if len(a.args) < 2:
            sys.exit("give RUN REGEX")
        pattern = re.compile(a.args[1], re.I)
        thought = ""
        for e in rows:
            if e["kind"] == "assistant":
                thought += e["text"] + "\n"
                continue
            if e["kind"] != "tool":
                continue
            for where, text in (("reasoning", thought), ("args", json.dumps(e["args"], ensure_ascii=False)),
                                ("result", e["obs"])):
                for line in text.splitlines():
                    if pattern.search(line):
                        print(f"[{e['index']}] {where}: {one_line(line, 200)}")
            thought = ""


if __name__ == "__main__":
    main()
