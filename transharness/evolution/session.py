"""Construct runtime interventions from paired executions.

An author proposes an intervention; a separate reviewer may revise wording or
return it for one author refinement. An isolated checker replays the final
candidate before independent semantic selection.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from importlib.metadata import distribution, distributions, version
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback

from transharness.runtime.api import SLOTS
from transharness.runtime.support import DEFAULT_IMAGE, docker_arguments, mount, sha, snapshot, usage, write_json
from transharness.trajectories.profile import copy_record, profile, read

PACKAGE = Path(__file__).parent
HARNESS = PACKAGE.parent / "runtime"
REPO = PACKAGE.parents[1]
SELECTION = Path("data/evolution-pairs")
ARCHIVE = Path("data/source-trajectories")
ROLES = ("author", "reviewer")
REVIEW_OUTCOMES = ("pass", "text_fixed", "return")
MAX_CHECKS = 5
SESSION_SECONDS = 3 * 3600
VARIANT = "evidence-grounded"
CANDIDATE_FILES = ("diagnosis.md", "defect.json", "proposal.json", "patch.py", "intervention.txt", "notes.md",
                   "review.md", "review.json")


class SessionDeadlineExceeded(BaseException):
    """An absolute deadline, including time spent in an upstream request retry."""


@contextmanager
def session_deadline(seconds):
    def expire(signum, frame):
        raise SessionDeadlineExceeded

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def copy_regular(source: Path, target: Path):
    """Copy a session's out/ without following or keeping links it may have made."""
    target.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.rglob("*")):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            continue
        destination = target / path.relative_to(source)
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)


def _copy_run(trajectory: Path, destination: Path, hashes: dict, root: Path):
    for target in copy_record(trajectory, destination):
        hashes[target.relative_to(root).as_posix()] = sha(target)


def step_count(path: Path) -> int:
    reader, data = read(path)
    return len(reader.steps(data))


