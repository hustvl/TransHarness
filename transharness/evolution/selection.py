"""Select which finished patches of a proposal run may be used: fixed thresholds, then a semantic review.

A separate stage after `session.py`.  It reads a finished run and never changes it.
1. Thresholds, on the host and without a model, from the replay statistics the fixed checker
   already recorded (`<pair>/summary.json` final): the patch must have been replayed, must not act
   on both runs of nearly every other pair, and must act on the losing run only at least as often
   as on the winning run only.  The rules are `selection-rules.json`, frozen with the stage.
2. Semantic review of each patch that passed the thresholds: one Mini session with the pair's
   records and the patch's final files, all read-only, and no statistics, answers three fixed
   questions (`prompts/selector.md`) with pass or fail and evidence.  The host reads only that
   structure; a patch is selected when all three pass.  A malformed answer is a protocol error,
   not a verdict, and the patch is not selected.
The selected pairs can then be assembled into a DeepSWE bundle by build_bundle.py.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback

from transharness.runtime.support import DEFAULT_IMAGE, docker_arguments, mount, sha, snapshot, usage, write_json
from transharness.evolution.session import (
    CANDIDATE_FILES, SESSION_SECONDS, SessionDeadlineExceeded, configure, load_key,
    require_submission, session_deadline, write_reference,
)
from transharness.trajectories.profile import INSTRUCTION_FILE, PROFILE_FILE, profile

PACKAGE = Path(__file__).parent
HARNESS = PACKAGE.parent / "runtime"
REPO = PACKAGE.parents[1]
RULES = PACKAGE / "selection-rules.json"
PROMPT = PACKAGE / "prompts" / "selector.md"
VERDICTS = ("pass", "fail")
BUNDLE_BUILDER = PACKAGE.parent / "evaluation" / "build_bundle.py"


def frozen_files() -> list[Path]:
    """Every file that decides what this stage does or shows a session."""
    files = [Path(__file__), RULES, PROMPT, PACKAGE / "traj.py", PACKAGE / "session.py",
             HARNESS / "trajectory.py", HARNESS / "api.py", HARNESS / "support.py"]
    files += sorted(p for p in (PACKAGE / "reference").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    files += sorted((PACKAGE.parent / "trajectories").glob("*.py"))
    return files


def code_hashes() -> dict:
    return {str(p.relative_to(REPO)): sha(p) for p in frozen_files()}


def threshold(final: dict, rules: dict) -> dict:
    """The fixed rules on one pair's host-only replay statistics."""
    if final.get("stage") != rules["stage"]:
        return {"passed": False, "failed": [f"stage is {final.get('stage')!r}, not {rules['stage']!r}"]}
    other = final["other_tasks"]
    n = other["lose_only"] + other["win_only"] + other["both"] + other["neither"]
    if n == 0:
        raise ValueError("no other pairs were replayed")
    values = {**other, "n_other_pairs": n, "both_fraction": round(other["both"] / n, 4),
              "unsolved_fired": final["unsolved"]["fired"], "unsolved_n": final["unsolved"]["n"]}
    failed = []
    limit = rules["other_pairs_both_fired_below_fraction"]  # null disables this rule
    if limit is not None and not other["both"] / n < limit:
        failed.append(f"acts on both runs of {other['both']}/{n} other pairs, "
                      f"not below {rules['other_pairs_both_fired_below_fraction']}")
    if rules["lose_only_at_least_win_only"] and other["lose_only"] < other["win_only"]:
        failed.append(f"acts on the losing run only in {other['lose_only']} other pairs, "
                      f"fewer than on the winning run only ({other['win_only']})")
    return {"passed": not failed, "failed": failed, "values": values}


def read_review(out: Path, checks=("diagnosis", "carry_over", "instruction")) -> dict:
    """The session's verdicts, or the protocol error that keeps the patch unselected."""
    try:
        answer = json.loads((out / "selection-review.json").read_text())
    except (OSError, ValueError) as exc:
        return {"protocol_error": f"selection-review.json unreadable: {exc}"}
    if not isinstance(answer, dict) or set(answer) != set(checks):
        return {"protocol_error": f"selection-review.json must have exactly the keys {list(checks)}"}
    for check in checks:
        item = answer[check]
        if not isinstance(item, dict) or item.get("verdict") not in VERDICTS:
            return {"protocol_error": f"{check}: verdict must be one of {VERDICTS}"}
        evidence = item.get("evidence")
        if not isinstance(evidence, list) or not evidence or not all(isinstance(e, str) and e.strip() for e in evidence):
            return {"protocol_error": f"{check}: evidence must be a list of non-empty strings"}
    if not (out / "selection-review.md").is_file():
        return {"protocol_error": "selection-review.md is missing"}
    return {"verdicts": {check: answer[check]["verdict"] for check in checks},
            "passed": all(answer[check]["verdict"] == "pass" for check in checks)}


