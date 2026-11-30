"""Read a pair's Mini records by tool step, in pages that fit one Mini observation.

Tool steps are numbered from 0 by the harness's own reader
(transharness/runtime/trajectory.py: steps), the numbering patchcheck and
wrong_action_steps use.  Mini shows at most 10000 characters of a command's
output and cuts the middle beyond that, so every command here prints at most
about 8000 characters and says how to read the rest.

  traj task [--skip N]                     the task statement, without the harness's template around it
  traj list RUN [--from A] [--to B]        one line per tool step, 40 steps a page
  traj show RUN K [--part output|command|reasoning|text] [--skip N]
                                           one step: reasoning, text, command and result
  traj grep RUN REGEX [--from-match N]     matching lines of each step's fields, 50 a page
  traj dump RUN                            the whole run as text (redirect it to a file under /tmp)

RUN is win or lose.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from transharness.runtime import trajectory as mini_trajectory
from transharness.trajectories.profile import read

PAIR = Path("/work/pair")
PAGE = 8000
FIELD = 1800
LIST_PAGE = 40
GREP_PAGE = 50


def task_of(trajectory: dict) -> str:
    """The task inserted at {{task}} in the run's own instance template; the rest of that message is the harness's."""
    before, after = trajectory["agent"]["extra"]["agent_config"]["instance_template"].split("{{task}}")
    fixed = re.split(r"\{\{|\{%", after)[0]
    message = next(step["message"] for step in trajectory["steps"] if step["source"] == "user")
    if not message.startswith(before) or message.count(fixed) != 1:
        raise ValueError("the first user message does not follow the run's instance template")
    return message[len(before):message.index(fixed)]


def output_of(entry: dict) -> str:
    """The command's output as the agent saw it, decoded; marks what the original run elided."""
    try:
        result = json.loads(entry["observation"])
    except ValueError:
        return entry["observation"]
    if not isinstance(result, dict) or "returncode" not in result:
        return entry["observation"]
    if "output" in result:
        text = result["output"]
    else:
        text = (result.get("output_head", "") + f"\n[... {result.get('elided_chars', '?')} characters were cut by the"
                " original run and are not recorded ...]\n" + result.get("output_tail", ""))
    return text


def fields(entry: dict) -> dict:
    return {"reasoning": entry["reasoning"], "text": entry["text"],
            "command": str(entry["args"].get("command", entry["args"])), "output": output_of(entry)}


def clip(text: str, limit: int, hint: str) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[... {len(text) - limit} more characters: {hint} ...]"


def status(entry: dict) -> str:
    line = f"returncode {entry['returncode']}"
    return line + (f"; exception: {entry['exception_info']}" if entry["exception_info"] else "")


def show(run: str, entry: dict, part: str | None, skip: int) -> str:
    k = entry["index"]
    values = fields(entry)
    if part is not None:
        text = values[part][skip:]
        return (f"== {run} tool step {k}, {part}, characters {skip}..{skip + min(len(text), PAGE)}"
                f" of {len(values[part])} ==\n"
                + clip(text, PAGE, f"traj show {run} {k} --part {part} --skip {skip + PAGE}"))
    lines = [f"== {run} tool step {k} (model step {entry['model_step']}) ==", "-- reasoning --"]
    for name in ("reasoning", "text", "command"):
        if name != "reasoning":
            lines.append(f"-- {name} --")
        lines.append(clip(values[name], FIELD, f"traj show {run} {k} --part {name} --skip {FIELD}") or "(none)")
    lines += [f"-- result: {status(entry)} --",
              clip(values["output"], FIELD, f"traj show {run} {k} --part output --skip {FIELD}") or "(empty)"]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("task", "list", "show", "grep", "dump"))
    parser.add_argument("run", nargs="?", choices=("win", "lose"))
    parser.add_argument("items", nargs="*")
    parser.add_argument("--pair", type=Path, default=PAIR)
    parser.add_argument("--from", dest="start", type=int, default=0)
    parser.add_argument("--to", dest="end", type=int)
    parser.add_argument("--part", choices=("output", "command", "reasoning", "text"))
    parser.add_argument("--skip", type=int, default=0)
    parser.add_argument("--from-match", type=int, default=0)
    args = parser.parse_args()
    run = args.run or "lose"
    reader, trajectory = read(args.pair / run / "trajectory.json")
    task = task_of if reader is mini_trajectory else reader.task_text
    if args.command == "task":
        text = task(trajectory)[args.skip:]
        print("== task statement ==")
        print(clip(text, PAGE, f"traj task --skip {args.skip + PAGE}"))
        return
    if args.run is None:
        parser.error("RUN (win or lose) is required")
    entries = reader.steps(trajectory)
    if args.command == "list":
        end = min(len(entries) - 1, args.end if args.end is not None else args.start + LIST_PAGE - 1)
        print(f"{run}: tool steps {args.start}..{end} of 0..{len(entries) - 1}")
        for entry in entries[args.start:end + 1]:
            command = " ".join(str(entry["args"].get("command", entry["args"])).split())
            print(f"[{entry['index']}] m{entry['model_step']} rc={entry['returncode']}"
                  f"{' EXC' if entry['exception_info'] else ''} {command[:150]}")
        if end < len(entries) - 1:
            print(f"next page: traj list {run} --from {end + 1}")
        return
    if args.command == "show":
        if not args.items:
            parser.error("show needs a tool step K")
        k = int(args.items[0])
        if not 0 <= k < len(entries):
            parser.error(f"{run} has tool steps 0..{len(entries) - 1}")
        print(show(run, entries[k], args.part, args.skip))
        return
    if args.command == "grep":
        if not args.items:
            parser.error("grep needs a REGEX")
        pattern = re.compile(args.items[0], re.I)
        matches = [f"[{entry['index']}] {name}: {line.strip()[:120]}"
                   for entry in entries for name, value in fields(entry).items()
                   for line in value.splitlines() if pattern.search(line)]
        page = matches[args.from_match:args.from_match + GREP_PAGE]
        print(f"{len(matches)} matching lines; showing {args.from_match}..{args.from_match + len(page) - 1}")
        print("\n".join(page))
        if args.from_match + GREP_PAGE < len(matches):
            print(f"next page: traj grep {run} '{args.items[0]}' --from-match {args.from_match + GREP_PAGE}")
        return
    print(f"== task ==\n{task(trajectory)}")
    for entry in entries:
        values = fields(entry)
        print(f"\n== {run} tool step {entry['index']} (model step {entry['model_step']}) ==\n-- reasoning --\n"
              f"{values['reasoning']}\n-- text --\n{values['text']}\n-- command --\n{values['command']}\n"
              f"-- result: {status(entry)} --\n{values['output']}")


if __name__ == "__main__":
    main()
