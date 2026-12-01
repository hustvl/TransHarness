"""Load a combined Mini bundle inside the task container; selected by mini's agent.agent_class."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from minisweagent.models.litellm_model import LitellmModel

from transharness.runtime.adapter import Agent, ExtensibleLitellmModel
from transharness.runtime.api import ContractError, Runtime, SLOTS
from transharness.runtime.check import load_plugin


def load_runtime(path: Path) -> Runtime:
    """Every plugin passes the static gate, hash and slot checks; the manifest order is the action order."""
    metadata = json.loads(path.read_text())
    if set(metadata["slots"]) != set(SLOTS):
        raise ContractError("bundle must explicitly declare all five slots")
    root = path.parent.resolve()
    plugins = []
    for slot in SLOTS:
        for relative in metadata["slots"][slot]:
            patch = (root / relative).resolve(strict=True)
            if not patch.is_relative_to(root):
                raise ContractError("plugin path escapes bundle")
            if hashlib.sha256(patch.read_bytes()).hexdigest() != metadata["plugin_sha256"][relative]:
                raise ContractError("plugin hash differs from bundle manifest")
            plugin = load_plugin(patch)
            if plugin.slot != slot:
                raise ContractError("plugin slot differs from bundle manifest")
            plugins.append(plugin)
    return Runtime(tuple(plugins), shared_slots=True)


class BundleAgent(Agent):
    def __init__(self, model, env, *, bundle: str, **kwargs):
        self.bundle = bundle
        runtime = load_runtime(Path(bundle))
        if runtime.extra_tools:
            if isinstance(model, ExtensibleLitellmModel):
                model.runtime = runtime
            elif type(model) is LitellmModel:
                model = ExtensibleLitellmModel(runtime=runtime, **model.config.model_dump())
            else:
                raise ValueError("Mini-SWE policies with additional tools require the LiteLLM model adapter")
        super().__init__(model, env, runtime=runtime, **kwargs)

    def serialize(self, *extra_dicts) -> dict:
        record = {"info": {"mini_evo": {
            "bundle": self.bundle,
            "plugins": [{"name": plugin.name, "slot": plugin.slot} for plugin in self.evolution.plugins],
            "activations": self.evolution.activations}}}
        return super().serialize(record, *extra_dicts)
