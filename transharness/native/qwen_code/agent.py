"""Pinned Qwen Code in the original Pier task container; all state outside /app."""

import json
from pathlib import Path
import shlex
import shutil
import sys

from transharness.evaluation.native_pier import NativePierAgent
from pier.models.agent.network import NetworkAllowlist
from urllib.parse import urlparse
from transharness.native.qwen_code.runtime.settings import settings
from .run import with_model, validate_baseline
from transharness.native.qwen_code.runtime.atif import convert_stream
from transharness.native.qwen_code.runtime.event_log import copy_logs
from transharness.native.qwen_code.construction.common import write_json
from transharness.native.qwen_code.construction.bundle import validate


class TransHarnessQwenAgent(NativePierAgent):
    SUPPORTS_ATIF = True

    def __init__(
        self, *args, cli_settings, bundle_path=None, endpoint=None, **kwargs
    ):
        super().__init__(*args, **kwargs)
        self.baseline = json.loads(
            Path(cli_settings).read_text()
        )
        validate_baseline(self.baseline)
        self.endpoint = (
            endpoint
            or self.baseline["settings"]["modelProviders"]["openai"][0]["baseUrl"]
        )
        self.bundle = Path(bundle_path) if bundle_path else None
        if self.bundle:
            validate(self.bundle)
        if self._parsed_model_name:
            self.baseline = with_model(self.baseline, self._parsed_model_name)

    @staticmethod
    def name():
        return "qwen-code"

    def version(self):
        return "0.26.5"

    def get_version_command(self):
        return "/opt/qwen/bin/qwen --version"

    def network_allowlist(self):
        return NetworkAllowlist(domains=[urlparse(self.endpoint).hostname])

    async def setup(self, environment):
        # Runtime is supplied exclusively by a read-only mount; no install/build in the task image.
        result = await environment.exec(command="/opt/qwen/bin/qwen --version")
        if result.return_code or result.stdout.strip() != "0.26.5":
            raise RuntimeError("pinned runtime unavailable")
        if self.bundle:
            command = shlex.join(
                [
                    "/opt/qwen/bin/node",
                    "--input-type=module",
                    "-e",
                    (
                        "import {loadHosts} from "
                        "'/opt/qwen-bundle/code/host.mjs';"
                        "loadHosts('/opt/qwen-bundle/bundle.json');"
                    ),
                ]
            )
            await self.exec_as_agent(
                environment, command, env={"QWENCODE_RUNTIME": "/opt/qwen"}
            )

    async def run(self, instruction, environment, context):
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        (self.logs_dir / "instruction.md").write_text(instruction, encoding="utf-8")
        config = settings(
            self.baseline,
            Path("/opt/qwen-bundle/bundle.json") if self.bundle else None,
            endpoint=self.endpoint,
            runtime=Path("/opt/qwen"),
            code=Path("/opt/qwen-bundle/code"),
        )
        key = self._get_env("OPENAI_API_KEY") or self._get_env("QWEN_API_KEY")
        if not key:
            raise ValueError("OPENAI_API_KEY required")
        payload = json.dumps(config)
        setup = (
            "mkdir -p /logs/agent/qwen-home && printf %s "
            + shlex.quote(payload)
            + " > /logs/agent/qwen-home/settings.json"
        )
        await self.exec_as_agent(environment, setup)
        env = self.build_process_env(
            {
                "QWEN_HOME": "/logs/agent/qwen-home",
                "QWENCODE_RUNTIME": "/opt/qwen",
                "OPENAI_API_KEY": key,
            }
        )
        command = (
            shlex.join(
                [
                    "/opt/qwen/bin/qwen",
                    *self.baseline["cli_args"],
                    f"--prompt={instruction}",
                ]
            )
            + " </dev/null > /logs/agent/stream.jsonl 2> /logs/agent/stderr.txt"
        )
        execution_error = None
        try:
            await self.exec_as_agent(environment, command, env=env, cwd="/app")
        except Exception as exc:
            execution_error = exc
        finally:
            # Pier also copies agent logs on trial teardown; copy now so conversion/errors
            # are available before the verifier and still survive a failing agent.
            import tempfile

            with tempfile.TemporaryDirectory() as tmp:
                await environment.download_dir("/logs/agent", Path(tmp) / "agent")
                copy_logs(Path(tmp) / "agent", self.logs_dir)
            states = list((self.logs_dir / "qwen-home/qwen-evo").glob("*"))
            if self.bundle and len(states) != 1:
                raise ValueError(f"expected one runner session, got {len(states)}")
            for name in (
                "native-hooks.jsonl",
                "events.jsonl",
                "records.jsonl",
                "activations.jsonl",
                "outputs.jsonl",
                "errors.jsonl",
                "inputs.jsonl",
            ):
                source = (
                    states[0] / name
                    if states
                    else self.logs_dir / "qwen-home/qwen-evo" / name
                )
                if source.exists():
                    shutil.copyfile(source, self.logs_dir / name)
                elif not self.bundle or name in ("activations.jsonl", "errors.jsonl"):
                    (self.logs_dir / name).write_text("")
            # F14's actual runner directory is qwen-evo; find no alternate inferred state.
            errors = self.logs_dir / "errors.jsonl"
            if errors.exists() and errors.read_text().strip():
                context.metadata = {
                    "runner_failed": True,
                    "runner_errors": errors.read_text(),
                }
                raise RuntimeError("Qwen plugin runner errors; see agent/errors.jsonl")
            chats = list((self.logs_dir / "qwen-home/projects").glob("*/chats/*.jsonl"))
            if len(chats) != 1:
                raise ValueError(f"expected one native main chat, got {len(chats)}")
            shutil.copyfile(chats[0], self.logs_dir / "native-chat.jsonl")
            hooks = self.logs_dir / "native-hooks.jsonl"
            if self.bundle and (not hooks.exists() or not hooks.read_text().strip()):
                raise ValueError("missing hook journal")
            record = convert_stream(
                self.logs_dir / "stream.jsonl",
                self.logs_dir / "native-chat.jsonl",
                hooks if self.bundle else None,
            )
            if not self.bundle:
                record.setdefault("extra", {})["native_hooks"] = []
            write_json(self.logs_dir / "trajectory.json", record)
            write_json(
                self.logs_dir / "run-settings.json",
                {**self.baseline, "settings": config},
            )
        if execution_error:
            raise execution_error

    def populate_context_post_run(self, context):
        path = self.logs_dir / "trajectory.json"
        if not path.exists():
            return
        record = json.loads(path.read_text())
        metrics = [
            s.get("metrics", {}) for s in record["steps"] if s["source"] == "agent"
        ]
        context.n_input_tokens = sum(m.get("prompt_tokens", 0) for m in metrics)
        context.n_output_tokens = sum(m.get("completion_tokens", 0) for m in metrics)
        context.n_cache_tokens = sum(m.get("cached_tokens", 0) for m in metrics)
        context.n_agent_steps = len(metrics)
