"""Run a compiled ZCode harness inside a scored Pier trial."""
import json
from pathlib import Path
import shlex
from tempfile import TemporaryDirectory
from urllib.parse import urlparse
from uuid import uuid4

from pier.agents.network import allowlist_from_urls
from pier.models.trajectories import Trajectory
from pier.utils.trajectory_metrics import populate_context_from_final_metrics
from transharness.evaluation.native_pier import NativePierAgent

from .atif import convert
from .run import completed


class TransHarnessZCodeAgent(NativePierAgent):
    SUPPORTS_ATIF = True

    def __init__(self, *args, base_url, reasoning_effort, tools,
                 provider_key_env="ZAI_API_KEY", timeout_ms=3600000, **kwargs):
        super().__init__(*args, **kwargs)
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("ZCode requires an HTTP endpoint without embedded credentials")
        if reasoning_effort not in {"disabled", "low", "medium", "high", "max"} or not tools:
            raise ValueError("Supply the reasoning effort and native tool allowlist")
        self.base_url, self.effort, self.tools = base_url, reasoning_effort, tools
        self.key_env, self.timeout = provider_key_env, timeout_ms

    @staticmethod
    def name():
        return "zcode"

    def get_version_command(self):
        return "/opt/transharness-node --version"

    def network_allowlist(self):
        return allowlist_from_urls([self.base_url])

    async def run(self, instruction, environment, context):
        key = self._get_env(self.key_env)
        if not key:
            raise ValueError(f"{self.key_env} is required")
        directory = environment.env_paths.agent_dir.as_posix()
        private = f"/tmp/transharness-provider-{uuid4().hex}.json"
        selection = {"providerId": "evaluation", "modelId": self._parsed_model_name,
                     "options": {"reasoningLevel": self.effort}}
        provider = {"schemaVersion": 1, "config": {
            "providerConfigRules": {"providerRules": [{
                "providerId": "evaluation", "providerName": "Evaluation",
                "config": {"group": "standard-personal", "access": {"type": "api-key", "apiKey": key},
                           "api": {"type": "openai-chat-completions", "baseUrl": self.base_url},
                           "personalModelIds": [self._parsed_model_name]}}]},
            "modelConfigRules": {"providerModelRules": [], "manualProviderModelRules": []},
            "defaultModelSelection": selection}}
        workdir = (await self.exec_as_agent(environment, "pwd")).stdout.strip()
        request = {"cwd": workdir, "prompt": instruction, "mode": "yolo", "tools": self.tools,
                   "modelSelection": selection, "modelStreaming": "on", "timeoutMs": self.timeout,
                   "database": f"{directory}/sessions.sqlite", "eventLog": f"{directory}/native-events.jsonl",
                   "env": {"ZCODE_PERSONAL_PROVIDER_CONFIG_FILE": private,
                           "ZCODE_BUILTIN_PROVIDER_CONFIG_FILE": "/opt/transharness-zcode-builtin.json",
                           "ZCODE_DATA_BASE_DIR": f"{directory}/data"}}
        with TemporaryDirectory() as tmp:
            local = Path(tmp)
            (local / "provider.json").write_text(json.dumps(provider), encoding="utf-8")
            (local / "provider.json").chmod(0o600)
            (local / "request.json").write_text(json.dumps(request), encoding="utf-8")
            uid = (await self.exec_as_agent(environment, "id -u")).stdout.strip()
            if not uid.isdecimal():
                raise RuntimeError("Cannot determine the ZCode agent user")
            try:
                await environment.upload_file(local / "provider.json", private)
                await self.exec_as_root(environment, f"chown {uid} {private} && chmod 600 {private}")
                await environment.upload_file(local / "request.json", f"{directory}/request.json")
                command = shlex.join(["/opt/transharness-node", "/opt/transharness-zcode-runner.mjs", "run",
                                      "/opt/transharness-zcode", "/opt/transharness-zcode-compiled",
                                      f"{directory}/request.json", f"{directory}/native-run.json"])
                await self.exec_as_agent(environment, command, env=self.build_process_env({"NODE_USE_ENV_PROXY": "1"}))
            finally:
                await self.exec_as_root(environment, f"rm -f -- {private}")
        raw = json.loads((self.logs_dir / "native-run.json").read_text(encoding="utf-8"))
        if not completed(raw):
            raise RuntimeError("ZCode did not finish normally")
        value = convert(raw, instruction, self._parsed_model_name, self.effort)
        (self.logs_dir / "trajectory.json").write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        (self.logs_dir / "instruction.md").write_text(instruction, encoding="utf-8")

    def populate_context_post_run(self, context):
        trajectory = self.logs_dir / "trajectory.json"
        if trajectory.is_file():
            parsed = Trajectory.model_validate_json(trajectory.read_text(encoding="utf-8"))
            if parsed.final_metrics is not None:
                populate_context_from_final_metrics(context, parsed.final_metrics)
            context.n_agent_steps = sum(step.source == "agent" for step in parsed.steps)
