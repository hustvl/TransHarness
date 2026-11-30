"""Export pinned source task definitions from an existing upstream Git checkout."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile


def materialize(manifest: Path, checkout: Path, output: Path):
    tasks = json.loads(manifest.read_text(encoding="utf-8"))["tasks"]
    if output.exists():
        raise FileExistsError(output)
    if not tasks or len({t["name"] for t in tasks}) != len(tasks):
        raise ValueError("Expected unique, nonempty source tasks")
    revisions = {t["git_commit_id"] for t in tasks}
    if len(revisions) != 1:
        raise ValueError("Use one pinned upstream revision per export")
    revision = revisions.pop()
    paths = {}
    for task in tasks:
        path = PurePosixPath(task["registry_path"])
        name = task["name"]
        if path.is_absolute() or ".." in path.parts or PurePosixPath(name).name != name or "\\" in name:
            raise ValueError("Unsafe task path")
        if str(path) in paths:
            raise ValueError("Duplicate upstream task path")
        paths[str(path)] = name
    command = ["git", "-C", str(checkout.resolve(strict=True))]
    actual = subprocess.check_output(command + ["rev-parse", "--verify", revision+"^{commit}"], text=True).strip()
    if actual != revision:
        raise ValueError("Manifest must contain a complete commit hash")
    raw = subprocess.check_output(command + ["archive", "--format=tar", revision, "--", *paths])
    files = []
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        for member in archive:
            if member.isdir():
                continue
            prefix = next((p for p in paths if member.name.startswith(p+"/")), None)
            if prefix is None or not member.isfile():
                raise ValueError("Task archive contains an unexpected path or file type")
            relative = PurePosixPath(member.name[len(prefix)+1:])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("Task archive escapes its directory")
            files.append((Path(paths[prefix]) / str(relative), archive.extractfile(member).read(), member.mode))
    for task in tasks:
        if not any(path == Path(task["name"]) / "task.toml" for path, _, _ in files):
            raise ValueError(f"Missing task.toml: {task['name']}")
    output.mkdir(parents=True)
    hashes = {}
    for relative, data, mode in files:
        path = output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode & 0o777)
        hashes[relative.as_posix()] = hashlib.sha256(data).hexdigest()
    report = {"upstream_commit": revision, "tasks": len(tasks), "files": hashes}
    (output / "source-manifest.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    return {"tasks": len(tasks), "files": len(files), "upstream_commit": revision}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(materialize(args.manifest, args.checkout, args.output), indent=2))


if __name__ == "__main__":
    main()
