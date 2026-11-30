"""Small file and source-archive helpers for native construction."""
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from transharness.runtime.support import write_json as dump_json


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def split_b(tasks: list[str]) -> tuple[list[str], list[str]]:
    """B-hold is 1/4 of B, B-inner the other 3/4.

    Order is sha1(task name), so the cut does not depend on rewards or on
    which skill is being tested. A single B task is hold, so promotion exists.
    """
    ordered = sorted(tasks, key=lambda name: hashlib.sha1(name.encode("utf-8")).hexdigest())
    if not ordered:
        return [], []
    n_hold = max(1, len(ordered) // 4)
    hold = sorted(ordered[:n_hold])
    inner = sorted(ordered[n_hold:])
    return inner, hold


def label_tasks(attempts: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    a: list[str] = []
    b: list[str] = []
    pairs: list[dict[str, Any]] = []
    incomplete: list[str] = []
    for task, rows in sorted(attempts.items()):
        done = [r for r in rows if r.get("reward") is not None]
        if not done:
            incomplete.append(task)
            continue
        wins = [r for r in done if r.get("passed")]
        loses = [r for r in done if not r.get("passed")]
        if wins:
            a.append(task)
            if loses:
                # Every win×lose is a pair so different trajectories stay usable.
                wins_s = sorted(wins, key=lambda r: str(r["case"]))
                loses_s = sorted(loses, key=lambda r: str(r["case"]))
                for w in wins_s:
                    for lose in loses_s:
                        pairs.append(
                            {
                                "task": task,
                                "winner": w["case"],
                                "loser": lose["case"],
                            }
                        )
        else:
            b.append(task)
    b_inner, b_hold = split_b(b)
    return {
        "A": a,
        "B": b,
        "B_inner": b_inner,
        "B_hold": b_hold,
        "pairs": pairs,
        "incomplete": incomplete,
        "n_attempts": {t: len(v) for t, v in attempts.items()},
    }

def forbidden_from_lock(lock: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for t in lock.get("tasks") or []:
        names.extend([t.get("name") or "", t.get("repo") or "", t.get("org") or ""])
    return [n for n in names if n]

def _redact(text: str, forbidden: list[str]) -> str:
    out = text
    for name in forbidden:
        if not name:
            continue
        out = re.sub(re.escape(name), "[REDACTED]", out, flags=re.I)
    return out


def _redact_obj(obj: Any, forbidden: list[str]) -> Any:
    if isinstance(obj, str):
        return _redact(obj, forbidden)
    if isinstance(obj, list):
        return [_redact_obj(x, forbidden) for x in obj]
    if isinstance(obj, dict):
        return {k: _redact_obj(v, forbidden) for k, v in obj.items()}
    return obj
