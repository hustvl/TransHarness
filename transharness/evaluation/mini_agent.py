"""Pinned Mini-SWE evaluation agent with optional TransHarness policy bundle."""
import shlex

from pier.agents.installed.mini_swe_agent import MiniSweAgent
from pier.agents.network import allowlist_from_urls, collect_url_values
from pier.models.agent.install import AgentInstallSpec, InstallStep
from pier.models.agent.network import NetworkAllowlist


class TransHarnessMiniAgent(MiniSweAgent):
    def __init__(self, litellm_version: str, bundle_mount: str | None = None, *args,
                 install_at_setup: bool = False, **kwargs):
        if bundle_mount:
            kwargs["config_yaml"] = (f"agent:\n  agent_class: mini_bundle.BundleAgent\n"
                                     f"  bundle: {bundle_mount}/bundle.json\n")
        super().__init__(*args, **kwargs)
        self._litellm_version = litellm_version
        self._bundle_mount = bundle_mount
        self._install_at_setup = install_at_setup

    def network_allowlist(self) -> NetworkAllowlist:
        """Include the endpoint actually configured for LiteLLM requests."""
        domains = list(super().network_allowlist().domains)
        if self._install_at_setup:
            domains.extend(("pypi.org", "files.pythonhosted.org"))
        return allowlist_from_urls(
            collect_url_values(self._model_kwargs),
            default_domains=domains,
        )

    def install_spec(self) -> AgentInstallSpec | None:
        # Pier cannot install into a Compose image while building it.
        return None if self._install_at_setup else self._pinned_install_spec()

    async def install(self, environment) -> None:
        for step in self._pinned_install_spec().steps:
            execute = self.exec_as_root if step.user == "root" else self.exec_as_agent
            await execute(environment, command=step.run, env=step.env)

    def _pinned_install_spec(self) -> AgentInstallSpec:
        if not self._version:
            raise ValueError("An explicit mini-SWE-agent version is required")
        package = shlex.quote(f"mini-swe-agent=={self._version}")
        model_package = shlex.quote(f"litellm=={self._litellm_version}")
        setup_install_options = "--no-python-downloads --python python3 " if self._install_at_setup else ""
        check_versions = shlex.quote(
            "from importlib.metadata import version; import sys; "
            "sys.exit((version('mini-swe-agent'), version('litellm')) != tuple(sys.argv[1:]))"
        )
        run = (
            "set -euo pipefail\n"
            'export PATH="$HOME/.local/bin:/tmp/pier-uv:$PATH"\n'
            'existing="$(command -v mini-swe-agent || true)"\n'
            'python_bin=""\n'
            'if [ -n "$existing" ]; then\n'
            '  python_bin="$(head -n 1 "$existing" | sed \'s/^#!//\')"\n'
            "fi\n"
            f'if [ ! -x "$python_bin" ] || ! "$python_bin" -c {check_versions} '
            f"{shlex.quote(self._version)} {shlex.quote(self._litellm_version)}; then\n"
            "if ! command -v uv >/dev/null 2>&1; then\n"
            '  if python3 -m pip install --no-deps --only-binary=:all: '
            '--target "$HOME/.local/share/transharness/uv" uv==0.7.13; then\n'
            '    export PATH="$HOME/.local/share/transharness/uv/bin:$PATH"\n'
            "  else\n"
            "    curl -LsSf https://astral.sh/uv/0.7.13/install.sh | UV_NO_MODIFY_PATH=1 sh\n"
            "  fi\n"
            "fi\n"
            "uv --version\n"
            f"uv tool install {setup_install_options}{package} --with {model_package}\n"
            "fi\n"
            "# Pier sources this file before starting the agent.\n"
            'if [ ! -f "$HOME/.local/bin/env" ]; then\n'
            '  printf \'%s\\n\' \'export PATH="$HOME/.local/bin:$HOME/.local/share/transharness/uv/bin:/tmp/pier-uv:$PATH"\' '
            '> "$HOME/.local/bin/env"\n'
            "fi\n"
            "mini-swe-agent --help\n"
        )
        if self._bundle_mount:
            run += (
                'python_bin="$(head -n 1 "$(command -v mini-swe-agent)" | sed \'s/^#!//\')"\n'
                'site="$("$python_bin" -c \'import sysconfig; print(sysconfig.get_paths()["purelib"])\')"\n'
                f'echo {shlex.quote(self._bundle_mount + "/code")} > "$site/mini_bundle.pth"\n'
            )
        root_steps = [] if self._install_at_setup else [
            step.model_copy(update={"run": (
                "if ! command -v mini-swe-agent >/dev/null 2>&1 && ! command -v uv >/dev/null 2>&1 && "
                "[ ! -x /tmp/pier-uv/uv ] && ! command -v curl >/dev/null 2>&1; then\n"
                f"{step.run}\n"
                "fi\n"
            )})
            for step in super().install_spec().steps
            if step.user == "root"
        ]
        install_env = {"LITELLM_LOCAL_MODEL_COST_MAP": "true"}
        if self._install_at_setup:
            index = "https://pypi.org/simple"
            install_env.update(PIP_INDEX_URL=index, UV_INDEX_URL=index)
        return AgentInstallSpec(
            agent_name=self.name(),
            version=self._version,
            steps=[*root_steps, InstallStep(user="agent", env=install_env, run=run)],
            verification_command=self.get_version_command(),
        )
