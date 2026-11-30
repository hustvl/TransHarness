"""Utilities for the released independent evolution set."""
from pathlib import Path


def result_task_name(result, expected, *, task_directory: Path | None = None):
    """Map a runner's namespaced name to its verified local task folder."""
    name = result.get("task_name")
    if not isinstance(name, str):
        return None
    if name in expected:
        return name
    if "/" not in name:
        return None
    slug = name.rsplit("/", 1)[-1]
    task_id = result.get("task_id")
    path = task_id.get("path") if isinstance(task_id, dict) else None
    if slug not in expected or not isinstance(path, str) or Path(path).name != slug:
        return None
    if task_directory is not None and Path(path).resolve() != (task_directory / slug).resolve():
        return None
    return slug