def prepare(root: Path, source: Path, image: str = DEFAULT_IMAGE, rules_path: Path = RULES) -> dict:
    """Apply the thresholds and freeze, for each surviving pair, the files its review will see."""
    if root.exists():
        raise FileExistsError(f"refuse overwriting selection: {root}")
    source = source.resolve()
    rules = json.loads(rules_path.read_text())
    proposal = json.loads((source / "manifest.json").read_text())
    root.mkdir(parents=True)
    shutil.copyfile(rules_path, root / "selection-rules.json")
    pairs, inputs = {}, {}
    for pair_id in proposal["pairs"]:
        summary = json.loads((source / pair_id / "summary.json").read_text())
        inputs[f"{pair_id}/summary.json"] = sha(source / pair_id / "summary.json")
        if not summary.get("materialized"):
            pairs[pair_id] = {"threshold": {"passed": False, "failed": ["no materialized patch"]},
                              "review_outcome": summary.get("review_outcome")}
            continue
        final = source / pair_id / "final"
        pairs[pair_id] = {"threshold": threshold(summary["final"], rules),
                          "review_outcome": summary.get("review_outcome"),
                          "last_session": json.loads((final / "bundle.json").read_text())["last_session"]}
        if pairs[pair_id]["threshold"]["passed"]:
            candidate = root / pair_id / "candidate"
            snapshot(final / "candidate", candidate, names=CANDIDATE_FILES)
            write_json(candidate / "provenance.json", {"last_session": pairs[pair_id]["last_session"],
                                                       "proposal_review_outcome": summary.get("review_outcome")})
            inputs.update({f"{pair_id}/candidate/{p.name}": sha(p) for p in sorted(candidate.iterdir())})
            for side in ("win", "lose"):
                for name in ("trajectory.json", PROFILE_FILE, INSTRUCTION_FILE):
                    relative = f"{pair_id}/pair/{side}/{name}"
                    if (source / relative).is_file():
                        inputs[relative] = sha(source / relative)
    baseline = json.loads((source / "baseline-settings.json").read_text())
    manifest = {"stage": "selection", "rules": rules, "rules_sha256": sha(rules_path), "source": str(source),
                "source_variant": proposal.get("variant"), "source_flow": proposal.get("flow"),
                "agent": f"mini-swe-agent 2.4.6 + {baseline['model_config']['model_name']}",
                "model_config_from": "source baseline-settings.json", "key_env": proposal.get("key_env", "DEEPSEEK_API_KEY"),
                "image": image, "session_seconds": proposal.get("session_seconds", SESSION_SECONDS),
                "review": sorted(p for p, r in pairs.items() if r["threshold"]["passed"]),
                "code_sha256": code_hashes(), "input_sha256": inputs,
                "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    write_json(root / "manifest.json", manifest)
    write_json(root / "thresholds.json", pairs)
    return manifest


def write_traj(tools: Path):
    """Only the paged trajectory reader; this stage has no patchcheck."""
    lib = tools / "lib" / "transharness"
    for package, names in ((HARNESS, ("api.py", "trajectory.py")), (PACKAGE, ("traj.py",))):
        (lib / package.name).mkdir(parents=True)
        (lib / package.name / "__init__.py").write_text("")
        for name in names:
            shutil.copyfile(package / name, lib / package.name / name)
    (lib / "__init__.py").write_text("")
    shutil.copytree(PACKAGE.parent / "trajectories", lib / "trajectories",
                    ignore=shutil.ignore_patterns("__pycache__"))
    script = tools / "traj"
    script.write_text("#!/bin/sh\nexport PYTHONPATH=/work/tools/lib PYTHONDONTWRITEBYTECODE=1\n"
                      "exec python3 -m transharness.evolution.traj \"$@\"\n")
    script.chmod(0o755)


def review_pair(root: Path, pair_id: str) -> dict:
    """One Mini semantic review session in a key-free, no-network container."""
    from minisweagent.environments.docker import DockerEnvironment
    from transharness.runtime.adapter import Agent, ExtensibleLitellmModel
    from transharness.runtime.api import Runtime
    manifest = json.loads((root / "manifest.json").read_text())
    if code_hashes() != manifest["code_sha256"]:
        raise ValueError("selection code differs from the frozen manifest")
    source = Path(manifest["source"])
    directory = root / pair_id
    for relative, expected in manifest["input_sha256"].items():
        if relative.startswith(f"{pair_id}/"):
            path = root / relative if "/candidate/" in relative else source / relative
            if sha(path) != expected:
                raise ValueError(f"input differs from the frozen manifest: {relative}")
    phase = directory / "selector"
    phase.mkdir()
    (phase / "out").mkdir()
    write_traj(phase / "tools")
    write_reference(phase / "reference", author_instruction=None,
                    harness=profile(source / pair_id / "pair" / "win"))
    prompt = PROMPT.read_text()
    (phase / "task.md").write_text(prompt)
    run_args = [*docker_arguments(), *mount(source / pair_id / "pair", "/work/pair"),
                *mount(directory / "candidate", "/work/candidate"), *mount(phase / "tools", "/work/tools"),
                *mount(phase / "reference", "/work/reference"), *mount(phase / "out", "/work/out", writable=True)]
    env = DockerEnvironment(image=manifest["image"], cwd="/work", run_args=run_args, container_timeout="4h", timeout=30)
    write_json(phase / "container.json", {"id": env.container_id, "image": manifest["image"], "network": "none",
                                          "key_forwarding": False})
    baseline = json.loads((source / "baseline-settings.json").read_text())
    runtime = Runtime()  # H0: no extension
    model = ExtensibleLitellmModel(runtime=runtime, **baseline["model_config"])
    model.abort_exceptions = [*model.abort_exceptions, SessionDeadlineExceeded]
    seconds = manifest.get("session_seconds", SESSION_SECONDS)
    config = baseline["agent_config"] | {"output_path": str(phase / "trajectory.json"),
                                         "wall_time_limit_seconds": seconds}
    agent = Agent(model, env, runtime=runtime, **config)
    started = time.monotonic()
    result = {"exit_status": "not_started"}
    try:
        with (phase / "console.log").open("w") as log, redirect_stdout(log), redirect_stderr(log), session_deadline(seconds):
            result = agent.run(prompt)
    except SessionDeadlineExceeded:
        result = {"exit_status": "TimeExceeded"}
    except Exception:
        (phase / "error.txt").write_text(traceback.format_exc())
        result = {"exit_status": "error", "error": traceback.format_exc()[-2000:]}
    finally:
        subprocess.run(["docker", "rm", "-f", env.container_id], capture_output=True, timeout=60)
        env.container_id = None
    summary = {"pair": pair_id, "exit_status": result.get("exit_status"), "model_calls": agent.n_calls,
               "cost_estimate": agent.cost, "usage": usage(agent.messages),
               "elapsed_seconds": round(time.monotonic() - started, 1), **read_review(phase / "out")}
    write_json(directory / "summary.json", summary)
    require_submission(summary, "selector", directory / "summary.json")
    if "protocol_error" in summary:
        raise RuntimeError(f"Selector did not provide a valid semantic review; see {directory / 'summary.json'}")
    return summary


def finish(root: Path) -> dict:
    """Combine thresholds and reviews into selection.json; the selected pairs keep the source order."""
    manifest = json.loads((root / "manifest.json").read_text())
    thresholds = json.loads((root / "thresholds.json").read_text())
    pairs = {}
    for pair_id, record in thresholds.items():
        entry = dict(record)
        if record["threshold"]["passed"]:
            summary = json.loads((root / pair_id / "summary.json").read_text()) \
                if (root / pair_id / "summary.json").is_file() else {"protocol_error": "review did not run"}
            entry["semantic"] = {k: summary[k] for k in ("verdicts", "passed", "protocol_error", "exit_status",
                                                         "cost_estimate") if k in summary}
            review = read_review(root / pair_id / "selector" / "out", manifest["rules"]["semantic_checks"])
            entry["selected"] = (summary.get("exit_status") == "Submitted"
                                 and "protocol_error" not in summary
                                 and summary.get("passed") is True
                                 and review.get("passed") is True)
        else:
            entry["selected"] = False
        pairs[pair_id] = entry
    selection = {"source": manifest["source"], "rules": manifest["rules"]["version"],
                 "selected": [p for p, e in pairs.items() if e["selected"]], "pairs": pairs}
    write_json(root / "selection.json", selection)
    return selection


def build_bundle(root: Path, output: Path, name: str):
    selection = finish(root)
    if not selection["selected"]:
        raise ValueError("nothing was selected")
    manifest = json.loads((root / "manifest.json").read_text())
    source = Path(manifest["source"])
    for pair_id in selection["selected"]:
        relative = f"{pair_id}/candidate/patch.py"
        expected = manifest["input_sha256"][relative]
        if sha(root / relative) != expected or sha(source / pair_id / "final/candidate/patch.py") != expected:
            raise ValueError(f"Policy changed after semantic selection: {pair_id}")
    subprocess.run([sys.executable, "-I", str(BUNDLE_BUILDER), "--source", selection["source"],
                    "--pairs", ",".join(selection["selected"]), "--name", name, "--output", str(output)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, required=True, help="new directory for this selection")
    parser.add_argument("--source", type=Path, help="finished proposal run (with --prepare)")
    parser.add_argument("--prepare", action="store_true", help="apply the thresholds and freeze the reviews' inputs")
    parser.add_argument("--rules", type=Path, default=RULES, help="rules file for --prepare (default: the frozen one)")
    parser.add_argument("--pair", help="review one surviving pair (calls the source run's model)")
    parser.add_argument("--batch", type=int, metavar="CONCURRENCY", help="review every surviving pair, then finish")
    parser.add_argument("--finish", action="store_true", help="write selection.json")
    parser.add_argument("--bundle", type=Path, help="assemble the selected patches into this new bundle directory")
    parser.add_argument("--bundle-name")
    parser.add_argument("--credentials", type=Path, default=Path(".env"))
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    args = parser.parse_args()
    if args.batch is not None and args.batch < 1:
        parser.error('--batch must be a positive concurrency')
    root = args.root.resolve()
    if args.prepare:
        if args.source is None:
            parser.error("--prepare needs --source")
        manifest = prepare(root, args.source, args.image, args.rules.resolve())
        print(json.dumps({"review": manifest["review"]}, ensure_ascii=False))
    if args.pair:
        configure(root, args.pair)
        manifest = json.loads((root / "manifest.json").read_text())
        load_key(args.credentials.resolve(), manifest["key_env"])
        try:
            print(json.dumps(review_pair(root, args.pair), ensure_ascii=False), flush=True)
        except Exception:
            (root / args.pair / "failure.txt").write_text(traceback.format_exc())
            raise
    if args.batch:
        manifest = json.loads((root / 'manifest.json').read_text())
        pending = list(manifest["review"])
        reused_failures = []
        for pair_id in manifest["review"]:
            path = root / pair_id / "summary.json"
            if path.is_file():
                pending.remove(pair_id)
                completed = json.loads(path.read_text())
                if completed.get("exit_status") != "Submitted" or "protocol_error" in completed:
                    reused_failures.append(pair_id)
        if pending:
            from transharness.preflight import check as preflight
            preflight(docker_image=args.image)
            load_key(args.credentials.resolve(), manifest['key_env'])
        running, failures = [], reused_failures
        while pending or running:
            while pending and len(running) < args.batch:
                pair_id = pending.pop(0)
                log = (root / f"{pair_id}.log").open("w")
                running.append((pair_id, log, subprocess.Popen(
                    [sys.executable, "-m", "transharness.evolution.selection", "--root", str(root), "--pair", pair_id,
                     "--image", args.image, "--credentials", str(args.credentials.resolve())],
                    cwd=REPO, stdout=log, stderr=subprocess.STDOUT)))
            time.sleep(5)
            for item in [r for r in running if r[2].poll() is not None]:
                running.remove(item)
                item[1].close()
                if item[2].returncode:
                    failures.append(item[0])
                print(json.dumps({"pair": item[0], "returncode": item[2].returncode}), flush=True)
        if failures:
            parser.exit(1, 'Selection workers failed: ' + ', '.join(failures) + '. Inspect their failure files before continuing.\n')
    if args.finish or args.batch:
        selection = finish(root)
        print(json.dumps({"selected": selection["selected"]}, ensure_ascii=False))
    if args.bundle:
        if not args.bundle_name:
            parser.error("--bundle needs --bundle-name")
        build_bundle(root, args.bundle.resolve(), args.bundle_name)


if __name__ == "__main__":
    main()
