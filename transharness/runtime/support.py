"""File integrity, session accounting, and isolated execution utilities."""
import hashlib
import json
import os
from pathlib import Path
import stat
DEFAULT_IMAGE = "transharness-worker:latest"

def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)

def sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def snapshot(source: Path, target: Path, *, names):
    """Only protocol files, opened relative to a trusted directory without following links."""
    target.mkdir(parents=True, exist_ok=False)
    descriptor = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in names:
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
            except FileNotFoundError:
                continue
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError(f"artifact is not a regular file: {name}")
                (target / name).write_bytes(stream.read())
    finally:
        os.close(descriptor)

def docker_arguments():
    return ["--rm", "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--pids-limit=128", "--memory=1g", "--cpus=1", "--user", f"{os.getuid()}:{os.getgid()}",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=128m"]

def mount(source: Path, destination: str, *, writable=False):
    return ["--mount", f"type=bind,src={source},dst={destination}" + ("" if writable else ",readonly")]

def usage(messages: list[dict]) -> dict:
    totals = {}
    for message in messages:
        response = message.get("extra", {}).get("response", {})
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = (response.get("usage") or {}).get(key)
            if isinstance(value, int):
                totals[key] = totals.get(key, 0) + value
    return totals
