"""Run native ZCode from explicit task and provider configuration."""
import argparse
import json
from pathlib import Path
import subprocess

from .atif import convert

HERE = Path(__file__).parent


def completed(record):
    turn = (record.get("result") or {}).get("turnId")
    return bool(turn and not record.get("failure") and any(
        event.get("type") == "turn_complete" and event.get("turnId") == turn
        for event in record.get("events", [])
    ))


def validate_request(value):
    for field in ("cwd", "instruction", "tools", "modelSelection", "providerFile"):
        if field not in value:
            raise ValueError("Missing request field: " + field)
    if not Path(value["cwd"]).is_dir() or not Path(value["providerFile"]).is_file():
        raise ValueError("Task directory and provider configuration must exist")
    timeout = value.get("timeoutMs", 3_600_000)
    if type(timeout) is not int or not 0 < timeout <= 86_400_000:
        raise ValueError("timeoutMs must be an integer between 1 and 86400000")
    return timeout


def run(runtime, bundle, request, output, node="node"):
    runtime, bundle = runtime.resolve(strict=True), bundle.resolve(strict=True)
    value = json.loads(request.read_text())
    timeout = validate_request(value)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    (output / "instruction.md").write_text(value["instruction"])
    native = {
        "cwd": value["cwd"], "prompt": value["instruction"],
        "mode": value.get("mode", "yolo"), "tools": value["tools"],
        "database": str(output / "sessions.sqlite"),
        "eventLog": str(output / "native-events.jsonl"),
        "modelSelection": value["modelSelection"], "modelStreaming": "on", "timeoutMs": timeout,
        "env": {"ZCODE_DATA_BASE_DIR": str(output / "data"),
                "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE": value["providerFile"]},
    }
    if value.get("builtinProviderFile"):
        native["env"]["ZCODE_BUILTIN_PROVIDER_CONFIG_FILE"] = value["builtinProviderFile"]
    (output / "request.json").write_text(json.dumps(native))
    with (output / "stdout.log").open("x") as stdout, (output / "stderr.log").open("x") as stderr:
        result = subprocess.run([node, str(HERE / "runner.mjs"), "run", str(runtime), str(bundle),
                                 str(output / "request.json"), str(output / "native-run.json")],
                                stdout=stdout, stderr=stderr, timeout=timeout / 1000 + 20)
    raw = output / "native-run.json"
    if not raw.is_file():
        raise RuntimeError("Native runtime produced no result; inspect stderr.log")
    record = json.loads(raw.read_text())
    selection = value["modelSelection"]
    trajectory = convert(record, value["instruction"], selection["modelId"],
                         selection.get("options", {}).get("reasoningLevel", ""))
    (output / "trajectory.json").write_text(json.dumps(trajectory, ensure_ascii=False, indent=2) + "\n")
    if result.returncode or not completed(record):
        raise RuntimeError("Native ZCode failed; inspect native-run.json")
    return {"completed": True, "trajectory": str(output / "trajectory.json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    print(json.dumps(run(args.runtime, args.bundle, args.request, args.output, args.node)))


if __name__ == "__main__":
    main()
