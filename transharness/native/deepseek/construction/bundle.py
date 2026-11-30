"""Static, content-addressed DSH module bundles.

This is deliberately metadata rather than a second agent implementation: a
variant names a DSH extension surface and its source is materialised into the
pinned DeepSeek Harness checkout by the native materializer.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

MODULE_SLOTS = ("agent_loop", "observation", "tools", "context_mgmt", "completion")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Variant:
    slot: str
    name: str
    source: Path
    source_sha256: str

    @classmethod
    def from_file(cls, slot: str, name: str, source: Path) -> "Variant":
        if slot not in MODULE_SLOTS:
            raise ValueError(f"unknown module slot {slot}")
        return cls(slot, name, source, _sha(source.read_bytes()))


@dataclass(frozen=True)
class ModuleBundle:
    """Which variants each slot loads, in order.  H0 loads none.

    A slot holds any number of variants, each its own plugin; DSH chains
    plugins on the same extension point.  A generation differs from its
    parent by exactly one added variant (`changed_module`, `changed_variant`),
    so a promotion stays attributable to one change while variants accumulate.
    Variant names are unique across the bundle.
    """
    bundle_id: str
    modules: dict[str, tuple[str, ...]]
    parent_bundle: str | None = None
    changed_module: str | None = None
    changed_variant: str | None = None

    def __post_init__(self) -> None:
        if set(self.modules) != set(MODULE_SLOTS):
            raise ValueError("a static bundle must specify exactly the five module slots")
        if any(not isinstance(v, tuple) or not all(isinstance(n, str) and n for n in v)
               for v in self.modules.values()):
            raise ValueError("every slot must list nonempty variant names")
        names = self.variants()
        if len(set(names)) != len(names):
            raise ValueError("variant names must be unique across the bundle")
        if (self.changed_module is None) != (self.changed_variant is None):
            raise ValueError("changed_module and changed_variant go together")
        if self.changed_module is not None and (self.changed_module not in MODULE_SLOTS
                                                or self.changed_variant not in self.modules[self.changed_module]):
            raise ValueError("changed_variant must be loaded in changed_module")

    @classmethod
    def h0(cls) -> "ModuleBundle":
        return cls("h0", {slot: () for slot in MODULE_SLOTS})

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ModuleBundle":
        return cls(str(value["bundle_id"]), {slot: tuple(names) for slot, names in dict(value["modules"]).items()},
                   value.get("parent_bundle"), value.get("changed_module"), value.get("changed_variant"))

    def to_dict(self) -> dict[str, Any]:
        return {"bundle_id": self.bundle_id, "parent_bundle": self.parent_bundle,
                "changed_module": self.changed_module, "changed_variant": self.changed_variant,
                "modules": {slot: list(names) for slot, names in self.modules.items()}}

    def variants(self) -> list[str]:
        return [name for slot in MODULE_SLOTS for name in self.modules[slot]]

    def slot_of(self, variant: str) -> str:
        return next(slot for slot in MODULE_SLOTS if variant in self.modules[slot])

    def add_one(self, *, bundle_id: str, slot: str, variant: str) -> "ModuleBundle":
        if slot not in MODULE_SLOTS:
            raise ValueError(f"unknown module slot {slot}")
        modules = dict(self.modules)
        modules[slot] = modules[slot] + (variant,)
        return ModuleBundle(bundle_id, modules, self.bundle_id, slot, variant)

    def added(self, other: "ModuleBundle") -> list[tuple[str, str]]:
        """(slot, variant) pairs `other` loads and this bundle does not."""
        return [(slot, name) for slot in MODULE_SLOTS for name in other.modules[slot]
                if name not in self.modules[slot]]

    def removed(self, other: "ModuleBundle") -> list[tuple[str, str]]:
        return other.added(self)


class ModuleLibrary:
    """Filesystem registry which never overwrites a registered variant."""
    def __init__(self, root: Path):
        self.root = root

    def source_path(self, slot: str, name: str) -> Path:
        if slot not in MODULE_SLOTS:
            raise ValueError(f"unknown module slot {slot}")
        if not name or "/" in name or ".." in name:
            raise ValueError("invalid variant name")
        return self.root / slot / f"{name}.ts"

    def register(self, slot: str, name: str, source: str) -> Variant:
        path = self.source_path(slot, name)
        if path.exists():
            raise FileExistsError(f"variant already exists: {slot}/{name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return Variant.from_file(slot, name, path)

    def resolve(self, bundle: ModuleBundle) -> list[Variant]:
        out: list[Variant] = []
        for slot in MODULE_SLOTS:
            for name in bundle.modules[slot]:
                path = self.source_path(slot, name)
                if not path.is_file():
                    raise FileNotFoundError(f"missing module variant {slot}/{name}")
                out.append(Variant.from_file(slot, name, path))
        return out

    def provenance(self, bundle: ModuleBundle) -> dict[str, Any]:
        return {v.name: {"slot": v.slot, "source_sha256": v.source_sha256} for v in self.resolve(bundle)}
