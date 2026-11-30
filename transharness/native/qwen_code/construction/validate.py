"""No-network candidate replay plus a real Qwen CLI driven only by a scripted local model."""

import argparse
import json
import os
from pathlib import Path
import shutil
import uuid
from .common import ARCHIVE, DEFAULT_IMAGE, docker, mount, write_json, HARNESS
from .session import session_network
from .bundle import combined, validate
from transharness.native.qwen_code.runtime.fake_model import FakeModel, tool_call
from transharness.native.qwen_code.runtime.runtime import DEFAULT_ROOT
from transharness.native.qwen_code.runtime.settings import settings
from transharness.native.qwen_code.runtime.atif import convert_stream
from transharness.native.qwen_code.runtime.replay import replay
from transharness.native.qwen_code.runtime.event_log import read_events


def live(bundle, output, *, baseline, runtime=DEFAULT_ROOT, image=DEFAULT_IMAGE):
    output.mkdir(parents=True)
    manifest = validate(bundle)
    replies = [
        {
            "tool_calls": [
                tool_call(
                    "deny-first",
                    "run_shell_command",
                    {"command": "printf before-action-probe"},
                )
            ]
        },
        {
            "tool_calls": [
                tool_call(
                    "deny-repeat",
                    "run_shell_command",
                    {"command": "printf before-action-probe"},
                )
            ]
        },
        {
            "tool_calls": [
                tool_call(
                    "observe",
                    "run_shell_command",
                    {"command": "printf observation-probe"},
                )
            ]
        },
        *[
            {"content": "Files checked."}
            for _ in range(2 + len(manifest["slots"]["completion"]))
        ],
    ]
    (output / "qwen-home").mkdir()
    with FakeModel(replies, output / "requests.jsonl") as fake:
        with session_network(output, image, fake.base_url, "fake-key") as (
            net,
            proxy,
        ):
            config = settings(
                baseline,
                Path("/bundle/bundle.json"),
                endpoint="http://model-proxy:8080/v1",
                runtime=Path("/opt/qwen"),
                code=Path("/bundle/code"),
                plugin_timeout_ms=100,
            )
            write_json(output / "qwen-home/settings.json", config)
            command = [
                "run",
                "--rm",
                "--network",
                net,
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
                f"/app:rw,uid={os.getuid()},gid={os.getgid()},size=128m",
                "--tmpfs",
                "/tmp:rw,size=128m",
                "-w",
                "/app",
                *mount(runtime, "/opt/qwen"),
                *mount(bundle, "/bundle"),
                *mount(output / "qwen-home", "/qwen-home", True),
                "-e",
                "HOME=/tmp",
                "-e",
                "QWEN_HOME=/qwen-home",
                "-e",
                "QWENCODE_RUNTIME=/opt/qwen",
                "-e",
                "OPENAI_API_KEY=proxy-placeholder",
                image,
                "/opt/qwen/bin/qwen",
                *baseline["cli_args"],
                "--prompt=Execute the scripted integration checks.",
            ]
            write_json(output / "command.json", command)
            with (
                (output / "stream.jsonl").open("w") as stdout,
                (output / "stderr.txt").open("w") as stderr,
            ):
                execution = docker(command, stdout=stdout, stderr=stderr, timeout=180)
    errors = [
        p.read_text()
        for p in (output / "qwen-home/qwen-evo").glob("*/errors.jsonl")
        if p.read_text().strip()
    ]
    result = {
        "exit_code": execution.returncode,
        "runner_errors": errors,
        "real_api_calls": 0,
        "passed": False,
    }
    if execution.returncode == 0 and not errors:
        try:
            chats = list((output / "qwen-home/projects").glob("*/chats/*.jsonl"))
            journals = list(
                (output / "qwen-home/qwen-evo").glob("*/native-hooks.jsonl")
            )
            if len(chats) != 1 or len(journals) != 1:
                raise ValueError("missing native evidence")
            shutil.copyfile(chats[0], output / "native-chat.jsonl")
            record = convert_stream(output / "stream.jsonl", chats[0], journals[0])
            write_json(output / "trajectory.json", record)
            replayed = replay(record, bundle / "bundle.json", runtime)
            events = read_events(journals[0].with_name("events.jsonl"))
            acts_path = journals[0].with_name("activations.jsonl")
            acts = (
                [json.loads(x) for x in acts_path.read_text().splitlines()]
                if acts_path.exists()
                else []
            )
            result.update(
                live_replay_equal=replayed == {"events": events, "activations": acts},
                activation_slots=sorted({a["slot"] for a in acts}),
                activations=acts,
            )
            result["passed"] = result["live_replay_equal"]
        except Exception as exc:
            result["validation_errors"] = [f"{type(exc).__name__}: {exc}"]
            result["passed"] = False
    write_json(output / "summary.json", result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bundle", type=Path, required=True)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    result = combined(
        a.bundle.resolve(), a.source.resolve(), a.output.resolve(), live_validator=lambda bundle, output: live(bundle, output, baseline=json.loads((a.source / "baseline-settings.json").read_text()), runtime=Path(json.loads((a.source / "manifest.json").read_text())["runtime"]), image=json.loads((a.source / "manifest.json").read_text())["image"])
    )
    print(json.dumps(result, ensure_ascii=False))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