def prepare(root: Path, pair_ids: list[str], *, selection: Path = SELECTION, archive: Path = ARCHIVE,
            image: str = DEFAULT_IMAGE, baseline_settings: Path | None = None,
            model_config: Path | None = None, key_env: str = "DEEPSEEK_API_KEY",
            exclude_replay_tasks: tuple[str, ...] = ()) -> dict:
    """Freeze code, inputs and settings for a batch of pairs; one directory per pair."""
    if root.exists():
        raise FileExistsError(f"refuse overwriting experiment: {root}")
    pairs = {p["pair_id"]: p for p in map(json.loads, (selection / "pairs.jsonl").read_text().splitlines())}
    sources = json.loads((selection / "evolution-sources.json").read_text())
    root.mkdir(parents=True)
    code = root / "code" / "transharness"
    code.mkdir(parents=True)
    (code / "__init__.py").write_text("")
    for package in (HARNESS, PACKAGE, PACKAGE.parent / "trajectories"):
        shutil.copytree(package, code / package.name, ignore=shutil.ignore_patterns("__pycache__"))
    hashes, runs = {}, {}
    for source in sources:
        for group in ("wins", "losses"):
            for trial in source[group]:
                relative = Path(source["source_id"]) / Path(trial["trajectory"]).name.removesuffix(".trajectory.json")
                _copy_run((selection / trial["trajectory"]).resolve(strict=True), root / "corpus" / relative, hashes, root)
                runs[trial["trajectory"]] = "/corpus/" + (relative / "trajectory.json").as_posix()
    index = [json.loads(line) for line in (archive / "index.jsonl").read_text().splitlines()]
    if any("overlay_role" in r for r in index):
        index = [r for r in index if r["overlay_role"] == "canonical"]
    valid = [r for r in index if not r.get("exception") and r["reward"] in (0, 1)]
    by_task = {}
    for record in valid:
        by_task.setdefault(record["task"], []).append(record)
    never_solved = {task for task, records in by_task.items()
                    if len(records) == 3 and not any(r["reward"] for r in records)}
    excluded_replay = set(exclude_replay_tasks)
    if not excluded_replay <= never_solved:
        raise ValueError("replay exclusions must name complete 0/3 tasks")
    never_solved -= excluded_replay
    unsolved = []
    for record in sorted(valid, key=lambda r: r["trial"]):
        if record["task"] in never_solved:
            trajectory = (archive / record.get("path", record["trial"] + "/agent/trajectory.json")).resolve(strict=True)
            if not trajectory.is_relative_to(archive.resolve()):
                raise ValueError("archive path escapes its root")
            _copy_run(trajectory,
                      root / "corpus" / "unsolved" / record["trial"], hashes, root)
            unsolved.append(f"/corpus/unsolved/{record['trial']}/trajectory.json")
    # A patch may name no task or repository of the archive.
    forbidden = set()
    for record in index:
        task = record["task"]
        forbidden.add(task)
        match = re.fullmatch(r"instance_(.+?)__(.+?)-[0-9a-f]{40}(?:-.*)?", task)
        if match:
            forbidden.update({f"{match[1]}/{match[2]}", match[2]})
        if repo := record.get("repo"):
            forbidden.update({repo, repo.rsplit("/", 1)[-1]})
            if "/" not in repo and (org := record.get("org")):
                forbidden.add(f"{org}/{repo}")
    for pair_id in pair_ids:
        chosen = pairs[pair_id]
        directory = root / pair_id
        for side, key in (("win", "winner"), ("lose", "loser")):
            copy_record(root / runs[chosen[key]].removeprefix("/"), directory / "pair" / side)
        write_json(directory / "pair" / "pair.json", {
            "win": "the run that passed the hidden evaluation", "lose": "the run that failed it",
            **{f"{side}_steps": step_count(directory / "pair" / side / "trajectory.json") for side in ("win", "lose")}})
        write_json(directory / "checker-corpus.json", {
            "own": {"win": runs[chosen["winner"]], "lose": runs[chosen["loser"]]},
            "other_pairs": [{"winner": runs[p["winner"]], "loser": runs[p["loser"]]}
                            for p in pairs.values() if p["task"] != chosen["task"]],
            "unsolved": unsolved, "forbidden": sorted(forbidden)})
        write_json(directory / "pair-record.json", chosen)
    baseline = json.loads((baseline_settings or selection / "baseline-settings.json").read_text())
    if model_config is not None:
        baseline["model_config"] = json.loads(model_config.read_text())
    session_seconds = baseline.get("agent_config", {}).get("wall_time_limit_seconds") or SESSION_SECONDS
    if type(session_seconds) not in (int, float) or not 0 < session_seconds <= SESSION_SECONDS:
        raise ValueError(f"wall_time_limit_seconds must be between 0 and {SESSION_SECONDS}")
    write_json(root / "baseline-settings.json", baseline)
    write_json(root / "input-sha256.json", hashes)
    write_json(root / "code-sha256.json", {str(p.relative_to(root / "code")): sha(p)
                                           for p in sorted((root / "code").rglob("*")) if p.is_file()})
    write_json(root / "dependencies.json", {d.metadata["Name"]: d.version for d in distributions()})
    harnesses = {profile(p.parent) for p in (root / "corpus").rglob("trajectory.json")}
    if len(harnesses) != 1:
        raise ValueError("A construction batch must use a single source harness")
    manifest = {"flow": "author-review-refine", "variant": VARIANT, "harness": harnesses.pop(),
                "agent": f"mini-swe-agent 2.4.6 + {baseline['model_config']['model_name']}",
                "pairs": pair_ids, "roles": [*ROLES, "rework only on return"], "max_checks_per_session": MAX_CHECKS,
                "session_seconds": session_seconds, "image": image,
                "endpoint": baseline["model_config"].get("model_kwargs", {}).get("api_base"), "key_env": key_env,
                "selection": str(selection.resolve()), "archive": str(archive.resolve()),
                "archive_records": {"canonical": len(index), "valid": len(valid),
                                    "excluded": len(index) - len(valid)},
                "replay": {"other_pairs_per_pair": "the other tasks' pairs", "unsolved_runs": len(unsolved),
                           "excluded_tasks": sorted(excluded_replay)},
                "package": "transharness",
                "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    write_json(root / "manifest.json", manifest)
    return manifest


def isolated_check(root: Path, directory: Path, candidate: Path, image: str) -> dict:
    command = ["docker", "run", *docker_arguments(), *mount(root / "code", "/opt/transharness"),
               *mount(root / "corpus", "/corpus"), *mount(directory / "checker-corpus.json", "/checker-corpus.json"),
               *mount(candidate, "/candidate"), "-e", "PYTHONPATH=/opt/transharness", "-e", "PYTHONDONTWRITEBYTECODE=1",
               image, "python3", "-m", "transharness.evolution.check", "--out", "/candidate",
               "--corpus", "/checker-corpus.json"]
    result = subprocess.run(command, text=True, capture_output=True, timeout=600)
    if result.returncode:
        problem = result.stderr[-5000:]
        return {"stage": "checker_error", "problems": [problem],
                "report": f"stage: checker_error\nthe checker failed:\n{problem}\n"}
    return json.loads(result.stdout)


class Checks:
    """Answers one session's patchcheck requests; a check counts once its files can be judged."""

    def __init__(self, root: Path, directory: Path, phase: Path, image: str):
        self.root, self.directory, self.phase, self.image = root, directory, phase, image
        self.used = 0
        self.error = None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)

    def serve(self):
        seen = set()
        while not self.stop.wait(.2):
            exchange = self.phase / "exchange"
            for request in sorted(exchange.glob("*.request.json"), key=lambda p: p.stat().st_mtime_ns):
                identifier = request.name.removesuffix(".request.json")
                if identifier in seen:
                    continue
                seen.add(identifier)
                self.answer(identifier, len(seen))

    def answer(self, identifier: str, n: int):
        destination = self.phase / "checks" / f"{n:02d}-{identifier}"
        try:
            if self.used >= MAX_CHECKS:
                text = f"check {n} refused: this session's {MAX_CHECKS} checks are used up.\n"
                destination.mkdir(parents=True)
            else:
                snapshot(self.phase / "out", destination / "candidate", names=CANDIDATE_FILES)
                result = isolated_check(self.root, self.directory, destination / "candidate", self.image)
                write_json(destination / "result.json", result)
                if result["stage"] not in ("incomplete", "no_transferable_defect"):
                    self.used += 1
                text = f"check {n} (counted checks used: {self.used} of {MAX_CHECKS})\n" + result["report"]
        except Exception:
            self.error = traceback.format_exc()
            text = f"check {n}: the checker failed:\n{self.error}"
            destination.mkdir(parents=True, exist_ok=True)
        (destination / "report.txt").write_text(text)
        temporary = self.phase / "exchange" / f".{identifier}.tmp"
        temporary.write_text(text)
        temporary.rename(self.phase / "exchange" / f"{identifier}.response.json")


