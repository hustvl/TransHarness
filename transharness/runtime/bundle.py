"""Immutable five-slot bundle; instantiate a fresh runtime for each session."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
import hashlib
import json
from pathlib import Path

from transharness.runtime.api import ContractError, Plugin, Runtime, SLOTS


@dataclass(frozen=True)
class ModuleBundle:
    factories: tuple[Callable[[], Plugin], ...] = ()

    def __post_init__(self):
        self.runtime()  # validate one plugin per slot and public tool declarations

    @classmethod
    def h0(cls):
        return cls()

    def add_one(self, factory: Callable[[], Plugin]):
        return ModuleBundle(self.factories + (factory,))

    def runtime(self):
        return Runtime(tuple(factory() for factory in self.factories))


def load_bundle(path: Path) -> ModuleBundle:
    """Load inside the task/checker container, never load untrusted patches on the host."""
    from transharness.runtime.check import load_plugin
    metadata = json.loads(path.read_text())
    if set(metadata["slots"]) != set(SLOTS):
        raise ContractError("bundle must explicitly declare all five slots")
    bundle = ModuleBundle.h0()
    for slot, files in metadata["slots"].items():
        if len(files) > 1:
            raise ContractError("at most one plugin per slot")
        for relative in files:
            patch = (path.parent / relative).resolve(strict=True)
            if not patch.is_relative_to(path.parent.resolve()):
                raise ContractError("plugin path escapes bundle")
            expected = metadata["plugin_sha256"][relative]
            def factory(patch=patch, expected=expected, slot=slot):
                if hashlib.sha256(patch.read_bytes()).hexdigest() != expected:
                    raise ContractError("plugin hash differs from bundle manifest")
                plugin = load_plugin(patch)
                if plugin.slot != slot:
                    raise ContractError("plugin slot differs from bundle manifest")
                return plugin
            bundle = bundle.add_one(factory)
    return bundle
