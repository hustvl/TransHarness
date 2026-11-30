"""File/provenance helpers and the Docker group boundary."""

import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess

REPO = Path(__file__).resolve().parents[4]
PACKAGE = Path(__file__).parent
HARNESS = PACKAGE.parent / "runtime"
ARCHIVE = Path("source-archive")
DEFAULT_IMAGE = "transharness-worker:latest"
SLOTS = ("agent_loop", "observation", "tools", "completion")
CANDIDATE_FILES = (
    "diagnosis.md",
    "defect.json",
    "proposal.json",
    "patch.mjs",
    "intervention.txt",
    "notes.md",
    "review.md",
    "review.json",
)
SESSION_SECONDS = 10800


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)


def docker(arguments, **kwargs):
    return subprocess.run(
        ["sg", "docker", "-c", shlex.join(["docker", *map(str, arguments)])], **kwargs
    )


def mount(source, destination, writable=False):
    return [
        "--mount",
        f"type=bind,src={Path(source).resolve()},dst={destination}"
        + ("" if writable else ",readonly"),
    ]


def snapshot(source, target, names=CANDIDATE_FILES):
    target.mkdir(parents=True, exist_ok=False)
    descriptor = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in names:
            try:
                fd = os.open(
                    name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor
                )
            except FileNotFoundError:
                continue
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError(f"not regular: {name}")
                (target / name).write_bytes(stream.read())
    finally:
        os.close(descriptor)


def code_files():
    package = REPO / "transharness"
    return sorted(p for p in package.rglob("*")
                  if p.is_file() and "__pycache__" not in p.parts)


def code_hashes():
    return {str(p.relative_to(REPO)): sha(p) for p in code_files()}


def freeze_code(root):
    for p in code_files():
        dest = root / "code" / p.relative_to(REPO)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)



def verify_frozen(root):
    manifest = json.loads((root / "manifest.json").read_text())
    for rel, digest in manifest["code_sha256"].items():
        if sha(root / "code" / rel) != digest:
            raise ValueError(f"frozen code differs: {rel}")
    for rel, digest in manifest["input_sha256"].items():
        if sha(root / rel) != digest:
            raise ValueError(f"frozen input differs: {rel}")
    return manifest