def write_tools(tools: Path):
    """traj (a paged reader over the harness's own trajectory parser) and patchcheck, with the plugin API."""
    lib = tools / "lib" / "transharness"
    for package, names in ((HARNESS, ("api.py", "trajectory.py", "patchcheck.py")), (PACKAGE, ("traj.py",))):
        (lib / package.name).mkdir(parents=True)
        (lib / package.name / "__init__.py").write_text("")
        for name in names:
            shutil.copyfile(package / name, lib / package.name / name)
    (lib / "__init__.py").write_text("")
    shutil.copytree(PACKAGE.parent / "trajectories", lib / "trajectories",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for name, module in (("traj", "evolution.traj"), ("patchcheck", "runtime.patchcheck")):
        script = tools / name
        script.write_text("#!/bin/sh\nexport PYTHONPATH=/work/tools/lib PYTHONDONTWRITEBYTECODE=1\n"
                          f"exec python3 -m transharness.{module} \"$@\"\n")
        script.chmod(0o755)


def write_reference(reference: Path, *, author_instruction: str | None, harness="mini-swe"):
    """The contract, the description of the harness, and the harness's upstream source unchanged, with its license."""
    import minisweagent
    shutil.copytree(PACKAGE / "reference", reference)
    if harness != "mini-swe":
        source = PACKAGE / "reference" / "profiles" / f"{harness}.md"
        shutil.copyfile(source, reference / "harness.md")
    shutil.copyfile(HARNESS / "api.py", reference / "api.py")
    upstream = reference / "minisweagent"
    shutil.copytree(Path(minisweagent.__file__).parent, upstream, ignore=shutil.ignore_patterns("__pycache__"))
    dist = distribution("mini-swe-agent")
    (license_file,) = [f for f in dist.files if f.name == "LICENSE.md"]
    shutil.copyfile(dist.locate_file(license_file), upstream / "LICENSE.md")
    if author_instruction is not None:
        (reference / "author.md").write_text(author_instruction)


def instruction(role: str) -> str:
    prompts = PACKAGE / "prompts"
    if role == "rework":
        return (prompts / "author.md").read_text() + (prompts / "rework.md").read_text()
    return (prompts / f"{role}.md").read_text()


def run_phase(root: Path, directory: Path, role: str, baseline: dict, image: str, *,
              previous: Path | None = None, checks_name: str = "author-checks") -> dict:
    """One Mini session.  Its out/ starts as the previous session's out/ plus that session's check reports."""
    from minisweagent.environments.docker import DockerEnvironment
    from transharness.runtime.adapter import Agent, ExtensibleLitellmModel
    from transharness.runtime.api import Runtime
    phase = directory / role
    phase.mkdir()
    (phase / "out").mkdir()
    if previous is not None:
        copy_regular(previous / "out", phase / "out")
        reports = phase / "out" / checks_name
        reports.mkdir(exist_ok=True)
        for report in sorted((previous / "checks").glob("*/report.txt")):
            shutil.copyfile(report, reports / f"{report.parent.name}.txt")
    (phase / "exchange").mkdir()
    write_tools(phase / "tools")
    harness = profile(directory / "pair" / "win")
    write_reference(phase / "reference", author_instruction=instruction("author") if role == "reviewer" else None,
                    harness=harness)
    prompt = instruction(role)
    (phase / "task.md").write_text(prompt)
    run_args = [*docker_arguments(), *mount(directory / "pair", "/work/pair"),
                *mount(phase / "tools", "/work/tools"), *mount(phase / "reference", "/work/reference"),
                *mount(phase / "out", "/work/out", writable=True),
                *mount(phase / "exchange", "/work/.check", writable=True)]
    env = DockerEnvironment(image=image, cwd="/work", run_args=run_args, container_timeout="4h", timeout=30)
    write_json(phase / "container.json", {"id": env.container_id, "image": image, "network": "none",
                                          "key_forwarding": False})
    checker = Checks(root, directory, phase, image)
    runtime = Runtime()  # H0: no extension, the adapter delegates every path to upstream
    model = ExtensibleLitellmModel(runtime=runtime, **baseline["model_config"])
    model.abort_exceptions = [*model.abort_exceptions, SessionDeadlineExceeded]
    seconds = json.loads((root / "manifest.json").read_text()).get("session_seconds", SESSION_SECONDS)
    config = baseline["agent_config"] | {"output_path": str(phase / "trajectory.json"),
                                         "wall_time_limit_seconds": seconds}
    agent = Agent(model, env, runtime=runtime, **config)
    started = time.monotonic()
    checker.thread.start()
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
        time.sleep(1)
        checker.stop.set()
        checker.thread.join(timeout=700)
        subprocess.run(["docker", "rm", "-f", env.container_id], capture_output=True, timeout=60)
        env.container_id = None
    summary = {"role": role, "exit_status": result.get("exit_status"), "model_calls": agent.n_calls,
               "cost_estimate": agent.cost, "usage": usage(agent.messages),
               "elapsed_seconds": round(time.monotonic() - started, 1), "checks_counted": checker.used,
               "check_requests": len(list((phase / "checks").glob("*"))) if (phase / "checks").is_dir() else 0,
               "checker_error": checker.error}
    write_json(phase / "summary.json", summary)
    return summary


def review_outcome(out: Path) -> str:
    """The reviewer's outcome from review.json, or why it cannot be read; never guessed from review.md."""
    try:
        outcome = json.loads((out / "review.json").read_text()).get("outcome")
    except (OSError, ValueError, AttributeError) as exc:
        return f"unreadable: {exc}"
    return outcome if outcome in REVIEW_OUTCOMES else f"unreadable: outcome {outcome!r}"


def require_submission(summary: dict, role: str, report: Path):
    status = summary.get("exit_status")
    if status != "Submitted":
        raise RuntimeError(f"{role} session did not submit ({status}); see {report}")
    if summary.get("checker_error"):
        raise RuntimeError(f"{role} replay worker failed; see {report}")


def run_pair(root: Path, pair_id: str, image: str = DEFAULT_IMAGE) -> dict:
    directory = root / pair_id
    baseline = json.loads((root / "baseline-settings.json").read_text())
    summary = {"pair": pair_id, "task": json.loads((directory / "pair-record.json").read_text())["task"]}
    summary["author"] = run_phase(root, directory, "author", baseline, image)
    last = directory / "author"
    require_submission(summary["author"], last.name, last / "summary.json")
    defect = _json(last / "out" / "defect.json")
    if not isinstance(defect, dict) or type(defect.get("transferable")) is not bool:
        raise RuntimeError(f"Author did not provide a valid defect.json; see {last / 'out'}")
    summary["reviewer"] = run_phase(root, directory, "reviewer", baseline, image, previous=last)
    last = directory / "reviewer"
    require_submission(summary["reviewer"], last.name, last / "summary.json")
    summary["review_outcome"] = review_outcome(last / "out")
    if summary["review_outcome"] not in REVIEW_OUTCOMES:
        raise RuntimeError(f"Reviewer did not provide a valid review.json; see {last / 'out'}")
    if summary["review_outcome"] == "return":
        summary["rework"] = run_phase(root, directory, "rework", baseline, image, previous=last,
                                      checks_name="reviewer-checks")
        last = directory / "rework"
        require_submission(summary["rework"], last.name, last / "summary.json")
    final = directory / "final"
    snapshot(last / "out", final / "candidate", names=CANDIDATE_FILES)
    result = isolated_check(root, directory, final / "candidate", image)
    write_json(final / "check.json", result)
    (final / "report.txt").write_text(result.get("report", ""))
    if result["stage"] == "checker_error":
        raise RuntimeError(f"Final replay worker failed; see {final / 'report.txt'}")
    summary["final"] = {k: v for k, v in result.items() if k not in ("report", "lose_activations")}
    summary["author_transferable"] = (defect or {}).get("transferable")
    if result["stage"] == "replayed":
        proposal = json.loads((final / "candidate" / "proposal.json").read_text())
        bundle = {"name": proposal["candidate_variant"], "parent": "H0", "slots": {slot: [] for slot in SLOTS},
                  "plugin_sha256": {"candidate/patch.py": sha(final / "candidate" / "patch.py")},
                  "source_pair": pair_id, "flow": "author-review-refine", "last_session": last.name}
        bundle["slots"][proposal["target_module"]] = ["candidate/patch.py"]
        write_json(final / "bundle.json", bundle)
        summary["materialized"] = True
    write_json(directory / "summary.json", summary)
    return summary


def _json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def configure(root: Path, pair_id: str | None = None):
    os.environ["MSWEA_GLOBAL_CONFIG_DIR"] = str(root / (pair_id or "") / "global-config")
    os.environ["MSWEA_SILENT_STARTUP"] = "1"
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "true"
    for package, expected in (("mini-swe-agent", "2.4.6"), ("litellm", "1.105.1")):
        if version(package) != expected:
            raise ValueError(f"{package} must be pinned to {expected}")


def load_key(credentials: Path, key_env: str = "DEEPSEEK_API_KEY"):
    from dotenv import dotenv_values
    key = os.environ.get(key_env) or dotenv_values(credentials).get(key_env)
    if not key:
        raise ValueError(f"{key_env} is not configured")
    os.environ[key_env] = key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--prepare", nargs="+", metavar="PAIR", help="freeze a new batch root for these pairs")
    parser.add_argument("--pair", help="run one prepared pair (calls the frozen model API)")
    parser.add_argument("--batch", type=int, metavar="CONCURRENCY", help="run every prepared pair, each in a process")
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    parser.add_argument("--credentials", type=Path, default=Path(".env"))
    parser.add_argument("--selection", type=Path, default=SELECTION)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--baseline-settings", type=Path, help="run-settings.json from this baseline")
    parser.add_argument("--model-config", type=Path, help="explicit replacement model_config JSON to freeze")
    parser.add_argument("--key-env", default="DEEPSEEK_API_KEY", help="credential variable to freeze in the manifest")
    parser.add_argument("--exclude-replay-task", action="append", default=[],
                        help="explicitly omit a complete 0/3 task from replay; recorded in the manifest")
    args = parser.parse_args()
    if args.batch is not None and args.batch < 1:
        parser.error('--batch must be a positive concurrency')
    root = args.root.resolve()
    if args.prepare:
        # Preparing the inputs does not start the construction agent.
        print(json.dumps(prepare(root, args.prepare, selection=args.selection, archive=args.archive,
                                 image=args.image, baseline_settings=args.baseline_settings,
                                 model_config=args.model_config, key_env=args.key_env,
                                 exclude_replay_tasks=tuple(args.exclude_replay_task)), ensure_ascii=False, indent=2))
    if args.pair:
        configure(root, args.pair)
        manifest = json.loads((root / "manifest.json").read_text())
        load_key(args.credentials.resolve(), manifest.get("key_env", "DEEPSEEK_API_KEY"))
        try:
            print(json.dumps(run_pair(root, args.pair, args.image), ensure_ascii=False), flush=True)
        except Exception:
            (root / args.pair / "failure.txt").write_text(traceback.format_exc())
            raise
    if args.batch:
        pairs = json.loads((root / "manifest.json").read_text())["pairs"]
        pending = [p for p in pairs if not (root / p / 'summary.json').exists()]
        if pending:
            from transharness.preflight import check as preflight
            preflight(docker_image=args.image)
            manifest = json.loads((root / 'manifest.json').read_text())
            load_key(args.credentials.resolve(), manifest.get('key_env', 'DEEPSEEK_API_KEY'))
        running, failures = [], []
        while pending or running:
            while pending and len(running) < args.batch:
                pair_id = pending.pop(0)
                log = (root / f"{pair_id}.log").open("w")
                running.append((pair_id, log, subprocess.Popen(
                    [sys.executable, "-m", "transharness.evolution.session", "--root", str(root), "--pair", pair_id,
                     "--image", args.image, "--credentials", str(args.credentials.resolve())],
                    cwd=REPO, stdout=log, stderr=subprocess.STDOUT)))
            time.sleep(5)
            for item in [r for r in running if r[2].poll() is not None]:
                running.remove(item)
                item[1].close()
                if item[2].returncode:
                    failures.append(item[0])
                print(json.dumps({"pair": item[0], "returncode": item[2].returncode}), flush=True)
        write_json(root / "summary.json", [_json(root / p / "summary.json") or {"pair": p, "failed": True}
                                           for p in pairs])
        if failures:
            parser.exit(1, 'Construction workers failed: ' + ', '.join(failures) + '. Inspect their failure files before continuing.\n')


if __name__ == "__main__":
    main()
