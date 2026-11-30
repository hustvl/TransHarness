"""Native Harbor Terminus 2 with isolated runtime interventions."""
from pathlib import Path

from harbor.agents.terminus_2.terminus_2 import Terminus2

from transharness.runtime.event_bridge import DockerEventBridge
from transharness.runtime.terminus_adapter import TerminusInterventions


if getattr(Terminus2, "options_model", None) is not None:
    class TransHarnessTerminusOptions(Terminus2.options_model):
        bundle_path: str | None = None
        worker_image: str = "transharness-worker:latest"


class TransHarnessTerminusAgent(TerminusInterventions, Terminus2):
    if getattr(Terminus2, "options_model", None) is not None:
        options_model = TransHarnessTerminusOptions

    def __init__(self, logs_dir: Path, *, bundle_path: str,
                 worker_image='transharness-worker:latest', **kwargs):
        bridge = DockerEventBridge(Path(bundle_path), Path(logs_dir)/'transharness-worker', worker_image)
        super().__init__(logs_dir=logs_dir, event_bridge=bridge, **kwargs)

    async def run(self, instruction, environment, context):
        try:
            return await super().run(instruction, environment, context)
        finally:
            await self.event_bridge.close()
