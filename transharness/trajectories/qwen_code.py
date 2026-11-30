"""Read native Qwen records through its JavaScript evolution workflow's reader."""
from pathlib import Path


def read(path):
    from transharness.native.qwen_code.runtime.trajectory import read as native_read

    data = native_read(Path(path))
    agent = data.get("agent") or {}
    if agent.get("name") != "qwen-code" or agent.get("version") != "0.26.5":
        raise ValueError("Expected native Qwen Code 0.26.5 records")
    return data


def steps(data):
    from transharness.native.qwen_code.runtime.trajectory import steps as native_steps

    return native_steps(data)


def task_text(data):
    from transharness.native.qwen_code.construction.traj import task_of

    return task_of(data)


def replay(runtime, trajectory):
    raise ValueError("Use transharness.native.qwen_code.runtime.replay for native JavaScript plugins")
