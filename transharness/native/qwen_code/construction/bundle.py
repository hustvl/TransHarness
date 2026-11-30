"""Ordered assembly and isolated validation; no host candidate imports."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from .common import (
    HARNESS,
    PACKAGE,
    SLOTS,
    DEFAULT_IMAGE,
    sha,
    write_json,
    verify_frozen,
    docker,
    mount,
)
from transharness.native.qwen_code.runtime.runtime import DEFAULT_ROOT

RUNTIME_FILES = (
    "api.mjs",
    "host.mjs",
    "gate.mjs",
    "events.mjs",
    "identity.mjs",
    "hook.mjs",
    "replay.mjs",
)


def validate(bundle):
    manifest = json.loads((bundle / "bundle.json").read_text())
    for relative, digest in manifest["files_sha256"].items():
        path = (bundle / relative).resolve()
        if (
            not path.is_relative_to(bundle.resolve())
            or (bundle / relative).is_symlink()
            or sha(path) != digest
        ):
            raise ValueError(f"bundle integrity mismatch: {relative}")
    for plugin in manifest["plugins"]:
        if (
            plugin["path"] not in manifest["files_sha256"]
            or plugin["slot"] not in SLOTS
        ):
            raise ValueError("plugin outside hashed bundle contract")
    if len({p["name"] for p in manifest["plugins"]}) != len(manifest["plugins"]):
        raise ValueError("duplicate plugin name")
    return manifest


def assemble(entries, output, name, *, sources, selection=None, runtime=DEFAULT_ROOT):
    if output.exists():
        raise FileExistsError(output)
    if not re.fullmatch("[a-z0-9][a-z0-9-]{0,62}", name):
        raise ValueError("invalid bundle name")
    if not entries:
        raise ValueError("empty bundle")
    if len({e["name"] for e in entries}) != len(entries):
        raise ValueError("duplicate plugin name")
    output.mkdir(parents=True)
    (output / "plugins").mkdir()
    (output / "code").mkdir()
    plugins = []
    slots = {s: [] for s in SLOTS}
    for i, entry in enumerate(entries):
        target = output / "plugins" / f"{i:04}-{entry['name']}.mjs"
        shutil.copyfile(entry["source"], target)
        plugin = {k: entry[k] for k in ("name", "slot", "intervention")}
        plugin["path"] = str(target.relative_to(output))
        plugins.append(plugin)
        slots[plugin["slot"]].append(plugin["path"])
    write_runtime(output, runtime)
    if selection:
        shutil.copyfile(selection / "selection.json", output / "selection.json")
        shutil.copyfile(selection / "manifest.json", output / "selection-manifest.json")
    manifest = {
        "name": name,
        "harness": "qwen-code",
        "parent": "H0",
        "plugins": plugins,
        "slots": slots,
        "sources": sources,
        "selection": str(selection) if selection else None,
        "runtime_manifest_sha256": sha(runtime / "manifest.json"),
        "files_sha256": {
            str(p.relative_to(output)): sha(p)
            for p in sorted(output.rglob("*"))
            if p.is_file()
        },
    }
    write_json(output / "bundle.json", manifest)
    return manifest


def write_runtime(output, runtime):
    for name_ in RUNTIME_FILES:
        shutil.copyfile(HARNESS / name_, output / "code" / name_)
    parser = output / "code/vendor/acorn.mjs"
    parser.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(runtime / "acorn/package/dist/acorn.mjs", parser)
    shutil.copyfile(
        runtime / "acorn/package/LICENSE", output / "code/vendor/acorn.LICENSE"
    )
    write_json(
        output / "code/parser-integrity.json",
        {
            "sha256": sha(parser),
            "runtime_manifest_sha256": sha(runtime / "manifest.json"),
        },
    )


def rebuild(bundle, output, *, runtime=DEFAULT_ROOT):
    """Refresh runtime in a new bundle, preserving plugin entries and provenance."""
    validate(bundle)
    shutil.copytree(bundle, output)
    return refresh_runtime(output, runtime=runtime)


def refresh_runtime(output, *, runtime=DEFAULT_ROOT):
    """Refresh verified runtime code in place; preserve plugin bytes and entries."""
    manifest = validate(output)
    write_runtime(output, runtime)
    manifest["runtime_manifest_sha256"] = sha(runtime / "manifest.json")
    manifest["files_sha256"] = {
        str(p.relative_to(output)): sha(p)
        for p in sorted(output.rglob("*"))
        if p.is_file() and p != output / "bundle.json"
    }
    write_json(output / "bundle.json", manifest)
    validate(output)
    return manifest


def build(source, pairs, output, name, selection_root=None):
    proposal = verify_frozen(source)
    entries = []
    sources = []
    if len(set(pairs)) != len(pairs):
        raise ValueError("duplicate pair")
    if selection_root:
        selected = json.loads((selection_root / "selection.json").read_text())
        if selected["source"] != str(source.resolve()) or pairs != selected["selected"]:
            raise ValueError("bundle must use all selected pairs in source order")
    for pair in pairs:
        summary = json.loads((source / pair / "summary.json").read_text())
        if not summary.get("materialized"):
            raise ValueError(f"no materialized patch: {pair}")
        final = source / pair / "final"
        manifest = json.loads((final / "bundle.json").read_text())
        if len(manifest["plugins"]) != 1:
            raise ValueError("evolution candidate must have one plugin")
        p = manifest["plugins"][0]
        path = final / p["path"]
        if sha(path) != manifest["plugin_sha256"][p["path"]]:
            raise ValueError("candidate hash changed")
        if selection_root and sha(path) != sha(
            selection_root / pair / "candidate/patch.mjs"
        ):
            raise ValueError("candidate differs from reviewed selection input")
        entries.append({**p, "source": path})
        sources.append(
            {"source": str(source.resolve()), "pair": pair, "sha256": sha(path)}
        )
    return assemble(entries, output, name, sources=sources, selection=selection_root, runtime=Path(proposal["runtime"]))


def combined(bundle, source, output, *, live_validator):
    if output.exists():
        raise FileExistsError(output)
    output.mkdir(parents=True)
    validate(bundle)
    proposal = verify_frozen(source)
    paths = sorted((source / "corpus").glob("*/trajectory.json"))
    if len(paths) != proposal["replay"]["unique_trajectories"]:
        raise ValueError("expected the complete frozen replay set")
    paths = ["/corpus/" + p.parent.name + "/trajectory.json" for p in paths]
    arguments = [
        "run",
        "-i",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        "128",
        "--memory",
        "2g",
        "--cpus",
        "2",
        "--tmpfs",
        "/tmp:rw,size=32m",
        *mount(source / "code", "/opt/code"),
        *mount(source / "corpus", "/corpus"),
        *mount(bundle, "/bundle"),
        *mount(Path(proposal["runtime"]), "/opt/qwen"),
        "-e",
        "QWENCODE_RUNTIME=/opt/qwen",
        proposal["image"],
        "/opt/qwen/bin/node",
        "--max-old-space-size=1024",
        "/opt/code/transharness/native/qwen_code/construction/replay_set.mjs",
    ]
    result = docker(
        arguments,
        input=json.dumps({"paths": paths, "manifest": "/bundle/bundle.json"}),
        capture_output=True,
        text=True,
        timeout=1800,
    )
    if result.returncode:
        raise RuntimeError(result.stderr)
    replays = json.loads(result.stdout)
    violations = [
        {"path": p, "error": r["error"]} for p, r in replays.items() if "error" in r
    ]
    write_json(output / "archive-replay.json", replays)
    live = live_validator(bundle, output / "live")
    result = {
        "bundle_sha256": sha(bundle / "bundle.json"),
        "historical_replays": len(replays),
        "violations": violations,
        "live": live,
        "runner_errors": live.get("runner_errors", []),
        "passed": not violations
        and live.get("passed") is True
        and not live.get("runner_errors"),
        "claim": (
            "contract, replay safety and offline integration only; no "
            "effectiveness/reward evidence"
        ),
    }
    write_json(output / "combined-validation.json", result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--pairs", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--selection", type=Path)
    a = p.parse_args()
    print(
        json.dumps(
            build(
                a.source.resolve(),
                a.pairs.split(","),
                a.output.resolve(),
                a.name,
                a.selection.resolve() if a.selection else None,
            ),
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
