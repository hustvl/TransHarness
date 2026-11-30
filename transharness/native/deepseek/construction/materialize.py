"""Create an immutable candidate source tree; never patch the pinned checkout."""
from __future__ import annotations
import hashlib
import shutil
from pathlib import Path
from typing import Any
from transharness.native.deepseek.construction.support import dump_json
from transharness.native.deepseek.construction.bundle import ModuleBundle, ModuleLibrary

ACTIVATION_WRAPPER = Path(__file__).with_name("activation_wrapper.ts")


def sha256_tree(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file() and p.name != "bundle.json"):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def activation_module(*, slot: str, variant: str) -> str:
    """The fixed measurement layer that loads one variant as `./transharness-policy-<variant>.ts`."""
    return ACTIVATION_WRAPPER.read_text(encoding="utf-8").replace("__SLOT__", slot).replace("__VARIANT__", variant)


def materialize(*, dest: Path, bundle: ModuleBundle, library: ModuleLibrary,
                dsh_source_fingerprint: str, candidate_manifest: dict[str, Any] | None = None,
                members: dict[str, Any] | None = None) -> dict[str, Any]:
    """Materialise every variant of the bundle, each with its measurement layer, into a fresh,
    content-addressed tree.  `members` records per-variant metadata (e.g. the declared intervention)."""
    if dest.exists():
        raise FileExistsError(f"immutable materialization already exists: {dest}")
    dest.mkdir(parents=True)
    rows = ["- insert:"]
    for variant in library.resolve(bundle):
        out = dest / "modules" / variant.slot / f"{variant.name}.ts"
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(variant.source, out)
        wrapper = dest / "runtime" / f"transharness-module-{variant.name}.ts"
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        wrapper.write_text(activation_module(slot=variant.slot, variant=variant.name), encoding="utf-8")
        rows.extend([f"    - id: transharness-module-{variant.name}", f"      name: './transharness-module-{variant.name}.ts'"])
    if bundle.variants():
        (dest / "runtime.patch.yml").write_text("\n".join(rows) + "\n", encoding="utf-8")
    provenance = {"bundle": bundle.to_dict(), "dsh_source_fingerprint": dsh_source_fingerprint,
                  "modules": library.provenance(bundle)}
    if candidate_manifest is not None:
        provenance["candidate_id"] = candidate_manifest.get("candidate_id")
    if members is not None:
        provenance["members"] = members
    provenance["materialized_sha256"] = sha256_tree(dest)
    dump_json(dest / "bundle.json", provenance)
    return provenance


def runtime_overlay(*, materialization: Path,
                    bundle: ModuleBundle) -> tuple[list[tuple[str, Path, Path]], Path] | None:
    """Return each variant's (name, candidate, measurement layer) and the Cordis overlay.

    H0 loads no variant and has no overlay, preserving byte-for-byte baseline
    configuration.  A promoted child loads every parent variant plus its one
    added variant, so the active harness is cumulative rather than an implicit
    H0.  The overlay loads `transharness-module-<variant>.ts`, which loads the
    candidate uploaded next to it as `transharness-policy-<variant>.ts`.
    """
    if not bundle.variants():
        return None
    sources: list[tuple[str, Path, Path]] = []
    for slot in bundle.modules:
        for name in bundle.modules[slot]:
            source = materialization / "modules" / slot / f"{name}.ts"
            wrapper = materialization / "runtime" / f"transharness-module-{name}.ts"
            for path in (source, wrapper):
                if not path.is_file(): raise FileNotFoundError(path)
            sources.append((name, source, wrapper))
    overlay = materialization / "runtime.patch.yml"
    if not overlay.is_file():
        raise ValueError("materialization lacks immutable runtime overlay")
    return sources, overlay
