"""Immutable native-ZCode backend. No model calls during build or replay."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
from transharness.native.deepseek.construction.bundle import ModuleBundle, ModuleLibrary, MODULE_SLOTS

HERE = Path(__file__).resolve().parent

def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()

def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')

def build(bundle: ModuleBundle, library: Path, output: Path, zcode: Path, node: str = 'node', parent: ModuleBundle | None = None) -> dict[str, Any]:
    if bundle.changed_module is not None:
        if parent is None and bundle.parent_bundle == 'h0': parent = ModuleBundle.h0()
        if parent is None: raise ValueError('A generated bundle requires its explicit parent')
        expected = parent.add_one(bundle_id=bundle.bundle_id, slot=bundle.changed_module, variant=bundle.changed_variant)
        if expected.to_dict() != bundle.to_dict(): raise ValueError('A generation must append exactly one variant to its declared parent')
    if output.exists():
        raise FileExistsError(output)
    variants = ModuleLibrary(library).resolve(bundle)
    output.mkdir(parents=True)
    (output / 'src').mkdir()
    (output / 'package.json').write_text('{"type":"module"}\n')
    (output / 'node_modules').symlink_to(zcode / 'apps/zcode-cli/packages/bootstrap/node_modules', target_is_directory=True)
    sources = []
    for variant in variants:
        if not re.fullmatch(r'[a-z][a-z0-9-]*', variant.name):
            raise ValueError('Invalid candidate name')
        path = output / 'src' / f'{variant.name}.ts'
        shutil.copyfile(variant.source, path)
        sources.append({'name': variant.name, 'slot': variant.slot, 'source': str(path.relative_to(output)), 'sourceSha256': sha(path), 'origin': str(variant.source.resolve())})
    if sources:
        imports = ["import type { EvolutionCandidate } from '@zcode/core';"]
        imports.extend(f"import candidate{i} from './{row['name']}.js';" for i, row in enumerate(sources))
        imports.append("export const definitions: readonly Omit<EvolutionCandidate, 'sourceSha256'>[] = [" + ','.join(f'candidate{i}' for i in range(len(sources))) + '];')
        (output / 'src/__contract.ts').write_text('\n'.join(imports) + '\n')
    compiler = zcode / 'node_modules/typescript/lib/tsc.js'
    gate = subprocess.run([node, str(HERE / 'gate.mjs'), str(zcode), *[str(output / row['source']) for row in sources]], text=True, capture_output=True)
    (output / 'gate.log').write_text(gate.stdout + gate.stderr)
    if gate.returncode:
        raise ValueError(f'Candidate gate rejected; see {output / "gate.log"}')
    if sources:
        cmd = [node, str(compiler), '--strict', '--target', 'ES2023', '--lib', 'ESNext,DOM', '--types', 'node', '--typeRoots', str(zcode / 'node_modules/@types'), '--module', 'NodeNext', '--moduleResolution', 'NodeNext', '--skipLibCheck', '--rootDir', str(output / 'src'), '--outDir', str(output / 'dist'), *[str(output / row['source']) for row in sources], str(output / 'src/__contract.ts')]
        compiled = subprocess.run(cmd, capture_output=True, text=True)
        (output / 'build.log').write_text(compiled.stdout + compiled.stderr)
        if compiled.returncode:
            raise ValueError(f'Strict TS build failed; see {output / "build.log"}')
    for row in sources:
        row['compiled'] = f'dist/{row["name"]}.js'
        row['compiledSha256'] = sha(output / row['compiled'])
    host = subprocess.run([node, str(HERE / 'build-host.mjs'), str(zcode), str(output)], capture_output=True, text=True)
    (output / 'host-build.log').write_text(host.stdout + host.stderr)
    if host.returncode:
        raise ValueError(f'Native host build failed; see {output / "host-build.log"}')
    manifest = {'schemaVersion': 1, 'bundle': bundle.to_dict(), 'parentMetadata': parent.to_dict() if parent else None, 'sources': sources,
                'runtime': json.loads((output / 'runtime-inputs.json').read_text()),
                'host': {'file': 'native-host.cjs', 'sha256': sha(output / 'native-host.cjs')}}
    manifest['digest'] = digest(manifest)
    write_json(output / 'manifest.json', manifest)
    return manifest

def register(library: Path, slot: str, name: str, source: Path) -> dict[str, Any]:
    if not re.fullmatch(r'[a-z][a-z0-9-]*', name):
        raise ValueError('Invalid candidate name')
    variant = ModuleLibrary(library).register(slot, name, source.read_text())
    return {'slot': slot, 'name': name, 'source_sha256': variant.source_sha256}



