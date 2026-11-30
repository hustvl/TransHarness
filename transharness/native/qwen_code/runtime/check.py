"""Language-independent Mini gate rules plus the four-slot JavaScript AST gate.

This is a phase-two library, not the phase-three evolution/checker workflow.
"""

import json
from pathlib import Path
import subprocess

from transharness.evolution.check import (
    gate as mini_gate,
    validate_defect as mini_validate_defect,
)
from .runtime import DEFAULT_ROOT, host_node

SLOTS = ("agent_loop", "observation", "tools", "completion")


def validate_defect(record):
    if record.get("target_module") not in SLOTS:
        return False, f"target_module must be one of {SLOTS}"
    return mini_validate_defect(record)


def static_gate(source: str) -> list[str]:
    runner = (
        "import {gate} from './gate.mjs'; let s=''; for await(const c "
        "of process.stdin)s+=c; "
        "try{gate(s)}catch(e){console.error(String(e));process.exitCode=1}"
    )
    result = subprocess.run(
        [str(host_node()), "--input-type=module", "-e", runner],
        cwd=Path(__file__).parent,
        input=source,
        text=True,
        capture_output=True,
        timeout=20,
    )
    return [result.stderr.strip()] if result.returncode else []


def gate(found: dict, forbidden: list[str]) -> list[str]:
    # Reuse the unchanged general Mini checks, dropping only its Python AST results.
    adapted = {**found, "patch.py": found["patch.mjs"]}
    problems = [
        p.replace("patch.py", "patch.mjs")
        for p in mini_gate(adapted, forbidden)
        if not p.startswith("gate contract:")
    ]
    if found["proposal.json"].get("target_module") not in SLOTS:
        problems.append("gate manifest: expected one of the four Qwen slots")
    return problems + [f"gate contract: {p}" for p in static_gate(found["patch.mjs"])]
