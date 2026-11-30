"""Run the pinned server Qwen Code CLI with its native JavaScript hooks."""
import argparse
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path

from .runtime.atif import convert_stream
from .runtime.runtime import verify, host_qwen, host_node, PINS
from .runtime.settings import settings
from .construction.bundle import validate

CLI_SHA256 = PINS["cli_entry_sha256"]


def with_model(baseline, model):
    result = deepcopy(baseline)
    arguments = iter(result["cli_args"])
    retained = []
    for argument in arguments:
        if argument in ("--model", "-m"):
            next(arguments)
        elif not argument.startswith(("--model=", "-m=")):
            retained.append(argument)
    result["cli_args"] = [*retained, "--model=" + model]
    result["settings"]["modelProviders"]["openai"][0]["id"] = model
    result["settings"]["model"]["name"] = model
    return result


def validate_baseline(baseline):
    # Prompts and credentials belong to the request and environment.
    reserved = {"--prompt", "-p", "--prompt-interactive", "--openai-api-key"}
    if any(arg.split("=", 1)[0] in reserved for arg in baseline["cli_args"]):
        raise ValueError("Supply prompts and credentials through the runner")
    def visit(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key.lower().replace("_", "").replace("-", "") in {"apikey", "accesstoken", "authorization", "password"} and item:
                    raise ValueError("Supply credentials through environment variables")
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
    visit(baseline)


async def execute(args):
    runtime = args.runtime.resolve(strict=True)
    verify(runtime, quiet=True)
    baseline = json.loads(args.settings.read_text())
    if getattr(args, "model", None):
        baseline = with_model(baseline, args.model)
    validate_baseline(baseline)
    bundle = args.bundle.resolve(strict=True) if args.bundle else None
    if bundle:
        validate(bundle)
    cwd = args.cwd.resolve(strict=True)
    instruction = args.instruction.read_text()
    if not args.execute:
        return {"validated": True, "harness": "qwen-code", "policies": bool(bundle), "model_calls": 0}
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    (output / "instruction.md").write_text(instruction)
    # Use the same settings, hook executable, journal and converter as the server.
    home = output / "qwen-home"
    home.mkdir(mode=0o700)
    config = settings(baseline, bundle / "bundle.json" if bundle else None,
                      runtime=runtime, code=bundle / "code" if bundle else Path(__file__).parent / "runtime",
                      node=host_node(runtime))
    (home / "settings.json").write_text(json.dumps(config))
    env = {**os.environ, "QWEN_HOME": str(home), "QWENCODE_RUNTIME": str(runtime)}
    if "OPENAI_API_KEY" not in env and "QWEN_API_KEY" in env:
        env["OPENAI_API_KEY"] = env["QWEN_API_KEY"]
    process = None
    try:
        with (output / "stream.jsonl").open("xb") as stdout, (output / "stderr.txt").open("xb") as stderr:
            process = await asyncio.create_subprocess_exec(
                *host_qwen(runtime), *baseline["cli_args"], "--prompt=" + instruction,
                cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=stdout, stderr=stderr)
            await asyncio.wait_for(process.wait(), timeout=args.timeout)
        if process.returncode:
            raise RuntimeError("Qwen Code failed; inspect stderr.txt")
    finally:
        if process is not None and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=10)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
    chats = list((home / "projects").glob("*/chats/*.jsonl"))
    journals = list((home / "qwen-evo").glob("*/native-hooks.jsonl"))
    errors = [p for p in (home / "qwen-evo").glob("*/errors.jsonl") if p.read_text().strip()]
    if errors:
        raise RuntimeError("Qwen plugin runner failed; inspect errors.jsonl")
    if len(chats) != 1 or (bundle and len(journals) != 1):
        raise ValueError("Expected one native main chat and its hook journal")
    record = convert_stream(output / "stream.jsonl", chats[0], journals[0] if bundle else None)
    (output / "trajectory.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    (output / "run-settings.json").write_text(json.dumps({**baseline, "settings": config}, indent=2) + "\n")
    return {"completed": True, "trajectory": str(output / "trajectory.json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("runtime", "settings", "cwd", "instruction", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--timeout", type=float, default=3600)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("timeout must be positive")
    print(json.dumps(asyncio.run(execute(args))))


if __name__ == "__main__":
    main()
