"""Pier base class for runtimes supplied by read-only mounts."""
from pier.agents.installed.base import BaseInstalledAgent


class NativePierAgent(BaseInstalledAgent):
    def install_spec(self):
        return None

    async def install(self, environment):
        """The runtime is already mounted, including on older Pier releases."""

