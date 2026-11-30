"""Connect scored source archives to native policy construction and semantic selection."""
from collections import defaultdict
from itertools import product
import json
from pathlib import Path
import shutil

from transharness.native.deepseek.construction.bundle import ModuleBundle
from transharness.runtime.support import sha, write_json
from transharness.trajectories.profile import profile
from .construction import backend, selection, session


def prepare(archive: Path, output: Path) -> dict:
    """Convert scored source runs into the native input format."""
    archive = archive.resolve(strict=True)
    groups = defaultdict(lambda: [[], []])
    forbidden = set()
    for line in (archive / "index.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("overlay_role", "canonical") != "canonical":
            continue
        for key in ("task", "org", "repo"):
            if isinstance(row.get(key), str) and row[key]:
                forbidden.add(row[key])
        if row.get("exception") or row["reward"] not in (0, 1):
            continue
        path = (archive / row["path"]).resolve(strict=True)
        if not path.is_relative_to(archive) or profile(path.parent) != "zcode":
            raise ValueError("Expected a ZCode source record inside the archive")
        # Collected native runs retain the original messages and explicit tool facts.
        native = path.with_name("native-run.json")
        source = native if native.is_file() else path
        if not source.resolve().is_relative_to(archive):
            raise ValueError("Source record path escapes the archive")
        trace = session.read_trace(source)
        if trace.get("observationContract") != "atif-observable-v1":
            raise ValueError("Expected the pinned ZCode observation contract")
        groups[row["task"]][row["reward"]].append(source)
    pairs, unsolved = [], []
    for task, (losses, wins) in sorted(groups.items()):
        for win, lose in product(sorted(wins), sorted(losses)):
            pairs.append({"pair_id": f"p{len(pairs)+1:04d}", "task": task,
                          "winner": str(win), "loser": str(lose)})
        if not wins and len(losses) == 3:
            unsolved.extend({"task": task, "run": str(path)} for path in sorted(losses))
    spec = {"pairs": pairs, "unsolved": unsolved, "forbidden": sorted(forbidden)}
    write_json(output, spec)
    return spec


def validate_runtime(checkout: Path) -> None:
    """Construction requires the pinned checkout before the evaluation streaming patch."""
    source = json.loads((backend.HERE / "source.json").read_text())
    for relative, expected in source["runtime_sha256"].items():
        if sha(checkout / relative) != expected:
            raise ValueError(f"ZCode construction source differs from the pinned revision: {relative}. "
                             "Use the construction checkout without the evaluation streaming patch.")
    if not (checkout / "node_modules/typescript/lib/tsc.js").is_file():
        raise ValueError("Install and build the pinned ZCode checkout first")


def export_bundle(composition: Path, output: Path) -> None:
    """Export the selected native policies in the evaluation bundle format."""
    manifest = json.loads((composition / "bundle/manifest.json").read_text())
    output.mkdir()
    files = {}
    for row in manifest["sources"]:
        relative = f"library/{row['slot']}/{row['name']}.ts"
        source = composition / "bundle" / row["source"]
        if sha(source) != row["sourceSha256"]:
            raise ValueError("Combined source differs from the frozen native build")
        destination = output / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        files[relative] = sha(destination)
    write_json(output / "bundle.json", {**manifest["bundle"], "harness": "zcode", "files": files,
                                       "construction_digest": manifest["digest"]})
    shutil.copyfile(composition / "combined-validation.json", output / "combined-validation.json")


def evolve(args):
    if not args.config:
        raise ValueError("--config is required for native ZCode evolution")
    if args.concurrency < 1:
        raise ValueError("concurrency must be positive")
    config = json.loads(args.config.read_text(encoding="utf-8"))
    model = dict(config["model_selection"])
    if args.model:
        model["modelId"] = args.model
    checkout = Path(config["checkout"]).resolve(strict=True)
    validate_runtime(checkout)
    root = args.output.resolve()
    if root.exists():
        raise FileExistsError(root)
    root.mkdir(parents=True)
    if config.get("source_spec"):
        spec_path = Path(config["source_spec"]).resolve(strict=True)
        spec = json.loads(spec_path.read_text())
    else:
        spec_path = root / "source-spec.json"
        spec = prepare(args.archive, spec_path)
    if len({pair["task"] for pair in spec["pairs"]}) < 2:
        raise ValueError("Cross-task replay requires at least two mixed-outcome source tasks")
    # Preserve explicit source ordering; all other-task pairs remain available to replay.
    if args.pair:
        by_id = {pair["pair_id"]: pair for pair in spec["pairs"]}
        if (len(set(args.pair)) != len(args.pair) or not set(args.pair) <= by_id.keys()
                or len({by_id[p]["task"] for p in args.pair}) != len(args.pair)):
            raise ValueError("Choose distinct pairs from distinct mixed-outcome source tasks")
        chosen = [by_id[p] for p in args.pair]
        ordered = {**spec, "pairs": chosen + [p for p in spec["pairs"] if p["pair_id"] not in args.pair]}
        # Resolve relative inputs before relocating an explicitly supplied spec.
        for pair in ordered["pairs"]:
            for side in ("winner", "loser"):
                path = Path(pair[side])
                pair[side] = str(path if path.is_absolute() else (spec_path.parent / path).resolve(strict=True))
        for record in ordered.get("unsolved", []):
            path = Path(record["run"])
            record["run"] = str(path if path.is_absolute() else (spec_path.parent / path).resolve(strict=True))
        spec_path = root / "selected-source-spec.json"
        write_json(spec_path, ordered)
    node = config.get("node", "node")
    if config.get("h0"):
        h0 = Path(config["h0"]).resolve(strict=True)
    else:
        h0 = root / "baseline"
        backend.build(ModuleBundle.h0(), root / "empty-library", h0, checkout, node)
    construction = root / "construction"
    manifest = session.prepare(construction, spec_path, checkout, model, h0, node)
    if args.pair:
        manifest["pairs"] = args.pair
        backend.write_json(construction / "manifest.json", manifest)
    write_json(root / "run-plan.json", {"harness": "zcode", "flow": manifest["flow"],
               "variant": manifest["variant"], "pairs": manifest["pairs"],
               "model": model, "h0_digest": manifest["h0Digest"]})
    if not args.run:
        return {"prepared": len(manifest["pairs"]), "model_calls": 0,
                "construction": str(construction), "plan": str(root / "run-plan.json")}
    provider_env = {"ZCODE_PERSONAL_PROVIDER_CONFIG_FILE": str(Path(config["provider_file"]).resolve(strict=True))}
    if config.get("builtin_provider_file"):
        provider_env["ZCODE_BUILTIN_PROVIDER_CONFIG_FILE"] = str(Path(config["builtin_provider_file"]).resolve(strict=True))
    outcomes = session.run_batch(construction, manifest["pairs"],
        lambda pair: session.run_pair(construction, pair, provider_env), args.concurrency)
    if any(row.get("stage") == "exception" for row in outcomes):
        raise RuntimeError(f"Some construction sessions failed; see {construction / 'batch-status.json'}")
    reviews = root / "selection"
    review_manifest = selection.prepare(reviews, construction)
    outcomes = selection.run_batch(reviews, review_manifest["review"],
        lambda pair: selection.review_pair(reviews, pair, provider_env), args.concurrency)
    result = selection.finish(reviews)
    if any(row.get("stage") == "exception" or row.get("protocol_error") for row in outcomes):
        raise RuntimeError(f"Some selection sessions failed; see {reviews / 'selection.json'}")
    if not result["selected"]:
        return {"selected": [], "bundle": None}
    composition = root / "composition"
    selection.build_bundle(reviews, composition, args.name)
    bundle = root / "bundle"
    export_bundle(composition, bundle)
    return {"selected": result["selected"], "bundle": str(bundle)}
