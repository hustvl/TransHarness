"""Validate the proposer-selected DSH policy surface."""
from __future__ import annotations

from typing import Any
from transharness.native.deepseek.construction.bundle import MODULE_SLOTS

DEFECT_SLOTS = MODULE_SLOTS


def validate_defect(record: dict[str, Any]) -> tuple[bool, str]:
    """A transferable defect: situation, wrong action, and remedy, in a patchable slot."""
    if record.get("transferable") is not True:
        return False, "defect record is not transferable"
    defect = record.get("defect")
    parts = ("situation", "wrong_action", "should")
    if not isinstance(defect, dict) or not all(isinstance(defect.get(k), str) and defect[k].strip() for k in parts):
        return False, "defect must state situation, wrong_action, and should"
    if record.get("target_module") not in DEFECT_SLOTS:
        return False, f"defect target_module must be one of {', '.join(DEFECT_SLOTS)}"
    steps = record.get("wrong_action_steps")
    if not (isinstance(steps, list) and len(steps) == 2
            and all(isinstance(s, int) and not isinstance(s, bool) for s in steps) and 0 <= steps[0] <= steps[1]):
        return False, "defect must give the losing run's wrong_action_steps as [first, last]"
    return True, "ok"


def validate_wrong_action(record: dict[str, Any], n_steps: int) -> tuple[bool, str]:
    """Bound the defect's wrong-action steps; the reviewer checks the prose diagnosis's evidence."""
    first, last = record["wrong_action_steps"]
    if last >= n_steps:
        return False, f"wrong_action_steps {[first, last]} lie outside the losing run's {n_steps} steps"
    return True, "ok"
