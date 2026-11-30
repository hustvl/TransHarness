"""Deterministic label_tasks pairing and native truncation inventory; no reconstructed text."""

from collections import defaultdict
import json
from pathlib import Path
from transharness.native.deepseek.construction.support import label_tasks
from transharness.native.qwen_code.runtime.trajectory import read, steps


def pairing(archive):
    attempts = defaultdict(list)
    for line in (archive / "index.jsonl").read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("overlay_role", "canonical") != "canonical" or row.get("exception"):
            continue
        if row.get("reward") not in (0, 1):
            continue
        trial = row["trial"]
        if not trial or Path(trial).name != trial or trial in {".", ".."} or "\\" in trial:
            raise ValueError("invalid archived trial name")
        for name in ("trajectory.json", "run-settings.json"):
            path = (archive / trial / "agent" / name).resolve(strict=True)
            if not path.is_relative_to(archive.resolve()):
                raise ValueError("archived source escapes its root")
        attempts[row["task"]].append(
            {**row, "case": row["trial"], "passed": row["reward"] == 1}
        )
    labels = label_tasks(attempts)
    pairs = [{"pair_id": f"p{i:04}", **p} for i, p in enumerate(labels["pairs"], 1)]
    chosen = []
    seen = set()
    for p in pairs:
        if p["task"] not in seen:
            chosen.append(p["pair_id"])
            seen.add(p["task"])
    return attempts, pairs, chosen, labels["B"]


def truncation_inventory(archive):
    prefix = "Tool output was too large and has been truncated"
    counts = defaultdict(int)
    calls = []
    for path in sorted(archive.glob("*/agent/trajectory.json")):
        for entry in steps(read(path)):
            if entry["observation"] is not None and entry["observation"].startswith(
                prefix
            ):
                # shell.ts:3240 truncates before Post; grep.ts:261 has a distinct
                # producer notice, so this envelope on grep is the scheduler pass.
                layer = (
                    "producer_shell"
                    if entry["tool"] == "run_shell_command"
                    else "post_hook_scheduler"
                )
                counts[layer] += 1
                calls.append(
                    {
                        "trial": path.parents[1].name,
                        "call_id": entry["call_id"],
                        "tool": entry["tool"],
                        "layer": layer,
                    }
                )
    return {
        "native_marker": prefix,
        "marked_calls": len(calls),
        "by_layer": dict(counts),
        "post_hook_affected_calls": counts["post_hook_scheduler"],
        "calls": calls,
        "qualification": (
            "Native envelopes only; shell producer envelopes are distinct. "
            "Historical records cannot split generic versus batch "
            "reductions or recover pre-hook text."
        ),
    }
