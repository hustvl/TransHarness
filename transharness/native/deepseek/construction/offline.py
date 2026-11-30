"""Native strict compilation and replay for a proposed policy."""
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Any

from .bundle import ModuleBundle, ModuleLibrary
from .gates import gate_candidate
from .patch_replay import compile_for_replay, dsh_compiler_paths, dsh_root, judge_patch, stage_plugin
from .support import dump_json

def dsh_source_fingerprint() -> str:
    """Pinned DSH checkout state: HEAD, uncommitted diff, and dependency lock."""
    source = dsh_root()
    return hashlib.sha256(
        subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"])
        + subprocess.check_output(["git", "-C", str(source), "diff", "HEAD"])
        + (source / "pnpm-lock.yaml").read_bytes()
    ).hexdigest()


def build_candidate(*, source: Path, out: Path, slot: str, variant: str) -> dict[str, Any]:
    """Strictly typecheck one generated plugin, loaded by its measurement layer, against pinned DSH declarations."""
    dsh = dsh_root()
    compiler = dsh / "node_modules" / ".bin" / "tsc"
    build = out.resolve() / "build"
    wrapper = stage_plugin(source=source.resolve(), directory=build, slot=slot, variant=variant)
    config = build / "tsconfig.json"
    dump_json(config, {
        "compilerOptions": {
            "target": "es2024",
            "module": "esnext",
            "moduleResolution": "bundler",
            "strict": True,
            "exactOptionalPropertyTypes": True,
            "noUncheckedIndexedAccess": True,
            "noUnusedLocals": True,
            "noUnusedParameters": True,
            "skipLibCheck": True,
            "types": ["node"],
            "noEmit": True,
            "allowImportingTsExtensions": True,
            **dsh_compiler_paths(),
        },
        "include": [str(wrapper)],
    })
    if not compiler.is_file():
        return {"keep": False, "reason": f"fixed DSH compiler missing: {compiler}"}
    try:
        proc = subprocess.run(
            [str(compiler), "-p", str(config), "--pretty", "false"],
            cwd=dsh, capture_output=True, text=True, timeout=120, check=False,
        )
    except subprocess.TimeoutExpired:
        return {"keep": False, "reason": "fixed DSH TypeScript build timed out"}
    output = (proc.stdout + proc.stderr).strip()
    return {"keep": proc.returncode == 0,
            "reason": "fixed DSH TypeScript build passed" if proc.returncode == 0 else "fixed DSH TypeScript build failed",
            "returncode": proc.returncode, "output": output[-12000:]}


def _register_and_gate(*, out: Path, proposal: dict[str, Any], manifest: dict[str, Any], parent: ModuleBundle,
                       forbidden: list[str]) -> dict[str, Any]:
    """Register the proposed variant in a fresh library under `out` and gate it."""
    dump_json(out / "proposal.json", proposal)
    target = str(proposal.get("target_module") or "")
    variant = str(proposal.get("candidate_variant") or "")
    library = ModuleLibrary(out / "library")
    checked: dict[str, Any] = {"target": target, "variant": variant, "library": library}
    source = proposal.get("source")
    try:
        if isinstance(source, str):
            library.register(target, variant, source)
    except ValueError as exc:
        # Unknown slot / invalid name: nothing is registered and the
        # manifest/variant_name/source gates record the rejection below.
        checked["register_error"] = str(exc)
    manifest = {**{k: manifest[k] for k in ("candidate_id", "generation", "parent_bundle")},
                "target_module": target, "candidate_variant": variant, "hypothesis": proposal.get("hypothesis"),
                "allowed_paths": proposal.get("allowed_paths"),
                **{k: v for k, v in manifest.items() if k not in ("candidate_id", "generation", "parent_bundle")}}
    gated = gate_candidate(manifest=manifest, parent=parent, library=library, forbidden_names=forbidden)
    dump_json(out / "gate-results.json", gated)
    dump_json(out / "manifest.json", manifest)
    return {**checked, "manifest": manifest, "gated": gated}


def _check_patch(*, out: Path, proposal: dict[str, Any], manifest: dict[str, Any], parent: ModuleBundle,
                 forbidden: list[str], pair: dict[str, Any], wrong_action: tuple[int, int],
                 other_pairs: list[dict[str, Any]], b_inner: list[dict[str, Any]]) -> dict[str, Any]:
    """Gate, build, and replay one defect patch.  `problems` are what its writer is told for a repair."""
    checked = _register_and_gate(out=out, proposal=dict(proposal), parent=parent, forbidden=forbidden,
                                 manifest={**manifest, "trigger": proposal.get("trigger"),
                                           "intervention": proposal.get("intervention")})
    failed = [k for k, v in checked["gated"]["checks"].items() if not v["ok"]]
    if failed:
        return {**checked, "stage": "gate_reject", "failed": failed,
                "problems": [f"gate {k}: {checked['gated']['checks'][k]['reason']}" for k in failed]}
    source = checked["library"].source_path(checked["target"], checked["variant"])
    built = build_candidate(source=source, out=out, slot=checked["target"], variant=checked["variant"])
    dump_json(out / "build-results.json", built)
    if not built["keep"]:
        return {**checked, "stage": "build_reject", "reason": built["reason"],
                "problems": [f"strict TypeScript build failed:\n{built.get('output', '')}"]}
    replayed = judge_patch(js=compile_for_replay(source=source, out=out / "replay", slot=checked["target"],
                                                 variant=checked["variant"]), slot=checked["target"],
                           variant=checked["variant"], intervention=str(proposal.get("intervention") or ""),
                           pair=pair, wrong_action=wrong_action,
                           other_pairs=other_pairs, b_inner=b_inner,
                           situation_from_tools=manifest["defect"].get("situation_from_tools") is not False)
    dump_json(out / "replay.json", replayed)
    stage = "replay_reject" if not replayed["safe"] else "replayed"
    return {**checked, "stage": stage, "replay": replayed,
            "problems": replayed["violations"] + replayed["findings"]}


def _success_steps(checked: dict[str, Any], other_pairs: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    """The first steps where a conditional patch acted on other tasks' successful runs, for the review."""
    if "replay" not in checked:
        return []
    shown = []
    for index, at in checked["replay"]["success_fires"][:limit]:
        steps = other_pairs[index]["winner"]["steps"]
        if isinstance(at, int) and 0 <= at < len(steps):
            step = steps[at]
            shown.append({"tool": step.get("tool"), "ok": step.get("ok"),
                          "args": json.dumps(step.get("args"), ensure_ascii=False)[:600],
                          "result": str(step.get("obs", ""))[:300]})
        else:
            shown.append({"at": at})
    return shown
