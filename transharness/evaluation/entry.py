"""Route source and target runs to the configured harness."""
import argparse
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from .export_bundle import export
from .launch import launch, safe_bundle

RUNNERS = {"mini-swe": "pier", "terminus-2": "harbor", "qwen-code": "pier",
           "deepseek-harness": "pier", "zcode": "pier"}
AGENT_NAMES = {
    "mini-swe": ("mini-swe", "mini_agent", "miniswe"),
    "terminus-2": ("terminus-2", "terminus_agent"),
    "qwen-code": ("qwen_code", "qwencode", "qwen-code"),
    "deepseek-harness": ("deepseek", "source_agent"),
    "zcode": ("zcode",),
}


def add_arguments(parser):
    parser.add_argument("--harness", choices=RUNNERS, required=True)
    parser.add_argument("--config", type=Path, help="Runner or native runtime configuration")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--runner", choices=("pier", "harbor", "workspace"))
    parser.add_argument("--tasks", type=Path, help="Scored task directory for Pier or Harbor")
    parser.add_argument("--cwd", type=Path, help="Prepared task workspace for a native harness")
    parser.add_argument("--instruction", type=Path)
    parser.add_argument("--model", help="Override the model name in the configuration")
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--run", action="store_true", help="Start model calls instead of validating inputs")


def run_job(args):
    if args.config is None:
        raise ValueError("--config is required")
    if args.output.exists():
        raise FileExistsError(args.output)
    args.runner = args.runner or ("workspace" if args.cwd else RUNNERS[args.harness])
    config = json.loads(args.config.read_text(encoding="utf-8"))
    if args.runner == "workspace":
        if args.tasks or not args.cwd or not args.instruction:
            raise ValueError("A native workspace run requires --cwd and --instruction")
        return run_workspace(args, config)
    if args.tasks is None or args.cwd or args.instruction:
        raise ValueError("A scored benchmark job requires --tasks")
    agents = config.get("agents", [])
    if len(agents) != 1:
        raise ValueError("Specify exactly one agent per job")
    agent = agents[0]
    kind = (agent.get("import_path") or agent.get("name") or "").lower()
    if not any(token in kind for token in AGENT_NAMES[args.harness]):
        raise ValueError(f"The runner configuration does not select {args.harness}")
    if args.model:
        agent["model_name"] = args.model
    if args.harness == "mini-swe" and kind.endswith(":transharnessminiagent"):
        options = agent.setdefault("kwargs", {})
        if args.runner == "pier" and any(
            (task.parent / "environment" / name).is_file()
            for task in args.tasks.glob("*/task.toml")
            for name in ("docker-compose.yaml", "docker-compose.yml")
        ):
            options["install_at_setup"] = True
        if args.bundle:
            options.setdefault("bundle_mount", "/opt/transharness-bundle")
        else:
            options.pop("bundle_mount", None)
    if args.bundle:
        metadata = safe_bundle(args.bundle)
        if metadata.get("harness", "mini-swe") != args.harness:
            raise ValueError(f"Expected a {args.harness} collection")
        if args.harness == "mini-swe" and not metadata.get("code_sha256"):
            source = args.bundle
            args.bundle = args.output.with_name(args.output.name + "-bundle").resolve()
            export(source, args.bundle)
    native = config.pop("native", None)
    if args.harness in {"qwen-code", "deepseek-harness", "zcode"}:
        if args.runner != "pier" or not native:
            raise ValueError("Use the Pier native configuration with a native runtime section")
        configure_native(args, config, native)
    args.config = config
    return launch(args)


