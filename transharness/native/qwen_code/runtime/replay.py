"""Replay an ATIF trajectory in the same private-Node event/VM implementation."""

import argparse
import os
import json
from pathlib import Path
import subprocess

from .runtime import DEFAULT_ROOT, host_node
from .trajectory import read


def replay(
    trajectory: dict | Path, manifest: Path | None = None, runtime: Path = DEFAULT_ROOT
) -> dict:
    record = read(trajectory) if isinstance(trajectory, Path) else trajectory
    result = subprocess.run(
        [str(host_node(runtime)), str(Path(__file__).with_suffix(".mjs"))],
        input=json.dumps(
            {
                "trajectory": record,
                "manifest": str(manifest.resolve()) if manifest else None,
            }
        ),
        env={**os.environ, "QWENCODE_RUNTIME": str(runtime.resolve())},
        text=True,
        capture_output=True,
        timeout=120,
    )
    if result.returncode:
        raise ValueError(result.stderr.strip())
    return json.loads(result.stdout)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trajectory", type=Path)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(replay(args.trajectory, args.manifest), ensure_ascii=False, indent=2)
    )
