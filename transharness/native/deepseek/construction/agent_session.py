"""Agent sessions that write a DSH patch from one win/lose pair.

Each pair follows the final `simple-review` flow through DSH (H0) sessions
run by Pier: an author writes a patch, then a reviewer checks its facts,
carry-over and harm to correct work. The reviewer fixes only wording and
returns substantive problems for one author rework, whose files are final
and unreviewed. A
session's container holds only its workspace: the pair's raw logs, the
trajectory parser, the rules and plugin API, and its out/ directory.  Pier
mounts only read-only inputs, so out/ and the check exchange live in the
trial's artifacts directory, the one writable bind mount, which the host reads
while the session runs.  The patchcheck command hands out/ to the fixed
checker on the host (`agent_check`), whose recorded runs never enter the
container.  The host checks the last session's files once more, records where
the patch acts, and materializes it.
"""
from __future__ import annotations

import inspect
import json
import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import support
from ..trial_runtime import trial_mounts
from transharness.native.deepseek.construction import propose, trajectory
from transharness.native.deepseek.construction.agent_check import Corpus, check, materialize_checked
from transharness.native.deepseek.construction.support import dump_json, load_json

FILES = Path(__file__).with_name("agent_files")
BASE_IMAGE = "python:3.12-slim"
ARTIFACTS = "/logs/artifacts"
SEED = "/opt/transharness-seed"
SETUP = (f"set -e; mkdir -p {ARTIFACTS}/out {ARTIFACTS}/check;"
         f" if [ ! -e {ARTIFACTS}/.seeded ]; then cp -a {SEED}/. {ARTIFACTS}/out/; touch {ARTIFACTS}/.seeded; fi;"
         f" chown -R agent:agent {ARTIFACTS}")
SESSION_SECONDS = 3 * 3600
MODE = "simple-review"
ROLES = ("simple", "simple_reviewer")
MAX_CHECKS = 5
REVIEW_OUTCOMES = ("pass", "text_fixed", "return")


@dataclass(frozen=True)
class Runtime:
    directory: Path
    checkout: Path
    node: Path
    sdk: Path
    model: str
    effort: str
    base_url: str
    session_image: str = BASE_IMAGE
    session_seconds: int = SESSION_SECONDS


def _write_tools(tools: Path) -> None:
    """traj and patchcheck, with the project's trajectory parser beside them, unchanged."""
    lib = tools / "lib" / "construction"
    lib.mkdir(parents=True)
    (lib / "__init__.py").write_text("", encoding="utf-8")
    shutil.copyfile(trajectory.__file__, lib / "trajectory.py")
    # trajectory.py imports only _redact_obj from transharness.native.deepseek.construction.support; these are its exact definitions.
    (lib / "support.py").write_text("import re\nfrom typing import Any\n\n\n" + inspect.getsource(support._redact) + "\n\n"
                                 + inspect.getsource(support._redact_obj), encoding="utf-8")
    for name in ("traj", "patchcheck"):
        shutil.copyfile(FILES / f"{name}.py", tools / name)
        (tools / name).chmod(0o755)


def _write_reference(reference: Path, *, author_role: str | None = None) -> None:
    (reference / "slots").mkdir(parents=True)
    if author_role is not None:
        (reference / "author.md").write_text((FILES / f"{author_role}.md").read_text(encoding="utf-8"),
                                             encoding="utf-8")
    (reference / "plugin.md").write_text(
        "# The plugin contract. Read it with your kind's file in slots/, which is 'its slot's events"
        f" below'.\n\n{propose.PLUGIN_CONTRACT}\n", encoding="utf-8")
    for slot, text in propose.DEFECT_PATCH_SLOTS.items():
        (reference / "slots" / f"{slot}.md").write_text(text + "\n", encoding="utf-8")


