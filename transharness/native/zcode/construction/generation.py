"""Immutable bundle metadata recorded by the native candidate checker."""
import json
from pathlib import Path
from transharness.native.deepseek.construction.bundle import ModuleBundle
from transharness.runtime.support import write_json as dump_json

def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class GenerationStore:
    def __init__(self, root: Path): self.root = root

    def write_bundle(self, bundle: ModuleBundle) -> Path:
        path = self.root / "generations" / bundle.bundle_id / "bundle.json"
        if path.exists():
            old = load_json(path)
            if old != bundle.to_dict(): raise ValueError(f"immutable bundle collision: {bundle.bundle_id}")
            return path
        dump_json(path, bundle.to_dict()); return path

