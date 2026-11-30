"""Compose already-checked variants into one bundle that loads them all.

Each member was gated, built, and replayed on its own when it was written.
Composition registers every member in one library, builds each again
through its measurement layer, replays all of them chained together, in
bundle order, over the archived trajectories so that each stays safe inside
the full chain, and materializes the bundle.  The members' declared
interventions are recorded in `bundle.json` (`members`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from transharness.native.deepseek.construction.history import labels_from_archive, predicate_case
from transharness.native.deepseek.construction.materialize import materialize
from transharness.native.deepseek.construction.offline import build_candidate, dsh_source_fingerprint
from transharness.native.deepseek.construction.patch_replay import compile_for_replay, judge_bundle
from transharness.native.deepseek.construction.bundle import MODULE_SLOTS, ModuleBundle, ModuleLibrary
from transharness.native.deepseek.construction.support import dump_json
from transharness.native.deepseek.construction.support import forbidden_from_lock


def compose(*, dest: Path, bundle_id: str, members: list[dict[str, Any]], archive: Path,
            lock: dict[str, Any]) -> dict[str, Any]:
    """`members`: [{source, slot, variant, intervention}] in load order.  Writes `dest/source` when safe."""
    if dest.exists():
        raise FileExistsError(f"composition already exists: {dest}")
    library = ModuleLibrary(dest / "library")
    modules: dict[str, tuple[str, ...]] = {slot: () for slot in MODULE_SLOTS}
    for member in members:
        library.register(member["slot"], member["variant"], Path(member["source"]).read_text(encoding="utf-8"))
        modules[member["slot"]] += (member["variant"],)
    bundle = ModuleBundle(bundle_id, modules, "h0")
    order = [next(m for m in members if m["variant"] == name) for name in bundle.variants()]

    report: dict[str, Any] = {"bundle": bundle.to_dict(), "builds": {}}
    for member in order:
        source = library.source_path(member["slot"], member["variant"])
        built = build_candidate(source=source, out=dest / "check" / member["variant"],
                                slot=member["slot"], variant=member["variant"])
        report["builds"][member["variant"]] = {k: built.get(k) for k in ("keep", "reason", "output")}
    if not all(b["keep"] for b in report["builds"].values()):
        report["stage"] = "build_reject"
        dump_json(dest / "compose.json", report)
        return report

    forbidden = forbidden_from_lock(lock)
    attempts, labels = labels_from_archive(archive)
    cases = [Path(p[side]) for p in labels["pairs"] for side in ("winner", "loser")]
    cases += [Path(r["case"]) for t in labels["B_inner"] for r in attempts.get(t) or []]
    h0 = ModuleBundle.h0().to_dict()["modules"]
    trajectories = [v for v in (predicate_case(c, bundle=h0, forbidden=forbidden, bounded=False) for c in cases)
                    if v is not None]
    plugins = [{**m, "js": compile_for_replay(source=library.source_path(m["slot"], m["variant"]),
                                              out=dest / "check" / m["variant"] / "replay",
                                              slot=m["slot"], variant=m["variant"])} for m in order]
    judged = judge_bundle(members=plugins, trajectories=trajectories)
    report["replay"] = judged
    if not judged["safe"]:
        report["stage"] = "replay_reject"
        dump_json(dest / "compose.json", report)
        return report
    record = materialize(dest=dest / "source", bundle=bundle, library=library,
                         dsh_source_fingerprint=dsh_source_fingerprint(),
                         members={m["variant"]: {"slot": m["slot"], "intervention": m["intervention"],
                                                 "origin": m.get("origin")} for m in order})
    report.update(stage="materialized", materialized_sha256=record["materialized_sha256"])
    dump_json(dest / "compose.json", report)
    return report
