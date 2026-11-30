"""Select the source reader without changing the native event representation."""
from pathlib import Path

from transharness.runtime import trajectory
from transharness.trajectories import qwen_code, terminus_2, zcode

READERS = {"mini-swe": trajectory, "qwen-code": qwen_code,
           "terminus-2": terminus_2, "zcode": zcode}
PROFILE_FILE = "source-harness.txt"
INSTRUCTION_FILE = "instruction.md"


def profile(directory: Path) -> str:
    marker = directory / PROFILE_FILE
    name = marker.read_text(encoding="utf-8").strip() if marker.is_file() else "mini-swe"
    if name not in READERS:
        raise ValueError(f"Unsupported source harness: {name}")
    return name


def read(path: Path):
    reader = READERS[profile(path.parent)]
    data = reader.read(path)
    if reader is not trajectory:
        reader.task_text(data)  # A captured instruction is required for review.
    return reader, data


def copy_record(source: Path, destination: Path, *, name="trajectory.json") -> list[Path]:
    """Copy a trajectory and its sidecars into a new record directory."""
    import shutil

    reader, data = read(source)
    reader.steps(data)
    destination.mkdir(parents=True)
    files = [(source, destination / name)]
    for filename in ("run-settings.json", PROFILE_FILE, INSTRUCTION_FILE):
        sidecar = source.with_name(filename)
        if sidecar.is_file():
            files.append((sidecar, destination / filename))
        elif filename == "run-settings.json" and reader is trajectory:
            raise FileNotFoundError(sidecar)
    for original, target in files:
        shutil.copyfile(original, target)
    return [target for _, target in files]
