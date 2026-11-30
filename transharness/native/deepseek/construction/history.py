"""Index the archived native DeepSeek Harness trials for candidate construction."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from transharness.native.deepseek.construction.trajectory import full_transcript, notification_events, pack_dsh_case, predicate_view
from transharness.native.deepseek.construction.support import label_tasks


def archived_attempts(root: Path) -> dict[str, list[dict[str, Any]]]:
    """Return scored, non-exception DSH trials; infrastructure records stay out."""
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    index = root / "index.jsonl"
    records = []
    if index.is_file():
        for line in index.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("overlay_role", "canonical") != "canonical" or row.get("exception"):
                continue
            trial = row["trial"]
            if not trial or Path(trial).name != trial or trial in {".", ".."} or "\\" in trial:
                raise ValueError("invalid archived trial name")
            path = (root / trial / "result.json").resolve(strict=True)
            if not path.is_relative_to(root.resolve()):
                raise ValueError("archived result escapes its root")
            records.append((path, row["task"]))
    else:
        records = [(path, None) for path in sorted(root.rglob("result.json"))]
    for result_path, canonical_task in records:
        if result_path.parent == root:
            continue
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if result.get("exception_info"):
            continue
        name = canonical_task if canonical_task is not None else result.get("task_name")
        reward = ((result.get("verifier_result") or {}).get("rewards") or {}).get("reward")
        if not name or reward is None:
            continue
        try:
            score = float(reward)
        except (TypeError, ValueError):
            continue
        case = result_path.parent
        if not any(p.is_file() for p in (case / "notifications.jsonl", case / "agent" / "notifications.jsonl")):
            continue
        out[str(name)].append({"task": str(name), "case": str(case), "reward": score, "passed": score >= .999})
    return dict(out)


def labels_from_archive(root: Path) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    attempts = archived_attempts(root)
    return attempts, label_tasks(attempts)


def predicate_case(case: Path, *, bundle: dict[str, str], forbidden: list[str],
                   bounded: bool = True) -> dict[str, Any] | None:
    packed = pack_dsh_case(case, bundle=bundle, forbidden=forbidden)
    return predicate_view(packed, bounded=bounded) if packed is not None else None


def _comparison(win: dict[str, Any], lose: dict[str, Any]) -> dict[str, Any]:
    win_counts = Counter(str(step.get("tool") or "") for step in win["steps"])
    lose_counts = Counter(str(step.get("tool") or "") for step in lose["steps"])
    return {
        "win_step_count": len(win["steps"]),
        "lose_step_count": len(lose["steps"]),
        "win_tool_counts": dict(sorted(win_counts.items())),
        "lose_tool_counts": dict(sorted(lose_counts.items())),
    }


def _notifications(case: Path) -> Path | None:
    for path in (case / "agent" / "notifications.jsonl", case / "notifications.jsonl"):
        if path.is_file():
            return path
    return None


def full_pair_inputs(*, pairs: list[dict[str, Any]], bundle: dict[str, str],
                     forbidden: list[str]) -> dict[str, Any]:
    """Complete paired transcripts and unbounded steps in source order."""
    inputs: dict[str, Any] = {}
    for pair in pairs:
        cases = Path(pair["winner"]), Path(pair["loser"])
        paths = [_notifications(case) for case in cases]
        steps = [predicate_case(case, bundle=bundle, forbidden=forbidden, bounded=False) for case in cases]
        if None in paths or None in steps:
            continue
        win, lose = steps
        inputs[f"pair_{len(inputs)}"] = {
            "win": win,
            "lose": lose,
            "win_transcript": full_transcript(notification_events(paths[0]), forbidden=forbidden),
            "lose_transcript": full_transcript(notification_events(paths[1]), forbidden=forbidden),
            "comparison": _comparison(win, lose),
        }
    return inputs
