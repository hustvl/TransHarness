"""Final selection for one DSH simple-review batch, with independent semantic review.

Preparation and finishing are offline. Only --round / --batch run new H0 DSH
sessions. Candidates and paired logs are read-only; selectors see no replay
statistics, have no patchcheck, and never revise or retry a candidate.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import traceback

from transharness.native.deepseek.construction import agent_session as sessions
from transharness.native.deepseek.construction.support import dump_json

PACKAGE = Path(__file__).parent
RULES = PACKAGE / "selection-rules.json"
PROMPT = sessions.FILES / "selector.md"
CANDIDATE_FILES = ("diagnosis.md", "defect.json", "proposal.json", "patch.ts", "intervention.txt",
                   "notes.md", "review.md", "review.json")
CHECKS = ("diagnosis", "carry_over", "instruction")


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def code_hashes() -> dict:
    files = [p for p in PACKAGE.rglob("*") if p.suffix in {".py", ".md", ".json", ".ts", ".mjs"}]
    return {p.relative_to(PACKAGE).as_posix(): sha(p) for p in sorted(files)}


def threshold(final: dict, rules: dict) -> dict:
    if final.get("stage") != rules["stage"]:
        return {"passed": False, "failed": [f"stage is {final.get('stage')!r}, not {rules['stage']!r}"]}
    other = final["other_tasks"]
    counts = [other[k] for k in ("lose_only", "win_only", "both", "neither")]
    if any(type(n) is not int or n < 0 for n in counts) or not sum(counts):
        raise ValueError("other-pair counts must be nonnegative integers with a positive total")
    n = sum(counts)
    failed = []
    limit = rules["other_pairs_both_fired_below_fraction"]
    if limit is not None and not other["both"] / n < limit:
        failed.append(f"acts on both runs of {other['both']}/{n} other pairs, not below {limit}")
    if rules["lose_only_at_least_win_only"] and other["lose_only"] < other["win_only"]:
        failed.append(f"acts on the losing run only in {other['lose_only']} other pairs, "
                      f"fewer than on the winning run only ({other['win_only']})")
    return {"passed": not failed, "failed": failed,
            "values": {**other, "n_other_pairs": n, "both_fraction": round(other["both"] / n, 4),
                       "b_inner": final["b_inner"]}}


def read_review(out: Path) -> dict:
    try:
        answer = read(out / "selection-review.json")
    except (OSError, ValueError) as exc:
        return {"protocol_error": f"selection-review.json unreadable: {exc}"}
    if not isinstance(answer, dict) or set(answer) != set(CHECKS):
        return {"protocol_error": f"selection-review.json must have exactly the keys {list(CHECKS)}"}
    for check in CHECKS:
        item = answer[check]
        if not isinstance(item, dict) or item.get("verdict") not in ("pass", "fail"):
            return {"protocol_error": f"{check}: verdict must be pass or fail"}
        evidence = item.get("evidence")
        if not isinstance(evidence, list) or not evidence or not all(isinstance(e, str) and e.strip() for e in evidence):
            return {"protocol_error": f"{check}: evidence must be a list of non-empty strings"}
    if not (out / "selection-review.md").is_file():
        return {"protocol_error": "selection-review.md is missing"}
    return {"verdicts": {c: answer[c]["verdict"] for c in CHECKS},
            "passed": all(answer[c]["verdict"] == "pass" for c in CHECKS)}


def verify(root: Path) -> dict:
    manifest = read(root / "manifest.json")
    if code_hashes() != manifest["code_sha256"]:
        raise ValueError("selection code differs from the frozen manifest")
    for relative, expected in manifest["input_sha256"].items():
        if sha(root / relative) != expected:
            raise ValueError(f"input differs from the frozen manifest: {relative}")
    return manifest


def prepare(root: Path, source: Path, runtime) -> dict:
    """Freeze one batch and prepare independent, read-only review workspaces."""
    if root.exists():
        raise FileExistsError(f"refuse overwriting selection: {root}")
    root, source = root.resolve(), source.resolve()
    proposal = read(source / "run.json")
    if proposal["mode"] != "simple-review":
        raise ValueError("selection requires one simple-review source batch")
    rounds = proposal["rounds"]
    if len(set(rounds)) != len(rounds) or any(type(r) is not int or r < 1 for r in rounds):
        raise ValueError("rounds must be unique positive integers")
    rules = read(RULES)
    if rules["semantic_checks"] != list(CHECKS):
        raise ValueError("semantic checks differ from the selector protocol")
    root.mkdir(parents=True)
    shutil.copyfile(RULES, root / "selection-rules.json")
    shutil.copyfile(source / "run.json", root / "proposal-run.json")
    (root / "selector.md").write_text(PROMPT.read_text())
    records, frozen = {}, [root / "selection-rules.json", root / "proposal-run.json", root / "selector.md"]
    models = {}
    for round_id in rounds:
        pair_id = f"r{round_id}"
        base = source / pair_id
        summary_path = base / "summary.json"
        if not summary_path.is_file():
            records[pair_id] = {"threshold": {"passed": False, "failed": ["proposal did not finish (no summary.json)"]}}
            continue
        summary = read(summary_path)
        record = records[pair_id] = {"threshold": threshold(summary.get("final", {}), rules),
                                    "review_outcome": summary.get("review_outcome")}
        # Mechanical replay/materialization is necessary, not an admission verdict.
        if summary.get("final", {}).get("materialized_sha256") is None:
            record["threshold"] = {"passed": False, "failed": ["no materialized patch"]}
        if not record["threshold"]["passed"]:
            continue
        directory = root / pair_id
        candidate = directory / "candidate"
        candidate.mkdir(parents=True)
        for name in CANDIDATE_FILES:
            shutil.copyfile(base / "final" / "out" / name, candidate / name)
        last = "rework" if "rework" in summary else "simple_reviewer"
        dump_json(candidate / "provenance.json", {"source": str(base), "last_session": last,
                                                  "proposal_review_outcome": summary.get("review_outcome")})
        shutil.copyfile(summary_path, directory / "proposal-summary.json")
        original = base / "simple"
        # Reuse the actual author's inputs rather than
        # reconstructing its pair from today's archive ordering.
        original_config = read(original / "config.json")
        models[pair_id] = original_config["agents"]
        if any(a.get("kwargs", {}).get("bundle") != "h0" for a in models[pair_id]):
            raise ValueError("selectors require the source author's H0 model configuration")
        phase = directory / "selector"
        sessions.prepare_session(phase, record={"winner": str(original / "work" / "pair" / "win"),
                                                "loser": str(original / "work" / "pair" / "lose")},
                                 role="selector", text=PROMPT.read_text(), runtime=runtime)
        (phase / "work" / "tools" / "patchcheck").unlink()
        reference = phase / "work" / "reference"
        shutil.rmtree(reference)
        shutil.copytree(original / "work" / "reference", reference)
        (reference / "author.md").write_text(
            (original / "tasks" / f"{pair_id}-simple" / "instruction.md").read_text())
        config = read(phase / "config.json")
        config["agents"] = models[pair_id]
        config["environment"]["mounts"].append({"type": "bind", "source": str(candidate),
                                                "target": "/work/candidate", "read_only": True})
        dump_json(phase / "config.json", config)
        frozen.extend(p for p in directory.rglob("*") if p.is_file())
    dump_json(root / "thresholds.json", records)
    frozen.append(root / "thresholds.json")
    manifest = {"stage": "dsh-simple-review-selection", "source": str(source), "rounds": rounds,
                "review": [p for p, r in records.items() if r["threshold"]["passed"]], "rules": rules,
                "review_models": models, "code_sha256": code_hashes(),
                "input_sha256": {str(p.relative_to(root)): sha(p) for p in sorted(frozen)}}
    dump_json(root / "manifest.json", manifest)
    return manifest


def review_pair(root: Path, pair_id: str) -> dict:
    manifest = verify(root)
    if pair_id not in manifest["review"]:
        raise ValueError(f"{pair_id} did not pass the thresholds")
    directory = root / pair_id
    # An interrupted attempt is retained, never silently rerun or reinterpreted.
    with (directory / "attempt.json").open("x") as attempt:
        json.dump({"round": pair_id}, attempt)
    session = directory / "selector"
    try:
        result = sessions.run_session(session, server=None, round_id=int(pair_id[1:]), role="selector")
    except Exception:
        summary = {"selected": False, "state": "error", "error": traceback.format_exc()}
        dump_json(directory / "summary.json", summary)
        return summary
    verify(root)
    review = read_review(session / "out")
    completed = (result.get("pier_returncode") == 0 and result.get("finish_reason") == "completed"
                 and not result.get("failure") and not result.get("exception"))
    summary = {"session": result, "review": review, "selected": completed and review.get("passed") is True,
               "state": "error" if not completed else "protocol_error" if "protocol_error" in review
               else "selected" if review["passed"] else "rejected"}
    dump_json(directory / "summary.json", summary)
    return summary


def finish(root: Path) -> dict:
    manifest = verify(root)
    pairs = read(root / "thresholds.json")
    for pair_id, entry in pairs.items():
        entry.update(selected=False, state="threshold_rejected")
        if entry["threshold"]["passed"]:
            path = root / pair_id / "summary.json"
            if path.is_file():
                summary = read(path)
                # Parse final files again, so a stale summary cannot override a bad verdict.
                review = read_review(root / pair_id / "selector" / "out")
                entry.update(summary)
                entry["selected"] = summary.get("state") == "selected" and review.get("passed") is True
                if summary.get("state") == "selected" and not entry["selected"]:
                    entry["state"] = "protocol_error" if "protocol_error" in review else "rejected"
                entry["review"] = review
            else:
                entry["state"] = "incomplete" if (root / pair_id / "attempt.json").exists() else "pending"
    selection = {"source": manifest["source"], "rules": manifest["rules"]["version"],
                 "selected": [p for p, e in pairs.items() if e["selected"]], "pairs": pairs}
    dump_json(root / "selection.json", selection)
    return selection


def build_bundle(root: Path, dest: Path, name: str, archive: Path, lock: Path) -> dict:
    from transharness.native.deepseek.construction.compose import compose

    selection = finish(root)
    if any(e["state"] in ("pending", "incomplete") for e in selection["pairs"].values()):
        raise ValueError("selection is unfinished")
    if not selection["selected"]:
        raise ValueError("nothing was selected")
    members = []
    for pair_id in selection["selected"]:
        candidate = root / pair_id / "candidate"
        proposal = read(candidate / "proposal.json")
        members.append({"source": str(candidate / "patch.ts"), "slot": proposal["target_module"],
                        "variant": proposal["candidate_variant"],
                        "intervention": (candidate / "intervention.txt").read_text(),
                        "origin": f"{selection['source']} {pair_id}; {root / 'selection.json'}"})
    spec = {"bundle_id": name, "members": members}
    dump_json(root / "compose-spec.json", spec)
    return compose(dest=dest, bundle_id=name, members=members, archive=archive, lock=read(lock))

