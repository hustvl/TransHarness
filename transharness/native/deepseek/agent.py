import shlex
from pathlib import Path
from typing import Any

from pier.agents.network import allowlist_from_urls
from pier.environments.base import BaseEnvironment
from pier.models.agent.context import AgentContext
from pier.models.agent.network import NetworkAllowlist
from pier.models.trajectories import Trajectory
from pier.utils.trajectory_metrics import populate_context_from_final_metrics
from transharness.evaluation.native_pier import NativePierAgent

DIST = "/opt/dsh-minimal"
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_BASE_URL = "https://api.deepseek.com"
REASONING_EFFORTS = ("low", "high", "max")


class TransHarnessDeepSeekAgent(NativePierAgent):
    """Run the pinned SDK profile inside a scored Pier trial."""

    SUPPORTS_ATIF = True
    _TRAJECTORY = "trajectory.json"
    # The distribution mount is read-only, so the runner lands beside it.
    _RUNNER = "/tmp/dsh-source-runner.py"

    def __init__(
        self, *args: Any, reasoning_effort: str, base_url: str = DEFAULT_BASE_URL,
        bundle: str = "h0", bundle_mount: str | None = None, **kwargs: Any
    ) -> None:
        if reasoning_effort not in REASONING_EFFORTS:
            raise ValueError(
                f"reasoning_effort must be one of {REASONING_EFFORTS}, "
                f"got {reasoning_effort!r}"
            )
        self._reasoning_effort = reasoning_effort
        if bundle != "h0":
            raise ValueError(f"Unknown bundle: {bundle}")
        self._bundle_mount = bundle_mount
        self._endpoint = base_url
        kwargs["model_name"] = kwargs.get("model_name") or DEFAULT_MODEL
        super().__init__(*args, **kwargs)

    @staticmethod
    def name() -> str:
        return "deepseek-harness"

    def get_version_command(self) -> str:
        return "/opt/transharness-node --version"

    async def setup(self, environment: BaseEnvironment) -> None:
        await super().setup(environment)
        runner = Path(__file__).with_name("trial.py")
        await environment.upload_file(runner, self._RUNNER)
        await self.exec_as_root(environment, f"chmod a+r {self._RUNNER}")
        sdk_check = f"import sys; sys.path.insert(0, {DIST!r}); from deepseek_harness import DeepSeekHarness"
        await self.exec_as_agent(environment, f"python3 -c {shlex.quote(sdk_check)}")

    def _base_url(self) -> str:
        return self._endpoint

    def network_allowlist(self) -> NetworkAllowlist:
        return allowlist_from_urls([self._base_url()])

    def populate_context_post_run(self, context: AgentContext) -> None:
        path = self.logs_dir / self._TRAJECTORY
        if not path.exists():
            self.logger.debug("No dsh-minimal trajectory found at %s", path)
            return
        try:
            trajectory = Trajectory.model_validate_json(path.read_text())
        except (OSError, ValueError):
            self.logger.exception("Failed to parse dsh-minimal trajectory")
            return
        if trajectory.final_metrics is not None:
            populate_context_from_final_metrics(context, trajectory.final_metrics)
        context.n_agent_steps = sum(step.source == "agent" for step in trajectory.steps)

    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        api_key = self._get_env("DEEPSEEK_API_KEY")
        if not api_key:
            raise ValueError("DEEPSEEK_API_KEY environment variable must be set")

        self.logs_dir.mkdir(parents=True, exist_ok=True)
        with (self.logs_dir / "instruction.md").open("w", encoding="utf-8") as stream:
            stream.write(instruction)
        agent_dir = environment.env_paths.agent_dir.as_posix()
        env = self.build_process_env(
            {
                "DEEPSEEK_API_KEY": api_key,
                "DEEPSEEK_BASE_URL": self._base_url(),
                # The Node runtime reaches the model only through Pier's egress
                # proxy, and its fetch ignores the proxy variables without this.
                "NODE_USE_ENV_PROXY": "1",
                "DSH_MODEL": self._parsed_model_name,
                "DSH_REASONING_EFFORT": self._reasoning_effort,
                "DSH_HOME": "/logs/agent/dsh-home",
                "DSH_PERMISSION_MODE": "danger-full-access",
                "DSH_TELEMETRY_MODE": "DISABLED",
                "SESSION_ID": environment.session_id,
            }
        )

        if self._bundle_mount:
            staging = "/tmp/transharness-dsh-policies"
            await self.exec_as_agent(environment, "mkdir -p " + staging + " && cp -a " +
                                     shlex.quote(self._bundle_mount + "/.") + " " + staging +
                                     " && ln -s /opt/transharness-dsh-source/repo/apps/cli/node_modules " +
                                     staging + "/node_modules")
            env["TRANSHARNESS_DSH_OVERLAY"] = f"{staging}/runtime.patch.yml"
            env["TRANSHARNESS_ACTIVATION_LOG"] = f"{agent_dir}/activations.jsonl"
        await self.exec_as_agent(
            environment,
            command=(
                f"python3 {self._RUNNER} "
                f"--instruction {shlex.quote(instruction)} "
                f"--trajectory-path {agent_dir}/{self._TRAJECTORY} "
                f"</dev/null >{agent_dir}/dsh-source.txt 2>&1"
            ),
            env=env,
        )
