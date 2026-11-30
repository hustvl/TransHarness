"""Paged native Qwen ATIF inspection. Tool indices are zero based; pages <=8000 characters."""

import argparse
import json
from pathlib import Path
import re
from transharness.native.qwen_code.runtime.trajectory import read, steps

PAGE = 8000


def task_of(record):
    return next(s["message"] for s in record["steps"] if s["source"] == "user")


def fields(entry):
    return {
        "reasoning": entry["reasoning"],
        "text": entry["text"],
        "command": entry["tool"] + " " + json.dumps(entry["args"], ensure_ascii=False),
        "output": entry["observation"]
        if not entry["missing_observation"]
        else "[native record has no result]",
    }


def page(text, skip, hint):
    tail = f"\n[next: {hint}]"
    budget = PAGE - len(tail)
    if len(text) - skip <= PAGE:
        return text[skip:]
    return text[skip : skip + budget] + tail.replace("{next}", str(skip + budget))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["task", "list", "show", "grep", "dump"])
    p.add_argument("run", nargs="?", choices=["win", "lose"])
    p.add_argument("items", nargs="*")
    p.add_argument("--pair", type=Path, default=Path("/work/pair"))
    p.add_argument("--from", dest="start", type=int, default=0)
    p.add_argument("--to", type=int)
    p.add_argument("--part", choices=["reasoning", "text", "command", "output"])
    p.add_argument("--skip", type=int, default=0)
    p.add_argument("--from-match", type=int, default=0)
    a = p.parse_args()
    record = read(a.pair / (a.run or "lose") / "trajectory.json")
    if a.command == "task":
        print(page(task_of(record), a.skip, "traj task --skip {next}"))
        return
    if a.run is None:
        p.error("RUN required")
    entries = steps(record)
    if a.command == "list":
        end = min(len(entries), a.to + 1 if a.to is not None else a.start + 40)
        text = "\n".join(
            f"[{s['index']}] m{s['modelStep']} ok={s['ok']} {fields(s)['command'][:150]}"
            for s in entries[a.start : end]
        )
        print(page(text, 0, f"traj list {a.run} --from {end}"))
        return
    if a.command == "show":
        if not a.items:
            p.error("tool step required")
        s = entries[int(a.items[0])]
        values = fields(s)
        text = (
            values[a.part]
            if a.part
            else "\n".join(f"-- {k} --\n{v}" for k, v in values.items())
        )
        print(
            page(
                text,
                a.skip,
                f"traj show {a.run} {s['index']}"
                + (f" --part {a.part}" if a.part else "")
                + " --skip {next}",
            )
        )
        return
    if a.command == "grep":
        if not a.items:
            p.error("REGEX required")
        pattern = re.compile(a.items[0], re.I)
        matches = [
            f"[{s['index']}] {k}: {line[:120]}"
            for s in entries
            for k, v in fields(s).items()
            for line in v.splitlines()
            if pattern.search(line)
        ]
        print(
            page(
                "\n".join(matches[a.from_match : a.from_match + 50]),
                0,
                f"traj grep {a.run} {a.items[0]!r} --from-match {a.from_match + 50}",
            )
        )
        return
    print(task_of(record))
    for s in entries:
        print(f"\n== tool step {s['index']}, model step {s['modelStep']} ==")
        for k, v in fields(s).items():
            print(f"-- {k} --\n{v}")


if __name__ == "__main__":
    main()
