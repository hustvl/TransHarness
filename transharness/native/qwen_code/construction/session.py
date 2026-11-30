"""Frozen Qwen Code prepare -> author -> simple review -> one rework -> materialize."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid

from .common import (
    REPO,
    PACKAGE,
    HARNESS,
    ARCHIVE,
    DEFAULT_IMAGE,
    CANDIDATE_FILES,
    SESSION_SECONDS,
    SLOTS,
    code_hashes,
    freeze_code,
    verify_frozen,
    sha,
    write_json,
    docker,
    mount,
    snapshot,
)
from .archive import pairing, truncation_inventory
from .proxy import Proxy
from transharness.native.qwen_code.runtime.runtime import DEFAULT_ROOT, COMMIT
from transharness.native.qwen_code.runtime.settings import settings
from transharness.native.qwen_code.runtime.trajectory import read, steps
from transharness.native.qwen_code.runtime.atif import convert_stream

MAX_CHECKS = 5
VARIANT = "evidence-grounded"


def prepare(
    root, pair_ids=None, archive=ARCHIVE, image=DEFAULT_IMAGE, runtime=DEFAULT_ROOT
):
    if root.exists():
        raise FileExistsError(root)
    attempts, pairs, chosen, unsolved = pairing(archive)
    if pair_ids is not None and pair_ids != chosen:
        raise ValueError(
            "prepare must freeze the deterministic first pair of each task"
        )
    root.mkdir(parents=True)
    freeze_code(root)
    inventory = truncation_inventory(archive)
    inventory.pop("calls")
    mixed = {p["task"] for p in pairs}
    required = {
        r["case"]
        for t, rows in attempts.items()
        if t in mixed or t in unsolved
        for r in rows
    }
    inputs = {}
    configs = set()
    for trial in sorted(required):
        destination = root / "corpus" / trial
        destination.mkdir(parents=True)
        for name in ("trajectory.json", "run-settings.json"):
            shutil.copyfile(archive / trial / "agent" / name, destination / name)
            inputs[str((destination / name).relative_to(root))] = sha(
                destination / name
            )
        steps(read(destination / "trajectory.json"))
        cfg = json.loads((destination / "run-settings.json").read_text())
        cfg.pop("source_run", None)
        configs.add(json.dumps(cfg, sort_keys=True))
    if not required or len(configs) != 1:
        raise ValueError("expected nonempty trajectories and one baseline")
    baseline = json.loads(configs.pop())
    write_json(root / "baseline-settings.json", baseline)
    inputs["baseline-settings.json"] = sha(root / "baseline-settings.json")
    forbidden = set()
    for t in mixed:
        m = re.fullmatch(r"instance_(.+?)__(.+?)-[0-9a-f]{40}(?:-.*)?", t)
        if not m:
            raise ValueError(f"unknown repository boundary: {t}")
        forbidden.update((f"{m[1]}/{m[2]}", m[2]))
    for pair in [p for p in pairs if p["pair_id"] in chosen]:
        directory = root / pair["pair_id"]
        pairdir = directory / "pair"
        counts = {}
        for side, key in [("win", "winner"), ("lose", "loser")]:
            target = pairdir / side
            target.mkdir(parents=True)
            for name in ("trajectory.json", "run-settings.json"):
                shutil.copyfile(root / "corpus" / pair[key] / name, target / name)
            counts[side] = len(steps(read(target / "trajectory.json")))
        write_json(pairdir / "pair.json", {"task": pair["task"], "tool_steps": counts})
        write_json(directory / "pair-record.json", pair)
        corpus = {
            "own": {
                side: "/corpus/" + pair[key] + "/trajectory.json"
                for side, key in [("win", "winner"), ("lose", "loser")]
            },
            "other_pairs": [
                {
                    **p,
                    "winner": "/corpus/" + p["winner"] + "/trajectory.json",
                    "loser": "/corpus/" + p["loser"] + "/trajectory.json",
                }
                for p in pairs
                if p["task"] != pair["task"]
            ],
            "unsolved": [
                "/corpus/" + r["case"] + "/trajectory.json"
                for t in unsolved
                for r in sorted(attempts[t], key=lambda r: r["case"])
            ],
            "forbidden": sorted(forbidden),
            "archive_truncation": inventory,
            "replay_kind": "historical canonical, final model-visible text; no hook journal",
        }
        write_json(directory / "checker-corpus.json", corpus)
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                inputs[str(path.relative_to(root))] = sha(path)
    manifest = {
        "variant": VARIANT,
        "flow": "dsh-simple-review",
        "agent": "Qwen Code 0.26.5",
        "model": "qwen3.8-flash",
        "pairs": chosen,
        "endpoint": baseline["settings"]["modelProviders"]["openai"][0]["baseUrl"],
        "runtime": str(runtime.resolve()),
        "runtime_manifest_sha256": sha(runtime / "manifest.json"),
        "image": image,
        "pairing": "label_tasks; first pair per task",
        "replay": {
            "mixed_tasks": len(mixed),
            "all_pairs": len(pairs),
            "mixed_trajectories": sum(len(attempts[t]) for t in mixed),
            "unsolved_tasks": len(unsolved),
            "unsolved_trajectories": sum(len(attempts[t]) for t in unsolved),
            "unique_trajectories": len(required),
        },
        "code_sha256": code_hashes(),
        "input_sha256": inputs,
        "key_env": "QWEN_API_KEY",
        "session_seconds": SESSION_SECONDS,
    }
    write_json(root / "manifest.json", manifest)
    write_json(root / "pairs.json", pairs)
    return manifest


def write_tools(tools, checker=True):
    for package, names in [
        ("runtime", ["trajectory.py"]),
        ("construction", ["traj.py", "patchcheck.py"]),
    ]:
        dest = tools / "lib/transharness/native/qwen_code" / package
        dest.mkdir(parents=True)
        (dest / "__init__.py").write_text("")
        for name in names:
            shutil.copyfile(PACKAGE.parent / package / name, dest / name)
    for parent in (tools / "lib/transharness", tools / "lib/transharness/native", tools / "lib/transharness/native/qwen_code"):
        (parent / "__init__.py").write_text("")
    for name in ["traj", "patchcheck"] if checker else ["traj"]:
        path = tools / name
        path.write_text(
            (
                "#!/bin/sh\nexport PYTHONPATH=/work/tools/lib "
                "PYTHONDONTWRITEBYTECODE=1\nexec python3 -m "
                "transharness.native.qwen_code.construction."
            )
            + name
            + ' "$@"\n'
        )
        path.chmod(0o755)

    if checker:
        library = tools / "lib/qwen-evo"
        library.mkdir(parents=True)
        for name in ("api.mjs", "host.mjs", "gate.mjs"):
            shutil.copyfile(HARNESS / name, library / name)
        shutil.copyfile(PACKAGE / "tryplugin.mjs", tools / "tryplugin.mjs")
        command = tools / "tryplugin"
        command.write_text(
            (
                "#!/bin/sh\nexport QWENCODE_RUNTIME=/opt/qwen\nexec "
                '/opt/qwen/bin/node /work/tools/tryplugin.mjs "$@"\n'
            )
        )
        command.chmod(0o755)


def write_reference(target, baseline, runtime, reviewer=False):
    shutil.copytree(PACKAGE / "reference", target)
    shutil.copyfile(HARNESS / "api.mjs", target / "api.mjs")
    shutil.copytree(
        runtime / "upstream" / f"qwen-code-{COMMIT}",
        target / "qwen-code",
        ignore=shutil.ignore_patterns(".git"),
    )
    write_json(target / "settings.json", baseline["settings"])
    write_json(target / "cli_args.json", baseline["cli_args"])
    if reviewer:
        shutil.copyfile(PACKAGE / "prompts/author.md", target / "author.md")


def isolated_check(root, directory, candidate, image=DEFAULT_IMAGE):
    result = docker(
        [
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--pids-limit",
            "128",
            "--memory",
            "2g",
            "--cpus",
            "2",
            "--tmpfs",
            "/tmp:rw,nosuid,size=256m",
            *mount(root / "code", "/opt/code"),
            *mount(Path(verify_frozen(root)["runtime"]), "/opt/qwen"),
            *mount(root / "corpus", "/corpus"),
            *mount(directory / "checker-corpus.json", "/checker-corpus.json"),
            *mount(candidate, "/candidate"),
            "-e",
            "PYTHONPATH=/opt/code",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-e",
            "QWENCODE_RUNTIME=/opt/qwen",
            "-e",
            "HOME=/tmp",
            image,
            "python3",
            "-m",
            "transharness.native.qwen_code.construction.check",
            "--out",
            "/candidate",
            "--corpus",
            "/checker-corpus.json",
        ],
        capture_output=True,
        text=True,
        timeout=1800,
    )
    if result.returncode:
        raise RuntimeError(
            f"checker failed ({result.returncode}): {result.stderr[-5000:]}"
        )
    return json.loads(result.stdout)


class Checks:
    def __init__(self, root, directory, phase, image):
        self.root = root
        self.directory = directory
        self.phase = phase
        self.image = image
        self.used = 0
        self.error = None
        self.seen = set()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def loop(self):
        try:
            while not self.stop.wait(0.2):
                for request in sorted(
                    (self.phase / "exchange").glob("*.request.json"),
                    key=lambda p: p.stat().st_mtime_ns,
                ):
                    if request.name in self.seen:
                        continue
                    self.seen.add(request.name)
                    identity = request.name.removesuffix(".request.json")
                    if not re.fullmatch("[a-f0-9]{32}", identity):
                        raise ValueError("invalid check request ID")
                    dest = self.phase / "checks" / identity
                    snapshot(self.phase / "out", dest / "candidate")
                    result = (
                        isolated_check(
                            self.root, self.directory, dest / "candidate", self.image
                        )
                        if self.used < MAX_CHECKS
                        else {
                            "stage": "limit",
                            "problems": ["maximum 5 counted checks reached"],
                            "report": "check limit reached\n",
                        }
                    )
                    if result["stage"] not in (
                        "incomplete",
                        "no_transferable_defect",
                        "limit",
                    ):
                        self.used += 1
                    write_json(dest / "check.json", result)
                    (dest / "report.txt").write_text(result["report"])
                    write_json(
                        self.phase / "exchange" / f"{identity}.response.json",
                        {"report": result["report"], "checks_counted": self.used},
                    )
        except Exception:
            self.error = traceback.format_exc()


@contextmanager
def session_network(phase, image, endpoint, key):
    name = "qwen-evo-" + uuid.uuid4().hex[:12]
    relay = name + "-proxy"
    with Proxy(endpoint, key, phase / "proxy.jsonl") as proxy:
        created = False
        container = False
        try:
            docker(
                [
                    "network",
                    "create",
                    "--internal",
                    "-o",
                    "com.docker.network.bridge.gateway_mode_ipv4=isolated",
                    name,
                ],
                check=True,
                capture_output=True,
            )
            created = True
            docker(
                [
                    "create",
                    "--name",
                    relay,
                    "--network",
                    "bridge",
                    "--add-host",
                    "host.docker.internal:host-gateway",
                    "--read-only",
                    "--cap-drop",
                    "ALL",
                    "--security-opt",
                    "no-new-privileges",
                    "--user",
                    f"{os.getuid()}:{os.getgid()}",
                    "--pids-limit",
                    "64",
                    "--memory",
                    "256m",
                    "--cpus",
                    "1",
                    "--tmpfs",
                    "/tmp:rw,size=16m",
                    *mount(PACKAGE / "proxy.py", "/proxy.py"),
                    image,
                    "python3",
                    "/proxy.py",
                    "--endpoint",
                    f"http://host.docker.internal:{proxy.port}/v1",
                    "--log",
                    "/tmp/proxy.jsonl",
                ],
                check=True,
                capture_output=True,
            )
            container = True
            docker(
                ["network", "connect", "--alias", "model-proxy", name, relay],
                check=True,
                capture_output=True,
            )
            docker(["start", relay], check=True, capture_output=True)
            # Check listener readiness inside the relay.
            probe = (
                "import socket,time\nfor i in range(100):\n try:\n  "
                "socket.create_connection(('127.0.0.1',8080),.1).close();break\n "
                "except OSError:time.sleep(.05)\nelse:raise RuntimeError('proxy "
                "did not listen')"
            )
            docker(
                ["exec", relay, "python3", "-c", probe], check=True, capture_output=True
            )
            write_json(
                phase / "network.json",
                {
                    "network": name,
                    "internal": True,
                    "gateway_mode": "isolated",
                    "proxy_only": "model-proxy:8080",
                    "key_in_container": False,
                },
            )
            yield name, proxy
        finally:
            if container:
                docker(["rm", "-f", relay], capture_output=True)
            if created:
                docker(["network", "rm", name], capture_output=True)


def run_phase(
    root,
    directory,
    role,
    baseline,
    image=DEFAULT_IMAGE,
    previous=None,
    checks_name="author-checks",
    *,
    endpoint=None,
    key=None,
    candidate=None,
):
    manifest = verify_frozen(root)
    runtime = Path(manifest["runtime"])
    if sha(runtime / "manifest.json") != manifest["runtime_manifest_sha256"]:
        raise ValueError("runtime manifest changed")
    phase = directory / role
    phase.mkdir()
    (phase / "out").mkdir()
    (phase / "exchange").mkdir()
    (phase / "qwen-home").mkdir()
    if previous:
        snapshot(previous / "out", phase / "out-copy")
        shutil.copytree(phase / "out-copy", phase / "out", dirs_exist_ok=True)
        reports = phase / "checks-copy"
        reports.mkdir()
        for report in sorted((previous / "checks").glob("*/report.txt")):
            shutil.copyfile(report, reports / f"{report.parent.name}.txt")
    write_tools(phase / "tools", checker=role != "selector")
    write_reference(phase / "reference", baseline, runtime, reviewer=role == "reviewer")
    prompt = (
        PACKAGE / "prompts" / ("author.md" if role == "rework" else role + ".md")
    ).read_text()
    if role == "rework":
        prompt += "\n" + (PACKAGE / "prompts/rework.md").read_text()
    (phase / "task.md").write_text(prompt)
    endpoint = endpoint or manifest["endpoint"]
    key = key or os.environ.get("OPENAI_API_KEY")
    if not key:
        raise ValueError("model credential required in host proxy")
    checker = Checks(root, directory, phase, image)
    started = time.monotonic()
    result = None
    exit_status = "finished"
    reason = None
    try:
        with session_network(phase, image, endpoint, key) as (network, proxy):
            config = settings(baseline, endpoint="http://model-proxy:8080/v1")
            write_json(phase / "qwen-home/settings.json", config)
            arguments = [
                "run",
                "--rm",
                "--name",
                "qwen-session-" + uuid.uuid4().hex[:12],
                "--network",
                network,
                "--dns",
                "127.0.0.1",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "--pids-limit",
                "256",
                "--memory",
                "4g",
                "--cpus",
                "2",
                "--tmpfs",
                f"/work:rw,uid={os.getuid()},gid={os.getgid()},mode=755,size=512m",
                "--tmpfs",
                "/tmp:rw,nosuid,size=256m",
                "-w",
                "/work",
                *mount(runtime, "/opt/qwen"),
                *mount(directory / "pair", "/work/pair"),
                *mount(phase / "tools", "/work/tools"),
                *mount(phase / "reference", "/work/reference"),
                *mount(phase / "out", "/work/out", True),
                *mount(phase / "exchange", "/work/.check", True),
                *mount(phase / "qwen-home", "/qwen-home", True),
                "-e",
                "HOME=/tmp",
                "-e",
                "QWEN_HOME=/qwen-home",
                "-e",
                "OPENAI_API_KEY=proxy-placeholder",
                "-e",
                (
                    "PATH=/work/tools:/opt/qwen/bin:/usr/local/sbin:/usr/lo"
                    "cal/bin:/usr/sbin:/usr/bin:/sbin:/bin"
                ),
            ]
            if previous:
                arguments += mount(phase / "checks-copy", "/work/out/" + checks_name)
            if candidate:
                arguments += mount(candidate, "/work/candidate")
            arguments += [
                image,
                "/opt/qwen/bin/qwen",
                *baseline["cli_args"],
                f"--prompt={prompt}",
            ]
            write_json(phase / "command.json", arguments)
            checker.thread.start()
            with (
                (phase / "stream.jsonl").open("w") as stdout,
                (phase / "stderr.txt").open("w") as stderr,
            ):
                try:
                    result = docker(
                        arguments, stdout=stdout, stderr=stderr, timeout=SESSION_SECONDS
                    )
                    if result.returncode:
                        exit_status = "error"
                        reason = f"qwen CLI exited with code {result.returncode}"
                except subprocess.TimeoutExpired:
                    exit_status = "timeout"
                    reason = f"qwen CLI exceeded {SESSION_SECONDS} seconds"
                finally:
                    docker(
                        ["rm", "-f", arguments[arguments.index("--name") + 1]],
                        capture_output=True,
                    )
            calls = proxy.calls
            usages = proxy.usages
            transport_errors = proxy.transport_errors
    finally:
        checker.stop.set()
        if checker.thread.ident:
            checker.thread.join(timeout=1850)
    if checker.error:
        raise RuntimeError(checker.error)
    if checker.thread.is_alive():
        raise RuntimeError("checker did not stop")
    chats = list((phase / "qwen-home/projects").glob("*/chats/*.jsonl"))
    if len(chats) > 1:
        raise ValueError(f"expected at most one native chat, got {len(chats)}")
    if chats:
        shutil.copyfile(chats[0], phase / "native-chat.jsonl")
        trajectory = convert_stream(phase / "stream.jsonl", phase / "native-chat.jsonl")
        write_json(phase / "trajectory.json", trajectory)
    summary = {
        "role": role,
        "exit_status": exit_status,
        "reason": reason,
        "exit_code": result.returncode if result else None,
        "model_calls": calls,
        "usage": usages,
        "elapsed_seconds": round(time.monotonic() - started, 1),
        "checks_counted": checker.used,
        "check_requests": len(checker.seen),
        "checker_error": checker.error,
        "hooks": False,
        "native_chat": bool(chats),
        "transport_errors": transport_errors,
    }
    write_json(phase / "summary.json", summary)
    if transport_errors:
        raise RuntimeError(f"model proxy could not connect: {transport_errors}")
    if result is not None and result.returncode in (125, 126, 127):
        raise RuntimeError(f"Docker could not start qwen: exit {result.returncode}")
    return summary


def review_outcome(out):
    try:
        outcome = json.loads((out / "review.json").read_text()).get("outcome")
    except (OSError, ValueError, AttributeError) as exc:
        return f"unreadable: {exc}"
    return (
        outcome
        if outcome in ("pass", "text_fixed", "return")
        else f"unreadable: outcome {outcome!r}"
    )


def run_pair(root, pair_id, image=DEFAULT_IMAGE, *, phase_runner=run_phase):
    verify_frozen(root)
    directory = root / pair_id
    baseline = json.loads((root / "baseline-settings.json").read_text())
    summary = {
        "pair": pair_id,
        "task": json.loads((directory / "pair-record.json").read_text())["task"],
        "materialized": False,
    }
    summary["author"] = phase_runner(root, directory, "author", baseline, image)
    last = directory / "author"
    try:
        defect = json.loads((last / "out/defect.json").read_text())
    except (OSError, ValueError):
        defect = None
    summary["reviewer"] = phase_runner(
        root, directory, "reviewer", baseline, image, previous=last
    )
    last = directory / "reviewer"
    outcome = summary["review_outcome"] = review_outcome(last / "out")
    if outcome == "return":
        summary["rework"] = phase_runner(
            root,
            directory,
            "rework",
            baseline,
            image,
            previous=last,
            checks_name="reviewer-checks",
        )
        last = directory / "rework"
    final = directory / "final"
    snapshot(last / "out", final / "candidate")
    result = isolated_check(root, directory, final / "candidate", image)
    write_json(final / "check.json", result)
    (final / "report.txt").write_text(result["report"])
    summary["final"] = {
        k: v for k, v in result.items() if k not in ("report", "lose_activations")
    }
    summary["author_transferable"] = (
        defect.get("transferable") if isinstance(defect, dict) else None
    )
    if outcome not in ("pass", "text_fixed", "return"):
        summary["protocol_error"] = outcome
    elif result["stage"] == "replayed":
        proposal = json.loads((final / "candidate/proposal.json").read_text())
        intervention = (final / "candidate/intervention.txt").read_text().strip()
        write_json(
            final / "bundle.json",
            {
                "name": proposal["candidate_variant"],
                "parent": "H0",
                "source_pair": pair_id,
                "last_session": last.name,
                "plugins": [
                    {
                        "path": "candidate/patch.mjs",
                        "name": proposal["candidate_variant"],
                        "slot": proposal["target_module"],
                        "intervention": intervention,
                    }
                ],
                "plugin_sha256": {
                    "candidate/patch.mjs": sha(final / "candidate/patch.mjs")
                },
            },
        )
        summary["materialized"] = True
    write_json(directory / "summary.json", summary)
    return summary


def load_key(path):
    from dotenv import dotenv_values

    key = os.environ.get("QWEN_API_KEY") or dotenv_values(path).get("QWEN_API_KEY")
    if not key:
        raise ValueError("QWEN_API_KEY is not configured")
    os.environ["OPENAI_API_KEY"] = key


def batch(root, pairs, n, module, credentials, image):
    if n < 1:
        raise ValueError("concurrency must be positive")
    pending = list(pairs)
    running = []
    failed = []
    while pending or running:
        while pending and len(running) < n:
            pair = pending.pop(0)
            log = (root / (pair + ".log")).open("w")
            running.append(
                (
                    pair,
                    log,
                    subprocess.Popen(
                        [
                            sys.executable,
                            "-m",
                            module,
                            "--root",
                            str(root),
                            "--pair",
                            pair,
                            "--image",
                            image,
                            "--credentials",
                            str(credentials),
                        ],
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        cwd=root / "code",
                    ),
                )
            )
        time.sleep(0.2)
        for item in [r for r in running if r[2].poll() is not None]:
            running.remove(item)
            item[1].close()
            if item[2].returncode:
                failed.append(item[0])
    write_json(root / "batch-status.json", {"failed": failed, "pairs": pairs})
    if failed:
        raise RuntimeError(f"failed pairs: {failed}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--prepare", action="store_true")
    p.add_argument("--pair")
    p.add_argument("--batch", type=int)
    p.add_argument("--archive", type=Path, default=ARCHIVE)
    p.add_argument("--image", default=DEFAULT_IMAGE)
    p.add_argument("--runtime", type=Path, default=DEFAULT_ROOT)
    p.add_argument(
        "--credentials", type=Path, default=Path(".env")
    )
    a = p.parse_args()
    root = a.root.resolve()
    if a.prepare:
        print(
            json.dumps(
                prepare(
                    root,
                    archive=a.archive.resolve(),
                    image=a.image,
                    runtime=a.runtime.resolve(),
                ),
                ensure_ascii=False,
            )
        )
    if (a.pair or a.batch) and PACKAGE.resolve() != (
        root / "code/transharness/native/qwen_code/construction"
    ).resolve():
        arguments = list(sys.argv[1:])
        arguments[arguments.index("--root") + 1] = str(root)
        if "--credentials" in arguments:
            arguments[arguments.index("--credentials") + 1] = str(
                a.credentials.resolve()
            )
        else:
            arguments += ["--credentials", str(a.credentials.resolve())]
        subprocess.run(
            [sys.executable, "-m", "transharness.native.qwen_code.construction.session", *arguments],
            cwd=root / "code",
            check=True,
        )
        return
    if a.pair:
        load_key(a.credentials)
        try:
            print(json.dumps(run_pair(root, a.pair, a.image), ensure_ascii=False))
        except Exception:
            (root / a.pair / "failure.txt").write_text(traceback.format_exc())
            raise
    if a.batch:
        m = verify_frozen(root)
        batch(
            root,
            m["pairs"],
            a.batch,
            "transharness.native.qwen_code.construction.session",
            a.credentials.resolve(),
            a.image,
        )
        write_json(
            root / "summary.json",
            [
                json.loads((root / pair / "summary.json").read_text())
                for pair in m["pairs"]
            ],
        )


if __name__ == "__main__":
    main()
