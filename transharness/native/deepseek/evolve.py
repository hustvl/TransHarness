"""Run the native DeepSeek Harness author, checker, and selector."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlparse

from transharness.runtime.support import sha, write_json
from .construction import agent_session, selection
from .construction.agent_check import Corpus
from .trial_runtime import prepare


def export_bundle(source, output, name):
    original = json.loads((source / "bundle.json").read_text())
    modules = original["bundle"]["modules"]
    output.mkdir()
    runtime = output / "runtime"
    shutil.copytree(source / "runtime", runtime)
    shutil.copyfile(source / "runtime.patch.yml", runtime / "runtime.patch.yml")
    for slot, members in modules.items():
        for member in members:
            shutil.copyfile(source / "modules" / slot / (member + ".ts"),
                            runtime / ("transharness-policy-" + member + ".ts"))
    files = {p.relative_to(output).as_posix(): sha(p) for p in sorted(output.rglob("*")) if p.is_file()}
    write_json(output / "bundle.json", {"name": name, "harness": "deepseek-harness",
                                        "modules": modules, "files": files})


def evolve(args):
    if not args.config:
        raise ValueError("--config is required for native DeepSeek Harness evolution")
    config = json.loads(args.config.read_text(encoding="utf-8"))
    archive, root = args.archive.resolve(strict=True), args.output.resolve()
    if root.exists():
        raise FileExistsError(root)
    endpoint = config.get("base_url", "https://api.deepseek.com")
    url = urlparse(endpoint)
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("Use a provider endpoint without credentials in the URL")
    task_manifest = Path(config["task_manifest"]).resolve(strict=True)
    lock = json.loads(task_manifest.read_text(encoding="utf-8"))
    corpus = Corpus(archive, task_manifest)
    known = {row["name"] for row in lock["tasks"]}
    if not set(corpus.attempts) <= known:
        raise ValueError("The archive contains tasks not listed in the evolution set")
    pairs = corpus.labels["pairs"]
    ids = {f"pair-{i:04d}": i for i in range(1, len(pairs) + 1)}
    chosen = {}
    for pair_id, row in zip(ids, pairs):
        chosen.setdefault(row["task"], pair_id)
    names = args.pair or list(chosen.values())
    if not names or len(names) != len(set(names)) or not set(names) <= ids.keys():
        raise ValueError("Choose distinct pairs with both a successful and unsuccessful source run")
    rounds = [ids[name] for name in names]
    if args.run:
        from transharness.evolution.session import load_key

        if not shutil.which("pier"):
            raise ValueError("Install Pier before running DeepSeek Harness construction")
        subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True,
                       check=True, timeout=15)
        load_key(args.credentials.resolve(), args.key_env)
        os.environ["DEEPSEEK_API_KEY"] = os.environ[args.key_env]
    model, effort = args.model or config["model"], config["effort"]
    if effort not in {"low", "high", "max"}:
        raise ValueError("Unsupported DeepSeek Harness reasoning effort")
    checkout, node, sdk = prepare(config["checkout"], config.get("node", "node"), config["sdk"], root / "runtime")
    image = config.get("session_image", agent_session.BASE_IMAGE)
    if not isinstance(image, str) or not re.fullmatch(r"[a-zA-Z0-9._/:@-]+", image):
        raise ValueError("session_image must be a valid Docker image reference")
    seconds = config.get("session_timeout_seconds", agent_session.SESSION_SECONDS)
    if type(seconds) is not int or not 0 < seconds <= agent_session.SESSION_SECONDS:
        raise ValueError(f"session_timeout_seconds must be between 1 and {agent_session.SESSION_SECONDS}")
    runtime = agent_session.Runtime(root / "runtime", checkout, node, sdk, model, effort, endpoint, image, seconds)
    write_json(root / "pairs.json", dict(zip(ids, pairs)))
    write_json(root / "run-plan.json", {"harness": args.harness, "model": runtime.model,
                                       "effort": runtime.effort, "pairs": names,
                                       "checkout": str(checkout), "archive": str(archive)})
    if not args.run:
        return {"prepared": len(rounds), "model_calls": 0, "plan": str(root / "run-plan.json")}
    os.environ["TRANSHARNESS_DSH_CHECKOUT"] = str(checkout)
    os.environ["TRANSHARNESS_DSH_NODE"] = str(node)
    os.environ["PATH"] = str(node.parent) + os.pathsep + os.environ["PATH"]
    construction = root / "construction"
    results = agent_session.run(construction, rounds=rounds, concurrency=args.concurrency,
                                corpus=corpus, runtime=runtime)
    if any(row.get("error") for row in results):
        raise RuntimeError(f"Some proposal sessions failed; see {construction / 'summary.json'}")
    reviews = root / "selection"
    manifest = selection.prepare(reviews, construction, runtime)
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        outcomes = list(pool.map(lambda pair: selection.review_pair(reviews, pair), manifest["review"]))
    result = selection.finish(reviews)
    if any(row["state"] in {"error", "protocol_error"} for row in outcomes):
        raise RuntimeError(f"Some selection sessions failed; see {reviews / 'selection.json'}")
    if not result["selected"]:
        return {"selected": [], "bundle": None}
    composed = root / "composition"
    report = selection.build_bundle(reviews, composed, args.name, archive, task_manifest)
    if report["stage"] != "materialized":
        raise RuntimeError(f"Composition rejected; inspect {composed / 'compose.json'}")
    bundle = root / "bundle"
    export_bundle(composed / "source", bundle, args.name)
    return {"selected": result["selected"], "bundle": str(bundle)}