def configure_native(args, config, native):
    agent = config["agents"][0]
    mounts = config.setdefault("environment", {}).setdefault("mounts", [])

    def bind(path, target):
        location = Path(path).resolve(strict=True)
        if any(row["target"] == target for row in mounts):
            raise ValueError(f"Duplicate native mount: {target}")
        mounts.append({"type": "bind", "source": str(location), "target": target, "read_only": True})

    if args.harness == "deepseek-harness":
        from transharness.native.deepseek.trial_runtime import prepare, trial_mounts

        runtime = args.output.with_name(args.output.name + "-runtime").resolve()
        checkout, node, sdk = prepare(native["checkout"], native.get("node", "node"), native["sdk"], runtime)
        for source, target in trial_mounts(runtime, checkout, node, sdk):
            bind(source, target)
        return
    if args.harness == "qwen-code":
        from transharness.native.qwen_code.runtime.runtime import verify

        runtime = Path(native["runtime"]).resolve(strict=True)
        verify(runtime, quiet=True)
        bind(runtime, "/opt/qwen")
        if args.bundle:
            bind(args.bundle, "/opt/qwen-bundle")
        return
    from transharness.native.zcode.build import HERE, build

    checkout = Path(native["checkout"]).resolve(strict=True)
    node = native.get("node", "node")
    binary = Path(shutil.which(node) or node).resolve(strict=True)
    builtin = Path(native["builtin_provider_file"]).resolve(strict=True)
    compiled = args.output.with_name(args.output.name + "-runtime").resolve()
    build(args.bundle, checkout, compiled, str(binary))
    bind(checkout, "/opt/transharness-zcode")
    bind(compiled, "/opt/transharness-zcode-compiled")
    bind(builtin, "/opt/transharness-zcode-builtin.json")
    bind(binary, "/opt/transharness-node")
    bind(HERE / "runner.mjs", "/opt/transharness-zcode-runner.mjs")
    args.bundle = None  # The agent loads the verified native compilation.


def run_workspace(args, config):
    instruction = args.instruction.resolve(strict=True)
    cwd = args.cwd.resolve(strict=True)
    if not cwd.is_dir() or not instruction.is_file():
        raise ValueError("Expected a workspace directory and instruction file")
    if args.bundle and safe_bundle(args.bundle).get("harness") != args.harness:
        raise ValueError(f"Expected a {args.harness} collection")
    timeout = config.get("timeout", 3600)
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    native = argparse.Namespace(
        node=config.get("node", "node"), timeout=timeout, cwd=cwd, instruction=instruction,
        output=args.output, bundle=args.bundle, execute=args.run,
    )
    if args.harness == "deepseek-harness":
        from transharness.native.deepseek.run import execute

        native.checkout = Path(config["checkout"])
        native.model = args.model or config["model"]
        native.effort = config["effort"]
        native.provider = config.get("provider", "deepseek-official")
        return execute(native)
    if args.harness == "qwen-code":
        from transharness.native.qwen_code.run import execute

        native.runtime = Path(config["runtime"])
        native.settings = Path(config["settings"])
        native.model = args.model
        return asyncio.run(execute(native))
    if args.harness == "zcode":
        from transharness.native.zcode.build import build, validate_checkout
        from transharness.native.zcode.run import run, validate_request

        runtime = Path(config["checkout"]).resolve(strict=True)
        request = {**config["request"], "cwd": str(cwd), "instruction": instruction.read_text(encoding="utf-8")}
        if args.model:
            request["modelSelection"]["modelId"] = args.model
        validate_request(request)
        validate_checkout(runtime)
        subprocess.run([native.node, "--version"], check=True, capture_output=True)
        if not args.run:
            return {"harness": args.harness, "validated": True, "model_calls": 0}
        with TemporaryDirectory(prefix="transharness-zcode-") as scratch:
            scratch = Path(scratch)
            request_path = scratch / "request.json"
            request_path.write_text(json.dumps(request), encoding="utf-8")
            bundle = scratch / "runtime"
            build(args.bundle, runtime, bundle, native.node)
            return run(runtime, bundle, request_path, args.output, native.node)
    raise ValueError(f"{args.harness} requires a scored benchmark runner")
