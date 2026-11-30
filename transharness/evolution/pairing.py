"""Prepare deterministic success/failure pairs from an indexed source archive."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import shutil

from transharness.runtime.support import sha, write_json
from transharness.trajectories.profile import copy_record, profile


def prepare(archive: Path, output: Path, baseline_settings: Path):
    archive = archive.resolve(strict=True)
    if output.exists():
        raise FileExistsError(output)
    rows = [json.loads(line) for line in (archive / "index.jsonl").read_text().splitlines() if line.strip()]
    groups = defaultdict(list)
    for row in rows:
        if row.get("overlay_role", "canonical") == "canonical" and not row.get("exception") and row["reward"] in (0, 1):
            groups[row["task"]].append(row)
    plans, pairs, hashes, chosen = [], [], {}, []
    harnesses = set()
    output.mkdir(parents=True)
    for i, (task, records) in enumerate(sorted(groups.items()), 1):
        wins = sorted((r for r in records if r["reward"] == 1), key=lambda r: r["trial"])
        losses = sorted((r for r in records if r["reward"] == 0), key=lambda r: r["trial"])
        if not wins or not losses:
            continue
        source = {"source_id": f"source-{i:04}", "task": task, "wins": [], "losses": []}
        for group, records in (("wins", wins), ("losses", losses)):
            for row in records:
                original = archive / row.get("path", row["trial"] + "/agent/trajectory.json")
                destination = output / "records" / row["trial"]
                original = original.resolve(strict=True)
                if not original.is_relative_to(archive) or not destination.resolve().is_relative_to(output.resolve()):
                    raise ValueError("source record path escapes its root")
                harnesses.add(profile(original.parent))
                for target in copy_record(original, destination, name=row["trial"] + ".trajectory.json"):
                    hashes[target.relative_to(output).as_posix()] = sha(target)
                source[group].append({"trajectory": str((destination / (row["trial"] + ".trajectory.json")).relative_to(output))})
        first = True
        for win in source["wins"]:
            for loss in source["losses"]:
                pair_id = f"pair-{len(pairs)+1:04}"
                pairs.append({"pair_id": pair_id, "task": task, "winner": win["trajectory"], "loser": loss["trajectory"]})
                if first:
                    chosen.append(pair_id)
                    first = False
        plans.append(source)
    (output / "pairs.jsonl").write_text("".join(json.dumps(p)+"\n" for p in pairs))
    write_json(output / "evolution-sources.json", plans)
    write_json(output / "chosen-pairs.json", chosen)
    if len(harnesses) > 1:
        raise ValueError("A construction batch must use a single source harness")
    write_json(output / "input-sha256.json", hashes)
    shutil.copyfile(baseline_settings, output / "baseline-settings.json")
    return {"mixed_tasks": len(plans), "all_pairs": len(pairs), "first_pair_per_task": chosen}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline-settings", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.archive, args.output, args.baseline_settings), indent=2))


if __name__ == "__main__":
    main()
