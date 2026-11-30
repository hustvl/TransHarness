"""Compile a native ZCode policy collection against a pinned, patched checkout."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

from transharness.evaluation.launch import safe_bundle

HERE = Path(__file__).parent


class PolicyValidationError(ValueError):
    """A candidate violates the native runtime contract."""


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def validate_checkout(checkout):
    upstream = json.loads((HERE / "upstream.json").read_text())
    for path, expected in upstream["modifiedFiles"].items():
        if sha(checkout / path) != expected:
            raise ValueError("ZCode source does not match the pinned runtime patches: " + path)
    compiler = checkout / "node_modules/typescript/lib/tsc.js"
    if not compiler.is_file():
        raise ValueError("Install and build the pinned ZCode checkout first")
    return compiler


def build(source, checkout, output, node="node"):
    checkout, output = checkout.resolve(strict=True), output.resolve()
    if source is None:
        metadata = {"harness": "zcode", "bundle_id": "base-harness", "parent_bundle": None,
                    "modules": {}, "files": {}}
    else:
        source = source.resolve(strict=True)
        metadata = safe_bundle(source)
    if metadata.get("harness") != "zcode":
        raise ValueError("Expected a ZCode policy collection")
    compiler = validate_checkout(checkout)
    output.mkdir(parents=True, exist_ok=False)
    (output / "src").mkdir()
    (output / "package.json").write_text('{"type":"module"}\n')
    (output / "node_modules").symlink_to(checkout / "apps/zcode-cli/packages/bootstrap/node_modules", target_is_directory=True)
    rows = []
    for slot, names in metadata["modules"].items():
        for name in names:
            if not re.fullmatch("[a-z][a-z0-9-]*", name):
                raise ValueError("Invalid policy name")
            relative = "library/" + slot + "/" + name + ".ts"
            if relative not in metadata["files"]:
                raise ValueError("Policy is absent from the integrity manifest")
            target = output / "src" / (name + ".ts")
            shutil.copyfile(source / relative, target)
            rows.append({"name": name, "slot": slot, "source": "src/" + target.name,
                         "sourceSha256": sha(target)})
    sources = [str(output / row["source"]) for row in rows]
    gate = subprocess.run([node, str(HERE / "gate.mjs"), str(checkout), *sources],
                          capture_output=True, text=True)
    if gate.returncode == 2:
        raise PolicyValidationError(gate.stderr.strip())
    gate.check_returncode()
    if rows:
        contract = ["import type { EvolutionCandidate } from '@zcode/core';"]
        contract += ["import p" + str(i) + " from './" + row["name"] + ".js';" for i, row in enumerate(rows)]
        contract += ["export const definitions: readonly Omit<EvolutionCandidate, 'sourceSha256'>[] = [" + ",".join("p" + str(i) for i in range(len(rows))) + "];"]
        (output / "src/__contract.ts").write_text("\n".join(contract) + "\n")
        result = subprocess.run([node, str(compiler), "--strict", "--target", "ES2023", "--lib", "ESNext,DOM",
                                 "--types", "node", "--typeRoots", str(checkout / "node_modules/@types"),
                                 "--module", "NodeNext", "--moduleResolution", "NodeNext", "--skipLibCheck",
                                 "--rootDir", str(output / "src"), "--outDir", str(output / "dist"),
                                 *sources, str(output / "src/__contract.ts")], capture_output=True, text=True)
        if result.returncode in (1, 2) and "error TS" in result.stdout:
            raise PolicyValidationError(result.stdout.strip())
        result.check_returncode()
    for row in rows:
        row["compiled"] = "dist/" + row["name"] + ".js"
        row["compiledSha256"] = sha(output / row["compiled"])
    subprocess.run([node, str(HERE / "build-host.mjs"), str(checkout), str(output)], check=True)
    manifest = {
        "schemaVersion": 1,
        "bundle": {key: metadata.get(key) for key in ("bundle_id", "parent_bundle", "changed_module", "changed_variant", "modules")},
        "sources": rows,
        "runtime": json.loads((output / "runtime-inputs.json").read_text()),
        "host": {"file": "native-host.cjs", "sha256": sha(output / "native-host.cjs")},
    }
    manifest["digest"] = digest(manifest)
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return {"policies": len(rows), "digest": manifest["digest"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source", type=Path, help="Frozen native TypeScript policy collection")
    mode.add_argument("--base", action="store_true", help="Build a baseline runtime without policies")
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.checkout, args.output, args.node)))


if __name__ == "__main__":
    main()
