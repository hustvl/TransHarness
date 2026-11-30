"""Deterministic pre-evaluation gates for a single-slot DSH candidate."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from transharness.native.deepseek.construction.classify import validate_defect
from transharness.native.deepseek.construction.bundle import MODULE_SLOTS, ModuleBundle, ModuleLibrary

_BANNED = (r"task_complete", r"just submit", r"retry the last", r"repeat the previous command", r"whitelist")

# Evaluation artifacts the agent is instructed never to seek: expected-test
# inventories, gold/test patches, the benchmark itself, and the harness log
# mount where the session record (and any grading metadata) lives. A defect or
# variant referencing them optimizes for the grader, not a transferable skill.
_GRADING = (r"fail[\W_]*to[\W_]*pass", r"pass[\W_]*to[\W_]*pass", r"test[\W_]*patch",
            r"gold(?:en)?[\W_]*patch", r"swe[\W_]*bench", r"/logs/")

# The intervention is read by the solving agent at every activation. The
# writer is asked for one check in at most 60 words; beyond this bound the text
# is no longer one check and dilutes the stacked bundle's other messages.
INTERVENTION_MAX_WORDS = 90


# Direct file/process/environment access, dynamic loading, and the measurement log.
_ESCAPES = (r"""\b(?:from|import)\s*['"](?:node:)?(?:fs|fs/promises|child_process|worker_threads|module)['"]""",
            r"\bprocess\s*\.\s*env\b", r"\brequire\s*\(", r"\bimport\s*\(",
            r"transharness-module-activations", r"TRANSHARNESS_ACTIVATION_LOG")


def grading_reference(blob: str) -> str | None:
    """Return the first grading-artifact reference in blob, if any."""
    match = next((m for m in (re.search(p, blob, re.I) for p in _GRADING) if m), None)
    return match.group(0) if match else None

def _has_forbidden(blob: str, forbidden: list[str]) -> str | None:
    lower = blob.lower()
    for item in forbidden:
        if item and item.lower() in lower:
            return item
    return None

def gate_candidate(*, manifest: dict[str, Any], parent: ModuleBundle, library: ModuleLibrary,
                   forbidden_names: list[str]) -> dict[str, Any]:
    """Run scope/name/protocol/composition gates without executing a candidate."""
    checks: dict[str, dict[str, Any]] = {}
    def check(name: str, ok: bool, reason: str) -> None: checks[name] = {"ok": ok, "reason": reason}
    target = manifest.get("target_module")
    check("manifest", isinstance(target, str) and target in MODULE_SLOTS, "one known target_module required")
    candidate = str(manifest.get("candidate_variant") or "")
    check("variant_name", bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", candidate)), "variant name must be kebab-case")
    check("parent", manifest.get("parent_bundle") == parent.bundle_id, "candidate must name active parent bundle")
    child = None
    try:
        child = parent.add_one(bundle_id=f"{parent.bundle_id}-{manifest.get('candidate_id', 'candidate')}", slot=str(target), variant=candidate)
        check("single_slot", parent.added(child) == [(target, candidate)] and not parent.removed(child),
              "bundle must differ from parent by exactly the one added target variant")
    except (TypeError, ValueError) as exc:
        check("single_slot", False, str(exc))
    source = library.source_path(str(target), candidate) if target in MODULE_SLOTS and checks["variant_name"]["ok"] else None
    check("source", bool(source and source.is_file()), "candidate source must be registered before gating")
    blob = source.read_text(encoding="utf-8", errors="replace") if source and source.is_file() else ""
    hit = _has_forbidden(blob, forbidden_names)
    pattern = next((p for p in _BANNED if re.search(p, blob, re.I)), None)
    check("name_leak", not hit and not pattern, f"forbidden {'name '+hit if hit else 'pattern '+str(pattern) if pattern else ''}".strip())
    grading = grading_reference("\n".join([blob, str(manifest.get("hypothesis") or ""),
                                           json.dumps(manifest.get("defect") or {}),
                                           str(manifest.get("intervention") or "")]))
    check("grading_leak", grading is None,
          f"defect, hypothesis, and source must not reference evaluation artifacts ({grading})" if grading
          else "no evaluation-artifact reference")
    intervention = manifest.get("intervention")
    if isinstance(intervention, str):
        words = len(intervention.split())
        check("intervention_length", words <= INTERVENTION_MAX_WORDS,
              f"intervention has {words} words; state the one check in at most {INTERVENTION_MAX_WORDS}")
    # Candidate source is loaded directly by the immutable Cordis overlay. A
    # free-standing helper module is not an executable DSH variant.
    plugin_entry = bool(re.search(r"export\s+(?:async\s+)?function\s+apply\s*\(", blob))
    relative_import = bool(re.search(r"\bfrom\s*['\"]\.{1,2}/", blob))
    check("runtime_contract", plugin_entry and not relative_import,
          "variant must export Cordis apply() and cannot rely on unmaterialized relative imports")
    type_escape = bool(re.search(r"(?::|\bas)\s*any\b|<any>", blob))
    wrong_cordis = bool(re.search(r"\bfrom\s*['\"]cordis['\"]", blob))
    check("typed_contract", not type_escape and not wrong_cordis,
          "variant must use the fixed DSH typed API without any escapes or the upstream cordis package name")
    # Activation is counted by the fixed measurement layer that loads the
    # candidate (`activation_wrapper.ts`), under the
    # variant's name; replay checks that every message carries it.  The name
    # must therefore be the variant's alone.
    check("attribution", bool(candidate) and candidate not in parent.variants(),
          "variant name must be unique across the bundle")
    # The candidate reaches files, processes, and the environment only through
    # DSH's services, so it can neither forge the measurement layer's log nor
    # act outside the harness's own tool path.
    escape = next((m.group(0) for m in (re.search(p, blob) for p in _ESCAPES) if m), None)
    check("measurement", escape is None,
          f"variant must not use {escape}; files and commands go through DSH services" if escape
          else "no direct file, process, or environment access")
    allowed = {f"modules/{target}/{candidate}.ts", "manifest.json"}
    paths = set(manifest.get("allowed_paths") or [])
    check("scope", paths == allowed, "allowed_paths must contain only the target variant and manifest")
    defect = manifest.get("defect") or {}
    if defect:
        ok, reason = validate_defect(defect)
        check("protocol", ok and defect.get("target_module") == target,
              reason if not ok else "patch target_module must equal the defect's")
        answer_feature = bool(re.search(r"[A-Za-z0-9_-]+\.(?:ts|tsx|js|jsx|py|go|java|rb)\b",
                                        json.dumps(defect.get("defect"), ensure_ascii=False)))
        check("answer_feature", not answer_feature, "defect must not encode task-specific source filenames")
    else:
        check("protocol", False, "transferable defect diagnosis required")
    if source and source.is_file():
        manifest["source_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    ok = all(row["ok"] for row in checks.values())
    return {"keep": ok, "checks": checks, "bundle": child.to_dict() if child else None}
