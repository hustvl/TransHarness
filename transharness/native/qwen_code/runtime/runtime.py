"""Reconstruct the pinned, read-only Qwen runtime without changing task images.

Usage: python -m transharness.native.qwen_code.runtime.runtime build|rebuild|verify [--root PATH]
Only the external runtime directory is mutated by build/rebuild.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tarfile
import urllib.request

PINS = json.loads(Path(__file__).with_name("runtime-pins.json").read_text())
VERSION = PINS["qwen_code_version"]
NODE_VERSION = PINS["node_version"]
COMMIT = PINS["upstream_commit"]
NPM_INTEGRITY = PINS["npm_integrity"]
ACORN_INTEGRITY = PINS["acorn_integrity"]
DEFAULT_ROOT = Path(
    os.environ.get(
        "QWENCODE_RUNTIME", Path("qwencode-runtime") / VERSION
    )
)
PATCHELF = Path(shutil.which(os.environ.get("PATCHELF", "patchelf")) or os.environ.get("PATCHELF", "patchelf"))
INTERPRETER = "/opt/qwen/lib/ld-linux-x86-64.so.2"
RPATH = "$ORIGIN/../lib"


def host_node(root: Path = DEFAULT_ROOT) -> Path:
    """Unmodified Node for host tools; bin/node requires the container mount."""
    return root / "node-dist" / f"node-v{NODE_VERSION}-linux-x64/bin/node"


def host_qwen(root: Path = DEFAULT_ROOT) -> list[str]:
    return [str(host_node(root)), str(root / "npm/package/cli-entry.js")]


def install_node(root: Path) -> dict:
    target = root / "bin/node"
    shutil.copy2(host_node(root), target)
    # Set RPATH first: this patchelf version corrupts the pinned ELF's layout
    # when both changes share one invocation, or the interpreter is set first.
    for arguments in [
        ["--force-rpath", "--set-rpath", RPATH],
        ["--set-interpreter", INTERPRETER],
    ]:
        subprocess.run([str(PATCHELF), *arguments, str(target)], check=True)
    return {
        "interpreter": INTERPRETER,
        "dt_rpath": RPATH,
        "original_sha256": sha(host_node(root)),
        "patched_sha256": sha(target),
        "patchelf_sha256": sha(PATCHELF),
    }


def file_hashes(root: Path) -> dict:
    return {
        str(p.relative_to(root)): sha(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and p != root / "manifest.json"
    }


def dynamic_tags(path: Path) -> set[int]:
    """Read the pinned Linux x86-64 ELF's dynamic tags without extra tools."""
    with path.open("rb") as binary:
        header = binary.read(64)
        if header[:6] != b"\x7fELF\x02\x01":
            raise ValueError("Expected little-endian ELF64 Node executable")
        offset = struct.unpack_from("<Q", header, 32)[0]
        size, count = struct.unpack_from("<HH", header, 54)
        for i in range(count):
            binary.seek(offset + i * size)
            kind, _, start, _, _, length, _, _ = struct.unpack(
                "<IIQQQQQQ", binary.read(56)
            )
            if kind == 2:  # PT_DYNAMIC
                binary.seek(start)
                return {
                    tag for tag, _ in struct.iter_unpack("<qQ", binary.read(length))
                }
    raise ValueError("ELF has no dynamic section")


def sha(path: Path) -> str:
    return hashlib.file_digest(path.open("rb"), "sha256").hexdigest()


def integrity(path: Path, expected: str):
    algorithm, digest = expected.split("-", 1)
    actual = base64.b64encode(
        hashlib.file_digest(path.open("rb"), algorithm).digest()
    ).decode()
    if actual != digest:
        raise ValueError(f"Integrity mismatch: {path}")


