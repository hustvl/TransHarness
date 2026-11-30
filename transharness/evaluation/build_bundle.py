"""Assemble an ordered policy collection from materialized pair candidates.

Patch code is never imported on the host; it is loaded through the static gate in the task container.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CODE = ("transharness/__init__.py", "transharness/runtime/__init__.py", "transharness/runtime/api.py",
        "transharness/runtime/adapter.py", "transharness/runtime/check.py", "transharness/runtime/trajectory.py")
SLOTS = ("agent_loop", "observation", "tools", "context_mgmt", "completion")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="run directory with <pair>/final/")
    parser.add_argument("--pairs", required=True, help="comma-separated pairs; order is the action order")
    parser.add_argument("--name", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    experiment = source / "manifest.json"
    harness = json.loads(experiment.read_text()).get("harness", "mini-swe") if experiment.exists() else "mini-swe"
    if harness not in {"mini-swe", "terminus-2", "zcode"}:
        parser.error(f"Unsupported source harness: {harness}")
    if output.exists():
        parser.error(f"Output already exists: {output}")
    pairs = args.pairs.split(",")
    if len(set(pairs)) != len(pairs):
        parser.error("Duplicate pair")
    slots = {slot: [] for slot in SLOTS}
    plugin_sha256, sources, names = {}, {}, set()
    staged = []
    for pair in pairs:
        final = source / pair / "final"
        summary = json.loads((source / pair / "summary.json").read_text())
        metadata = json.loads((final / "bundle.json").read_text())
        if not summary.get("materialized"):
            parser.error(f"{pair} was not materialized")
        (slot, [relative]), = ((s, f) for s, f in metadata["slots"].items() if f)
        patch = final / relative
        if digest(patch) != metadata["plugin_sha256"][relative]:
            parser.error(f"{pair} patch differs from its bundle manifest")
        if metadata["name"] in names:
            parser.error(f"Duplicate plugin name {metadata['name']}")
        names.add(metadata["name"])
        target = f"plugins/{pair}.py"
        slots[slot].append(target)
        plugin_sha256[target] = metadata["plugin_sha256"][relative]
        sources[target] = {"pair": pair, "name": metadata["name"], "slot": slot,
                           "review_outcome": summary.get("review_outcome"),
                           "source": patch.relative_to(source).as_posix()}
        staged.append((patch, target))
    output.mkdir(parents=True)
    for patch, target in staged:
        (output / target).parent.mkdir(exist_ok=True)
        shutil.copyfile(patch, output / target)
    code = {}
    if harness == "mini-swe":
        for relative in CODE:
            (output / "code" / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, output / "code" / relative)
            code[relative] = digest(output / "code" / relative)
        shutil.copyfile(HERE / "mini_bundle.py", output / "code/mini_bundle.py")
        code["mini_bundle.py"] = digest(output / "code/mini_bundle.py")
    manifest = {"name": args.name, "parent": "H0", "harness": harness, "slots": slots, "plugin_sha256": plugin_sha256,
                "sources": sources, "code_sha256": code, "policy_order": [target for _, target in staged],
                "policies": [{"name": row["name"], "slot": row["slot"], "path": target}
                             for target, row in sources.items()]}
    (output / "bundle.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({slot: files for slot, files in slots.items() if files}, indent=2))


if __name__ == "__main__":
    main()
