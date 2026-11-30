"""Evidence-grounded construction and semantic selection protocol; no model client."""

from __future__ import annotations

import json

from pathlib import Path

from transharness.native.deepseek.construction.bundle import MODULE_SLOTS as SLOTS

HARNESS_SOURCES = ("instruction", "mechanism", "absence", "none")

VERDICTS = ("pass", "fail")

def validate_defect(record: dict) -> tuple[bool, str]:
    """Validate the diagnosis, implicated slot, and evidence for the faulty action."""
    if record.get("transferable") is not True:
        return False, "defect record is not transferable"
    defect = record.get("defect")
    parts = ("situation", "wrong_action", "should")
    if not isinstance(defect, dict) or not all(isinstance(defect.get(k), str) and defect[k].strip() for k in parts):
        return False, "defect must state situation, wrong_action, and should"
    if record.get("target_module") not in SLOTS:
        return False, f"defect target_module must be one of {', '.join(SLOTS)}"
    wrong = record.get("wrong_action_steps")
    if not (isinstance(wrong, list) and len(wrong) == 2
            and all(isinstance(s, int) and not isinstance(s, bool) for s in wrong) and 0 <= wrong[0] <= wrong[1]):
        return False, "defect must give the losing run's wrong_action_steps as [first, last]"
    source = record.get("harness_source")
    if not isinstance(source, dict) or source.get("kind") not in HARNESS_SOURCES:
        return False, f"defect must give harness_source.kind as one of {', '.join(HARNESS_SOURCES)}"
    cited = source.get("steps")
    if source["kind"] != "none" and not (
            isinstance(source.get("harness_ref"), str) and source["harness_ref"].strip() and isinstance(cited, list)
            and all(isinstance(s, int) and not isinstance(s, bool) and s >= 0 for s in cited)):
        return False, "a harness_source other than none must give harness_ref and the losing run's steps (a list)"
    if source["kind"] == "absence" and not cited:
        return False, "an absence must cite the losing-run steps where the agent acted without the information"
    return True, "ok"

def threshold(final: dict, rules: dict) -> dict:
    """The fixed rules on one pair's host-only replay statistics."""
    if final.get("stage") != rules["stage"]:
        return {"passed": False, "failed": [f"stage is {final.get('stage')!r}, not {rules['stage']!r}"]}
    other = final["other_tasks"]
    n = other["lose_only"] + other["win_only"] + other["both"] + other["neither"]
    if n == 0:
        raise ValueError("no other pairs were replayed")
    values = {**other, "n_other_pairs": n, "both_fraction": round(other["both"] / n, 4),
              "unsolved_fired": final["unsolved"]["fired"], "unsolved_n": final["unsolved"]["n"]}
    failed = []
    limit = rules["other_pairs_both_fired_below_fraction"]  # null disables this rule
    if limit is not None and not other["both"] / n < limit:
        failed.append(f"acts on both runs of {other['both']}/{n} other pairs, "
                      f"not below {rules['other_pairs_both_fired_below_fraction']}")
    if rules["lose_only_at_least_win_only"] and other["lose_only"] < other["win_only"]:
        failed.append(f"acts on the losing run only in {other['lose_only']} other pairs, "
                      f"fewer than on the winning run only ({other['win_only']})")
    return {"passed": not failed, "failed": failed, "values": values}

def read_review(out: Path, checks=("diagnosis", "carry_over", "instruction")) -> dict:
    """The session's verdicts, or the protocol error that keeps the patch unselected."""
    try:
        answer = json.loads((out / "selection-review.json").read_text())
    except (OSError, ValueError) as exc:
        return {"protocol_error": f"selection-review.json unreadable: {exc}"}
    if not isinstance(answer, dict) or set(answer) != set(checks):
        return {"protocol_error": f"selection-review.json must have exactly the keys {list(checks)}"}
    for check in checks:
        item = answer[check]
        if not isinstance(item, dict) or item.get("verdict") not in VERDICTS:
            return {"protocol_error": f"{check}: verdict must be one of {VERDICTS}"}
        evidence = item.get("evidence")
        if not isinstance(evidence, list) or not evidence or not all(isinstance(e, str) and e.strip() for e in evidence):
            return {"protocol_error": f"{check}: evidence must be a list of non-empty strings"}
    if not (out / "selection-review.md").is_file():
        return {"protocol_error": "selection-review.md is missing"}
    return {"verdicts": {check: answer[check]["verdict"] for check in checks},
            "passed": all(answer[check]["verdict"] == "pass" for check in checks)}