def download(url: str, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        pending = path.with_suffix(path.suffix + ".pending")
        urllib.request.urlretrieve(url, pending)
        pending.rename(path)


def extract(path: Path, destination: Path):
    if destination.exists():
        return
    destination.mkdir(parents=True)
    with tarfile.open(path) as archive:
        archive.extractall(destination, filter="data")


def dependencies(binary: Path) -> set[Path]:
    result = subprocess.run(["ldd", str(binary)], capture_output=True, text=True)
    if "not found" in result.stdout:
        raise RuntimeError(f"Unresolved dependencies for {binary}: {result.stdout}")
    return {
        Path(p) for p in re.findall(r"(?:=>\s+|^\s+)(/[^\s()]+)", result.stdout, re.M)
    }


def build(root: Path):
    if (root / "manifest.json").exists():
        verify(root)
        return
    downloads = root / "downloads"
    urls = {
        "qwen.tgz": f"https://registry.npmjs.org/@qwen-code/qwen-code/-/qwen-code-{VERSION}.tgz",
        "node.tar.xz": (
            f"https://nodejs.org/dist/v{NODE_VERSION}/"
            f"node-v{NODE_VERSION}-linux-x64.tar.xz"
        ),
        "SHASUMS256.txt": f"https://nodejs.org/dist/v{NODE_VERSION}/SHASUMS256.txt",
        "source.tar.gz": f"https://codeload.github.com/QwenLM/qwen-code/tar.gz/{COMMIT}",
        "acorn.tgz": "https://registry.npmjs.org/acorn/-/acorn-8.15.0.tgz",
    }
    for name, url in urls.items():
        download(url, downloads / name)
    integrity(downloads / "qwen.tgz", NPM_INTEGRITY)
    integrity(downloads / "acorn.tgz", ACORN_INTEGRITY)
    expected_node_sha = next(
        line.split()[0]
        for line in (downloads / "SHASUMS256.txt").read_text().splitlines()
        if line.endswith(f" node-v{NODE_VERSION}-linux-x64.tar.xz")
    )
    if sha(downloads / "node.tar.xz") != expected_node_sha:
        raise ValueError("Node archive SHASUMS256 mismatch")
    if expected_node_sha != PINS["node_archive_sha256"]:
        raise ValueError("Node SHASUMS256 differs from frozen digest")
    for archive, folder in [
        ("qwen.tgz", "npm"),
        ("node.tar.xz", "node-dist"),
        ("source.tar.gz", "upstream"),
        ("acorn.tgz", "acorn"),
    ]:
        extract(downloads / archive, root / folder)
    source = root / "upstream" / f"qwen-code-{COMMIT}"
    for package in [
        root / "npm/package",
        source,
        source / "packages/core",
        source / "packages/cli",
    ]:
        if json.loads((package / "package.json").read_text())["version"] != VERSION:
            raise ValueError(f"Source/npm version mismatch: {package}")
    (root / "lib").mkdir(exist_ok=True)
    (root / "bin").mkdir(exist_ok=True)
    node = host_node(root)
    binaries = [
        node,
        root / "npm/package/opentui-assets/@opentui/core-linux-x64/libopentui.so",
    ]
    libs = set().union(*(dependencies(binary) for binary in binaries))
    for lib in libs:
        shutil.copy2(lib.resolve(), root / "lib" / lib.name)
    # DT_RPATH also covers transitive dlopen dependencies, without changing
    # task subprocesses' library search. execPath remains the Node executable.
    node_elf = install_node(root)
    qwen_script = (
        '#!/bin/sh\nset -eu\nruntime_dir=$(CDPATH= cd -- "$(dirname -- '
        '"$0")/.." && pwd)\nexec "$runtime_dir/bin/node" '
        '"$runtime_dir/npm/package/cli-entry.js" "$@"\n'
    )
    for name, script in [("qwen", qwen_script)]:
        path = root / "bin" / name
        path.write_text(script)
        path.chmod(0o755)
    manifest = {
        "qwen_code_version": VERSION,
        "node_version": NODE_VERSION,
        "npm_integrity": NPM_INTEGRITY,
        "upstream_commit": COMMIT,
        "acorn": {"version": "8.15.0", "integrity": ACORN_INTEGRITY},
        "downloads": urls,
        "node_archive_sha256": expected_node_sha,
        "private_libraries": {lib.name: str(lib.resolve()) for lib in sorted(libs)},
        "node_elf": node_elf,
        "files": file_hashes(root),
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    verify(root)


def verify_files(root: Path) -> dict:
    manifest = json.loads((root / "manifest.json").read_text())
    assert manifest["npm_integrity"] == NPM_INTEGRITY
    assert manifest["upstream_commit"] == COMMIT
    assert manifest["node_version"] == NODE_VERSION
    integrity(root / "downloads/qwen.tgz", NPM_INTEGRITY)
    integrity(root / "downloads/acorn.tgz", ACORN_INTEGRITY)
    if sha(root / "downloads/node.tar.xz") != PINS["node_archive_sha256"]:
        raise ValueError("Node archive differs from frozen digest")
    if sha(root / "npm/package/cli-entry.js") != PINS["cli_entry_sha256"]:
        raise ValueError("CLI source differs from archived run-settings")
    for name, digest in manifest["files"].items():
        if sha(root / name) != digest:
            raise ValueError(f"Runtime hash mismatch: {name}")
    return manifest


def rebuild(root: Path):
    """Explicitly migrate a verified runtime's launcher, preserving source assets."""
    manifest = verify_files(root)
    manifest["node_elf"] = install_node(root)
    manifest["files"] = file_hashes(root)
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    verify(root)


def verify(root: Path, *, quiet: bool = False):
    manifest = verify_files(root)
    node = root / "bin/node"
    if node.open("rb").read(4) != b"\x7fELF":
        raise ValueError("bin/node must be an ELF; run runtime rebuild to migrate")
    metadata = manifest["node_elf"]
    for option, expected in [
        ("--print-interpreter", INTERPRETER),
        ("--print-rpath", RPATH),
    ]:
        actual = subprocess.check_output(
            [str(PATCHELF), option, str(node)], text=True
        ).strip()
        if actual != expected:
            raise ValueError(f"Node {option}: {actual!r} != {expected!r}")
    tags = dynamic_tags(node)
    if 15 not in tags or 29 in tags:  # DT_RPATH / DT_RUNPATH
        raise ValueError("Node requires transitive DT_RPATH, not DT_RUNPATH")
    if metadata["interpreter"] != INTERPRETER or metadata["dt_rpath"] != RPATH:
        raise ValueError("Node ELF metadata differs from container contract")
    if metadata["original_sha256"] != sha(host_node(root)) or metadata[
        "patched_sha256"
    ] != sha(node):
        raise ValueError("Node ELF provenance mismatch")
    for command, expected in [
        ([str(host_node(root))], "v" + NODE_VERSION),
        (host_qwen(root), VERSION),
    ]:
        actual = subprocess.check_output([*command, "--version"], text=True).strip()
        if actual != expected:
            raise ValueError(f"{command} version {actual!r} != {expected!r}")
    result = {
        "root": str(root),
        "manifest_sha256": sha(root / "manifest.json"),
        "files": len(manifest["files"]),
        "verified": True,
    }
    if not quiet:
        print(json.dumps(result))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["build", "rebuild", "verify"])
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(os.environ.get("QWENCODE_RUNTIME", DEFAULT_ROOT)),
    )
    args = parser.parse_args()
    {"build": build, "rebuild": rebuild, "verify": verify}[args.command](
        args.root.resolve()
    )


if __name__ == "__main__":
    main()
