"""Evolve a harness from scored source trajectories."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from transharness.evaluation.entry import RUNNERS
from transharness.runtime.support import DEFAULT_IMAGE
from transharness.trajectories.profile import profile


def _module(module, *args):
    subprocess.run([sys.executable, "-m", module, *map(str, args)], check=True)


def run_shared(args):
    from transharness.evolution import pairing

    if not args.baseline_settings:
        raise ValueError("--baseline-settings is required for the shared construction backend")
    archive = args.archive.resolve(strict=True)
    root = args.output.resolve()
    if root.exists():
        raise FileExistsError(root)
    archive_harnesses = set()
    for line in (archive / "index.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("overlay_role", "canonical") != "canonical" or row.get("exception"):
            continue
        path = (archive / row.get("path", row["trial"] + "/agent/trajectory.json")).resolve(strict=True)
        if not path.is_relative_to(archive):
            raise ValueError("Source record path escapes the archive")
        archive_harnesses.add(profile(path.parent))
    if archive_harnesses != {args.harness}:
        raise ValueError(f"Expected {args.harness} source records, found {sorted(archive_harnesses)}")
    prepared = root / "pairs"
    plan = pairing.prepare(archive, prepared, args.baseline_settings)
    pairs = args.pair or plan["first_pair_per_task"]
    known = {json.loads(row)["pair_id"] for row in (prepared / "pairs.jsonl").read_text().splitlines()}
    if not pairs or len(pairs) != len(set(pairs)) or not set(pairs) <= known:
        raise ValueError("Choose distinct pair IDs from a task with both a successful and an unsuccessful run")
    construction, selection, bundle = root / "construction", root / "selection", root / "bundle"
    model_config = args.model_config
    if args.model:
        baseline = json.loads(args.baseline_settings.read_text())
        model = json.loads(model_config.read_text()) if model_config else baseline["model_config"]
        model["model_name"] = args.model
        model_config = root / "model-config.json"
        model_config.write_text(json.dumps(model, indent=2) + "\n")
    session_options = ("--root", construction, "--image", args.image, "--credentials", args.credentials.resolve())
    model_options = ("--model-config", model_config.resolve()) if model_config else ()
    _module("transharness.evolution.session", *session_options, "--archive", archive, "--selection", prepared,
            "--key-env", args.key_env, *model_options, "--prepare", *pairs)
    if not args.run:
        return {"prepared": len(pairs), "model_calls": 0, "construction": str(construction)}
    _module("transharness.evolution.session", *session_options, "--batch", args.concurrency)
    options = ("--root", selection, "--image", args.image, "--credentials", args.credentials.resolve())
    _module("transharness.evolution.selection", *options, "--source", construction, "--prepare")
    _module("transharness.evolution.selection", *options, "--batch", args.concurrency)
    selected = json.loads((selection / "selection.json").read_text())["selected"]
    if selected:
        _module("transharness.evolution.selection", *options, "--bundle", bundle, "--bundle-name", args.name)
    return {"pairs": len(pairs), "selected": selected, "bundle": str(bundle) if selected else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", required=True, choices=RUNNERS)
    parser.add_argument("--archive", required=True, type=Path, help="Scored source archive from collect")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--config", type=Path, help="Native evolution backend settings")
    parser.add_argument("--baseline-settings", type=Path, help="Shared construction agent settings")
    parser.add_argument("--model-config", type=Path, help="Replacement shared construction model settings")
    parser.add_argument("--model", help="Override the configured construction model")
    parser.add_argument("--pair", action="append", help="Select a prepared pair, repeat to choose multiple")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    parser.add_argument("--key-env", default="DEEPSEEK_API_KEY")
    parser.add_argument("--credentials", type=Path, default=Path(".env"))
    parser.add_argument("--name", default="transharness")
    parser.add_argument("--run", action="store_true", help="Execute construction and independent selection")
    args = parser.parse_args()
    try:
        if args.concurrency < 1:
            raise ValueError("concurrency must be positive")
        if args.harness == "deepseek-harness":
            from transharness.native.deepseek.evolve import evolve
        elif args.harness == "zcode":
            from transharness.native.zcode.evolve import evolve
        elif args.harness == "qwen-code":
            from transharness.native.qwen_code.evolve import evolve
        else:
            evolve = run_shared
        print(json.dumps(evolve(args), ensure_ascii=False))
    except (OSError, ValueError, KeyError, ImportError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
