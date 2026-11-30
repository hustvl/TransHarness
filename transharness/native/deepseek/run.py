"""Execute the pinned native DeepSeek Harness with an optional policy collection."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import uuid

from transharness.evaluation.launch import safe_bundle
from .atif import Collector
from .sdk import DeepSeekHarness

HERE = Path(__file__).parent


def validate(checkout, bundle, node):
    checkout = checkout.resolve(strict=True)
    pinned = json.loads((HERE / "upstream.json").read_text())
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    if revision not in {pinned["commit"], pinned["public_commit"]}:
        raise ValueError("DeepSeek Harness checkout differs from a compatible pinned source revision")
    lock = checkout / "pnpm-lock.yaml"
    if hashlib.sha256(lock.read_bytes()).hexdigest() != pinned["lock_sha256"]:
        raise ValueError("DeepSeek Harness lockfile differs from the verified runtime")
    for relative in ("node_modules/tsx/dist/esm/index.mjs", "apps/cli/src/bin.ts",
                     "apps/cli/node_modules/@deepseek-ai/dsh-llm/package.json",
                     "packages/llm/llm/lib/typert.host.js"):
        if not (checkout / relative).is_file():
            raise ValueError("Install dependencies and run pnpm run build:lib:host in the DeepSeek checkout")
    linux_architecture = {"x86_64": "x64", "aarch64": "arm64"}.get(platform.machine())
    if platform.system() == "Linux" and linux_architecture:
        native = checkout / f"native/system/packages/linux-{linux_architecture}/bin"
        if not any(native.glob("*/system.node")):
            raise ValueError("Run pnpm run build:native-system in the DeepSeek checkout")
    resolved_node = shutil.which(node) or node
    if not Path(resolved_node).is_file():
        raise ValueError("Node executable is unavailable")
    if bundle is not None and safe_bundle(bundle).get("harness") != "deepseek-harness":
        raise ValueError("Expected a DeepSeek Harness policy collection")
    return checkout, Path(resolved_node).resolve()


def execute(args):
    bundle = args.bundle.resolve(strict=True) if args.bundle else None
    checkout, node = validate(args.checkout, bundle, args.node)
    cwd = args.cwd.resolve(strict=True)
    instruction = args.instruction.read_text()
    if not args.execute:
        return {"validated": True, "harness": "deepseek-harness", "policies": bool(bundle), "model_calls": 0}
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    (output / "instruction.md").write_text(instruction)
    launcher = output / "native-cli"
    launcher.write_text("#!/bin/sh\nset -eu\ncd " + shlex.quote(str(checkout)) + "\nexec " +
                        shlex.join([str(node), "--import", "./node_modules/tsx/dist/esm/index.mjs",
                                    "apps/cli/src/bin.ts"]) + ' "$@"\n')
    launcher.chmod(0o700)
    patches = [str(HERE / "baseline.patch.yml")]
    if bundle:
        runtime = output / "policies"
        shutil.copytree(bundle / "runtime", runtime)
        (runtime / "node_modules").symlink_to(checkout / "apps/cli/node_modules", target_is_directory=True)
        patches.append(str(runtime / "runtime.patch.yml"))
    session = str(uuid.uuid4())
    collector = Collector(instruction, args.model, args.effort, session)
    state = {"finish_reason": None, "failure": None}

    def checkpoint():
        path = output / "trajectory.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(collector.trajectory(**state), ensure_ascii=False, indent=2) + "\n")
        temporary.replace(path)

    def on_notification(notification):
        payload = notification.payload
        event = payload.get("event") if isinstance(payload, dict) else None
        if not isinstance(event, dict) or event.get("type") != "assistant/chunk":
            with (output / "notifications.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"method": notification.method, "payload": payload}, ensure_ascii=False) + "\n")
        if notification.method == "session.event" and isinstance(event, dict) and event.get("type") != "assistant/chunk" and payload.get("sessionId") == session:
            collector.record(event)
            checkpoint()

    try:
        with DeepSeekHarness(
            profile="sdk", dsh_bin=str(launcher), patches=tuple(patches),
            provider=args.provider, model=args.model, reasoning_effort=args.effort,
            cwd=str(cwd), dsh_home=str(output / "home"),
            initialize_timeout_seconds=90, request_timeout_seconds=args.timeout,
            shutdown_timeout_seconds=10,
            env={"TRANSHARNESS_ACTIVATION_LOG": str(output / "activations.jsonl")},
        ) as harness:
            result = harness.run(instruction, session_id=session, on_notification=on_notification)
        state["finish_reason"] = result.finish_reason
    except Exception as error:
        state["failure"] = type(error).__name__ + ": " + str(error)
        raise
    finally:
        checkpoint()
    if state["finish_reason"] != "completed":
        raise RuntimeError("Native harness did not finish normally; inspect trajectory.json")
    return {"completed": True, "trajectory": str(output / "trajectory.json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--node", default="node")
    parser.add_argument("--cwd", type=Path, required=True)
    parser.add_argument("--instruction", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", required=True)
    parser.add_argument("--provider", default="deepseek-official")
    parser.add_argument("--timeout", type=float, default=3600)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("timeout must be positive")
    print(json.dumps(execute(args)))


if __name__ == "__main__":
    main()
