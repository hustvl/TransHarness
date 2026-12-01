"""ATIF reader: zero-based tool indices, explicit model-step grouping, no invented results."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re


def read(path: Path) -> dict:
    value = json.loads(path.read_text())
    if value.get("schema_version") != "ATIF-v1.7":
        raise ValueError("expected archived ATIF-v1.7")
    return value


def _paired_observations(calls, observations, step_id):
    linked = [row for row in observations if row.get("source_call_id") is not None]
    if not linked:
        if len(observations) < len(calls):
            raise ValueError(f"ATIF step {step_id}: missing tool observations")
        return zip(calls, observations)

    call_ids = [call["tool_call_id"] for call in calls]
    by_id = {row["source_call_id"]: row for row in linked}
    if len(by_id) != len(linked) or len(set(call_ids)) != len(call_ids):
        raise ValueError(f"ATIF step {step_id}: duplicate tool call or observation ID")
    if set(call_ids) != by_id.keys():
        raise ValueError(f"ATIF step {step_id}: tool observations do not match call IDs")
    return ((call, by_id[call["tool_call_id"]]) for call in calls)


def steps(trajectory: dict) -> list[dict]:
    out = []
    model_step = 0
    for message in trajectory["steps"]:
        if message["source"] != "agent":
            continue
        calls = message.get("tool_calls") or []
        observations = (message.get("observation") or {}).get("results") or []
        for call, observation in _paired_observations(calls, observations, message["step_id"]):
            content = observation["content"]
            result = json.loads(content)
            if not isinstance(result, dict) or "returncode" not in result:
                raise ValueError("tool observation has no recorded returncode")
            out.append({"index": len(out), "model_step": model_step, "atif_step": message["step_id"],
                        "tool": call["function_name"], "args": call["arguments"],
                        "call_id": call["tool_call_id"], "observation": content,
                        "returncode": result["returncode"], "exception_info": result.get("exception_info") or "",
                        "not_executed": result.get("exception_info") == "action was not executed",
                        "reasoning": message.get("reasoning_content") or "", "text": message.get("message") or ""})
        model_step += 1
    return out


def task_text(trajectory: dict) -> str:
    return "\n\n".join(step["message"] for step in trajectory["steps"] if step["source"] == "user")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("task", "list", "show", "grep", "dump"))
    parser.add_argument("run", nargs="?", choices=("win", "lose"), default="lose")
    parser.add_argument("items", nargs="*")
    parser.add_argument("--pair", type=Path, default=Path("/work/pair"))
    parser.add_argument("--from", dest="start", type=int, default=0)
    parser.add_argument("--to", dest="end", type=int)
    args = parser.parse_args()
    trajectory = read(args.pair / args.run / "trajectory.json")
    if args.command == "task":
        print(task_text(trajectory))
        return
    if args.command == "dump":
        print(json.dumps(trajectory, ensure_ascii=False, indent=2))
        return
    entries = steps(trajectory)
    for entry in entries:
        index = entry["index"]
        if args.command == "list" and args.start <= index and (args.end is None or index <= args.end):
            command = str(entry["args"]).replace("\n", " ")
            print(f"[{index}] model={entry['model_step']} atif={entry['atif_step']} "
                  f"{entry['tool']} rc={entry['returncode']} {command[:180]}")
        elif args.command == "show":
            lo = int(args.items[0]); hi = int(args.items[1]) if len(args.items) > 1 else lo
            if lo <= index <= hi:
                print(json.dumps(entry, ensure_ascii=False, indent=2))
        elif args.command == "grep":
            pattern = args.items[0]
            for key in ("args", "observation", "reasoning", "text"):
                for line in str(entry[key]).splitlines():
                    if re.search(pattern, line, re.I):
                        print(f"[{index}] {key}: {line}")
    # Preserve extra format-error feedback attached to an ATIF model step in the raw dump;
    # it is never mislabeled as a second result for a single tool call.


if __name__ == "__main__":
    main()