def _write_task(task: Path, *, name: str, instruction: str, image: str, seconds: int = SESSION_SECONDS) -> None:
    (task / "environment").mkdir(parents=True)
    (task / "tests").mkdir()
    uid, gid = os.getuid(), os.getgid()
    (task / "environment" / "Dockerfile").write_text(
        f"FROM {image}\n"
        f"RUN groupadd -g {gid} agent && useradd -m -u {uid} -g {gid} -s /bin/bash agent"
        " && mkdir -p /work && chown agent:agent /work"
        f" && ln -s {ARTIFACTS}/out /work/out && ln -s {ARTIFACTS}/check /work/.check\n"
        "WORKDIR /work\n", encoding="utf-8")
    (task / "tests" / "test.sh").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
    (task / "instruction.md").write_text(instruction, encoding="utf-8")
    (task / "task.toml").write_text(
        'schema_version = "1.3"\n'
        f'[task]\nname = "transharness/{name}"\n'
        f'[agent]\nnetwork_mode = "no-network"\ntimeout_sec = {float(seconds)}\nuser = "agent"\n'
        '[verifier]\ntimeout_sec = 60.0\n'
        '[environment]\nbuild_timeout_sec = 600.0\ncpus = 2\nmemory_mb = 4096\nstorage_mb = 10240\n'
        'workdir = "/work"\n'
        # Runs as root before the agent starts: out/ begins as the seed (empty for an author).
        f'[environment.healthcheck]\ncommand = "{SETUP}"\nretries = 1\ntimeout_sec = 120.0\n',
        encoding="utf-8")


def instruction(role: str) -> str:
    """A role's instruction; the rework role's is its author's instruction followed by rework.md."""
    if role == "rework":
        return (FILES / "simple.md").read_text(encoding="utf-8") + (FILES / "rework.md").read_text(encoding="utf-8")
    return (FILES / f"{role}.md").read_text(encoding="utf-8")


def prepare_session(session: Path, *, record: dict[str, Any], role: str, runtime: Runtime, author: Path | None = None,
                    author_role: str | None = None, text: str | None = None,
                    checks: str = "author-checks") -> None:
    """Lay out one session: its workspace, its Pier task, and its job config.  `text` replaces the role's
    instruction; `checks` names the directory of out/ that receives the previous session's check reports."""
    if session.exists():
        raise FileExistsError(session)
    work = session / "work"
    for side, key in (("win", "winner"), ("lose", "loser")):
        (work / "pair" / side).mkdir(parents=True)
        shutil.copyfile(trajectory_file(Path(record[key])), work / "pair" / side / "notifications.jsonl")
    steps = {side: len(trajectory.pack_dsh_events(trajectory.notification_events(
        work / "pair" / side / "notifications.jsonl"))["steps"]) for side in ("win", "lose")}
    dump_json(work / "pair" / "pair.json", {"win": "the run that passed the hidden evaluation",
                                            "lose": "the run that failed it",
                                            "win_steps": steps["win"], "lose_steps": steps["lose"]})
    _write_tools(work / "tools")
    _write_reference(work / "reference", author_role=author_role)
    seed = session / "seed"
    if author is None:
        seed.mkdir()
    else:
        shutil.copytree(author / "out", seed)
        reports = seed / checks
        reports.mkdir()
        for report in sorted((author / "check").glob("report-*.txt")):
            shutil.copyfile(report, reports / report.name)
    name = f"{session.parent.name}-{session.name}"
    _write_task(session / "tasks" / name, name=name, instruction=instruction(role) if text is None else text,
                image=runtime.session_image, seconds=runtime.session_seconds)
    mounts = [("bind", source, target, True)
              for source, target in trial_mounts(runtime.directory, runtime.checkout, runtime.node, runtime.sdk)]
    mounts += [("bind", work / "pair", "/work/pair", True), ("bind", work / "tools", "/work/tools", True),
              ("bind", work / "reference", "/work/reference", True), ("bind", seed, SEED, True)]
    dump_json(session / "config.json", {
        "job_name": name, "jobs_dir": str((session / "jobs").resolve()), "n_attempts": 1, "n_concurrent_trials": 1,
        "timeout_multiplier": 1.0, "retry": {"max_retries": 0}, "verifier": {"disable": True},
        "agents": [{"import_path": "transharness.native.deepseek.agent:TransHarnessDeepSeekAgent",
                    "model_name": runtime.model, "kwargs": {"reasoning_effort": runtime.effort,
                    "base_url": runtime.base_url, "bundle": "h0"}}],
        "datasets": [{"path": str((session / "tasks").resolve())}],
        "environment": {"type": "docker", "delete": True, "force_build": False,
                        "mounts": [{"type": t, "source": str(Path(s).resolve()), "target": d, "read_only": ro}
                                   for t, s, d, ro in mounts]}})


def trajectory_file(case: Path) -> Path:
    for path in (case / "agent" / "notifications.jsonl", case / "notifications.jsonl"):
        if path.is_file():
            return path
    raise FileNotFoundError(f"no notifications.jsonl under {case}")


