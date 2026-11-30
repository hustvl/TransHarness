"""Copy runner logs and restore complete Events from their linear encoding."""

import json
from pathlib import Path
import shutil


def copy_logs(source: Path, destination: Path):
    """Exclude only qwen-evo/<session>/lock directories, keeping other errors."""
    source = Path(source)

    def ignore(directory, names):
        relative = Path(directory).relative_to(source)
        if (
            len(relative.parts) >= 2
            and relative.parts[-2] == "qwen-evo"
            and "lock" in names
            and (Path(directory) / "lock").is_dir()
        ):
            return ["lock"]
        return []

    shutil.copytree(source, destination, dirs_exist_ok=True, ignore=ignore)


def read_events(path: Path) -> list[dict]:
    records = [
        json.loads(line)
        for line in path.with_name("records.jsonl").read_text().splitlines()
    ]
    events = []
    previous_length = 0
    for line in path.read_text().splitlines():
        event = json.loads(line)
        length = event.pop("historyLength")
        if (
            "history" in event
            or type(length) is not int
            or not previous_length <= length <= len(records)
        ):
            raise ValueError("Invalid event historyLength or embedded history")
        event["history"] = records[:length]
        events.append(event)
        previous_length = length
    return events
