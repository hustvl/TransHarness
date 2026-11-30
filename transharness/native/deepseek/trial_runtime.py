"""Prepare mounts for the pinned DeepSeek Harness in Docker trials."""
from pathlib import Path
import shutil

from .run import HERE, validate


def prepare(checkout, node, sdk, output):
    checkout, binary = validate(Path(checkout), None, node)
    sdk = Path(sdk).resolve(strict=True)
    if not (sdk / "deepseek_harness/__init__.py").is_file():
        raise ValueError("SDK directory must contain deepseek_harness and its Python dependencies")
    output.mkdir(parents=True, exist_ok=False)
    (output / "repo").mkdir()
    shutil.copyfile(HERE / "baseline.patch.yml", output / "baseline.patch.yml")
    launcher = output / "dsh-source"
    launcher.write_text(
        "#!/bin/sh\nset -eu\ncd /opt/transharness-dsh-source/repo\n"
        'exec /opt/transharness-node --import ./node_modules/tsx/dist/esm/index.mjs apps/cli/src/bin.ts "$@"\n',
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    return checkout, binary, sdk


def trial_mounts(directory, checkout, binary, sdk):
    return [
        (directory, "/opt/transharness-dsh-source"),
        (checkout, "/opt/transharness-dsh-source/repo"),
        (binary, "/opt/transharness-node"),
        (sdk, "/opt/dsh-minimal"),
    ]