class CheckServer:
    """Answers each session's patchcheck requests with the fixed checker, one check at a time."""

    def __init__(self, corpus: Corpus) -> None:
        self.corpus = corpus
        self.lock = threading.Lock()
        self.used: dict[Path, int] = {}

    def serve(self, session: Path, *, round_id: int, stop: threading.Event) -> None:
        answered: set[int] = set()
        self.used[session] = 0
        while not stop.is_set():
            artifacts = trial_artifacts(session)
            for request in sorted(artifacts.glob("check/request-*.json") if artifacts else []):
                n = int(request.stem.split("-")[1])
                if n in answered:
                    continue
                answered.add(n)
                self.answer(session, artifacts, n=n, round_id=round_id)
            stop.wait(2)

    def answer(self, session: Path, artifacts: Path, *, n: int, round_id: int) -> None:
        """A check counts against the session's budget once its files are complete enough to be judged."""
        exchange = artifacts / "check"
        if self.used[session] >= MAX_CHECKS:
            report = f"check {n} refused: this session's {MAX_CHECKS} checks are used up.\n"
        else:
            with self.lock:
                try:
                    result = check(self.corpus, round_id=round_id, out=artifacts / "out",
                                   work=session / "checks" / f"check-{n}", show_success_steps=False)
                    if result["stage"] not in ("incomplete", "no_transferable_defect"):
                        self.used[session] += 1
                    report = (f"check {n} (counted checks used: {self.used[session]} of {MAX_CHECKS})\n"
                              + result["report"])
                except Exception as exc:  # noqa: BLE001 - a checker crash is reported, not hidden
                    report = f"check {n}: the checker failed: {type(exc).__name__}: {exc}\n"
                    (session / "checks").mkdir(exist_ok=True)
                    (session / "checks" / f"check-{n}.error.txt").write_text(report, encoding="utf-8")
        temporary = exchange / f".report-{n}.tmp"
        temporary.write_text(report, encoding="utf-8")
        temporary.rename(exchange / f"report-{n}.txt")


def run_session(session: Path, *, server: CheckServer | None, round_id: int, role: str) -> dict[str, Any]:
    """Run one prepared session under Pier and summarize what the agent did."""
    from transharness.evaluation.pier_mounts import ensure_trial_logs

    config_path = session / "config.json"
    config = load_json(config_path)
    mounts = config["environment"]["mounts"]
    original = len(mounts)
    ensure_trial_logs(mounts)
    if len(mounts) != original:
        # Preserve the frozen configuration for verification during independent selection.
        config_path = session / "job-config.json"
        dump_json(config_path, config)
    stop = threading.Event()
    serving = None
    if server is not None:
        serving = threading.Thread(target=server.serve, args=(session,),
                                   kwargs={"round_id": round_id, "stop": stop}, daemon=True)
        serving.start()
    started = time.time()
    try:
        with (session / "pier.log").open("x") as log:
            proc = subprocess.run(["pier", "run", "-c", str(config_path), "--yes"],
                                  stdout=log, stderr=subprocess.STDOUT, check=False)
    finally:
        if serving is not None:
            stop.set()
            serving.join()
    # The session's final out/ and check exchange, kept beside its workspace.
    artifacts = trial_artifacts(session)
    for name in ("out", "check"):
        if artifacts is not None and (artifacts / name).is_dir():
            shutil.copytree(artifacts / name, session / name)
        else:
            (session / name).mkdir()
    summary = {"role": role, "round": round_id, "pier_returncode": proc.returncode,
               "seconds": round(time.time() - started), **_agent_outcome(session)}
    dump_json(session / "session.json", summary)
    return summary


def _trial(session: Path) -> Path | None:
    trials = [p for p in (session / "jobs").glob("*/*") if (p / "agent").is_dir()]
    return trials[0] if trials else None


def trial_artifacts(session: Path) -> Path | None:
    trial = _trial(session)
    return trial / "artifacts" if trial is not None and (trial / "artifacts").is_dir() else None


def _agent_outcome(session: Path) -> dict[str, Any]:
    trial = _trial(session)
    if trial is None:
        return {"trial": None}
    outcome: dict[str, Any] = {"trial": str(trial)}
    trajectory_path = trial / "agent" / "trajectory.json"
    if trajectory_path.is_file():
        traj = load_json(trajectory_path)
        outcome.update(finish_reason=(traj.get("extra") or {}).get("finish_reason"),
                       failure=(traj.get("extra") or {}).get("failure"),
                       agent_steps=sum(1 for s in traj.get("steps") or [] if s.get("source") == "agent"),
                       tokens=traj.get("final_metrics"))
    result_path = trial / "result.json"
    if result_path.is_file():
        outcome["exception"] = load_json(result_path).get("exception_info")
    outcome["checks"] = len(list((session / "check").glob("report-*.txt")))
    return outcome


def review_outcome(out: Path) -> str:
    """The reviewer's outcome from its review.json, or why it cannot be read; never guessed from review.md."""
    path = out / "review.json"
    if not path.is_file():
        return "unreadable: no review.json"
    try:
        outcome = json.loads(path.read_text(encoding="utf-8")).get("outcome")
    except (json.JSONDecodeError, AttributeError) as exc:
        return f"unreadable: {exc}"
    return outcome if outcome in REVIEW_OUTCOMES else f"unreadable: outcome {outcome!r}"


def run_pair(root: Path, *, round_id: int, server: CheckServer, runtime: Runtime) -> dict[str, Any]:
    """Author, reviewer, and one rework on return, followed by the host's final check."""
    base = root / f"r{round_id}"
    record = server.corpus.pair(round_id)
    summary: dict[str, Any] = {"round": round_id, "task": record["task"]}
    sessions: dict[str, Path] = {}
    previous: str | None = None
    for role in ROLES:
        session = base / role
        prepare_session(session, record=record, role=role, author=sessions.get(previous) if previous else None,
                        author_role=previous, runtime=runtime)
        summary[role] = run_session(session, server=server, round_id=round_id, role=role)
        if summary[role].get("pier_returncode") or summary[role].get("finish_reason") != "completed":
            raise RuntimeError(f"{role} did not complete for pair {round_id}; inspect {session / 'pier.log'}")
        sessions[role] = session
        previous = role
    summary["review_outcome"] = review_outcome(sessions[ROLES[-1]] / "out")
    if summary["review_outcome"] == "return":
        session = base / "rework"
        prepare_session(session, record=record, role="rework", author=sessions[ROLES[-1]],
                        checks="reviewer-checks", runtime=runtime)
        summary["rework"] = run_session(session, server=server, round_id=round_id, role="rework")
        if summary["rework"].get("pier_returncode") or summary["rework"].get("finish_reason") != "completed":
            raise RuntimeError(f"Rework did not complete for pair {round_id}")
        sessions["rework"] = session
    last = list(sessions.values())[-1]
    final = base / "final"
    # The host records replay activations after the proposal sessions have finished.
    result = check(server.corpus, round_id=round_id, out=last / "out",
                   work=final / "check", show_success_steps=True)
    summary["final"] = {k: v for k, v in result.items() if k not in ("checked", "report")}
    if result["stage"] == "replayed":
        record_ = materialize_checked(result, final / "source")
        summary["final"]["materialized_sha256"] = record_["materialized_sha256"]
    (final / "report.txt").write_text(result["report"], encoding="utf-8")
    shutil.copytree(last / "out", final / "out", ignore=shutil.ignore_patterns("author-checks", "reviewer-checks"))
    dump_json(base / "summary.json", summary)
    return summary


def run(root: Path, *, rounds: list[int], concurrency: int,
        corpus: Corpus, runtime: Runtime) -> list[dict[str, Any]]:
    root.mkdir(parents=True, exist_ok=True)
    server = CheckServer(corpus)
    dump_json(root / "run.json", {"mode": MODE, "rounds": rounds, "concurrency": concurrency,
                                  "base_image": runtime.session_image, "session_seconds": runtime.session_seconds,
                                  "roles": ROLES, "max_checks": MAX_CHECKS, "rework": "simple",
                                  "instructions": {r: instruction(r) for r in (*ROLES, "rework")}})
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(lambda r: _guarded(root, r, server, runtime), rounds))
    dump_json(root / "summary.json", results)
    return results


def _guarded(root: Path, round_id: int, server: CheckServer, runtime: Runtime) -> dict[str, Any]:
    try:
        return run_pair(root, round_id=round_id, server=server, runtime=runtime)
    except Exception as exc:  # noqa: BLE001 - one pair's failure must not stop the others
        failure = {"round": round_id, "error": f"{type(exc).__name__}: {exc}"}
        dump_json(root / f"r{round_id}" / "error.json", failure)
        return failure
