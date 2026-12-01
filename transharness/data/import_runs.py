"""Index locally collected scored executions for harness construction."""
import argparse
import json
from pathlib import Path
import shutil

from transharness.data import result_task_name
from transharness.runtime.trajectory import read, steps
from transharness.trajectories.profile import INSTRUCTION_FILE, PROFILE_FILE, READERS


def import_runs(job: Path, output: Path, tasks: Path, attempts: int = 3, *, harness="mini-swe",
                task_directory: Path | None = None):
    job = job.resolve(strict=True)
    if output.exists():
        raise FileExistsError(output)
    if attempts < 1:
        raise ValueError("attempts must be positive")
    reader = READERS.get(harness)
    if reader is None and harness != "deepseek-harness":
        raise ValueError(f"Unsupported source harness: {harness}")
    task_metadata = {task["name"]: {
        field: task[field].strip()
        for field in ("org", "repo")
        if isinstance(task.get(field), str) and task[field].strip()
    } for task in json.loads(tasks.read_text(encoding="utf-8"))["tasks"]}
    expected = set(task_metadata)
    task_directory = task_directory.resolve(strict=True) if task_directory else None
    records, prepared, counts, names = [], [], {}, set()
    for result_path in sorted(job.glob("*/result.json")):
        result = json.loads(result_path.read_text())
        task = result_task_name(result, expected, task_directory=task_directory)
        trial = result["trial_name"]
        if task is None:
            raise ValueError(f"Task is outside the evolution set: {result.get('task_name')}")
        if trial in names or not trial or Path(trial).name != trial or "\\" in trial or trial in {".", ".."}:
            raise ValueError("Expected unique, safe trial names")
        names.add(trial)
        counts[task] = counts.get(task, 0) + 1
        agent = result_path.parent / "agent"
        trajectory = agent / "trajectory.json"
        native = agent / "mini-swe-agent.trajectory.json"
        instruction = agent / INSTRUCTION_FILE
        rewards = (result.get("verifier_result") or {}).get("rewards") or {}
        reward = rewards.get("reward")
        exception = result.get("exception_info")
        if reward not in (0, 1) and not exception:
            raise ValueError(f"Missing binary verifier outcome for {trial}")
        records.append({"task": task, "trial": trial, "reward": reward,
                        "exception": exception, "overlay_role": "canonical",
                        "path": f"{trial}/agent/trajectory.json", **task_metadata[task]})
        if exception:
            continue  # Keep the outcome in the index without importing a partial record.
        converted_trajectory = None
        if harness != "mini-swe" and not instruction.is_file():
            candidate = (task_directory / task / INSTRUCTION_FILE).resolve() if task_directory else None
            if not candidate or not candidate.is_relative_to(task_directory) or not candidate.is_file():
                raise ValueError(f"Missing the exact task instruction for {trial}; supply the original task directory")
            instruction = candidate
        if harness == "mini-swe":
            raw = json.loads(native.read_text(encoding="utf-8"))
            if trajectory.is_file():
                steps(read(trajectory))
            else:
                from pier.agents.installed.mini_swe_agent import convert_mini_swe_agent_to_atif

                converted_trajectory = convert_mini_swe_agent_to_atif(raw, trial).to_json_dict()
                steps(converted_trajectory)
            info = raw["info"]
            config = info["config"]
            settings = {"config": config, "agent_config": config["agent"],
                        "model_config": config["model"], "exit_status": info.get("exit_status")}
        elif harness == "deepseek-harness":
            from transharness.native.deepseek.construction.trajectory import notification_events

            if not trajectory.is_file() or not notification_events(agent / "notifications.jsonl"):
                raise ValueError(f"Missing native DeepSeek Harness events for {trial}")
            settings = None
        else:
            data = reader.read(trajectory)
            if instruction.parent != agent:
                data["_transharness_task_instruction"] = instruction.read_text(encoding="utf-8")
            reader.task_text(data)
            reader.steps(data)
            settings = None
            if harness == "qwen-code":
                settings = json.loads((agent / "run-settings.json").read_text())
        prepared.append((trial, trajectory, native, settings, result_path, instruction, converted_trajectory))
    if set(counts) != expected or any(n != attempts for n in counts.values()):
        raise ValueError("The job must contain exactly the requested repetitions of every source task; resolve incomplete or duplicate trials first")
    output.mkdir(parents=True)
    for trial, trajectory, native, settings, result_path, instruction, converted in prepared:
        dest = output / trial / "agent"
        dest.mkdir(parents=True)
        target = dest / "trajectory.json"
        if converted is None:
            shutil.copyfile(trajectory, target)
        else:
            target.write_text(json.dumps(converted, ensure_ascii=False) + "\n", encoding="utf-8")
        if harness == "mini-swe":
            shutil.copyfile(native, dest / native.name)
            (dest / "run-settings.json").write_text(json.dumps(settings, indent=2)+"\n")
        else:
            shutil.copyfile(instruction, dest / INSTRUCTION_FILE)
            (dest / PROFILE_FILE).write_text(harness + "\n", encoding="utf-8")
            if harness == "deepseek-harness":
                shutil.copyfile(trajectory.with_name("notifications.jsonl"), dest / "notifications.jsonl")
                shutil.copyfile(result_path, dest.parent / "result.json")
            if harness == "qwen-code":
                shutil.copyfile(trajectory.with_name("run-settings.json"), dest / "run-settings.json")
            if harness == "zcode" and (trajectory.parent / "native-run.json").is_file():
                shutil.copyfile(trajectory.parent / "native-run.json", dest / "native-run.json")
    (output / "index.jsonl").write_text("".join(json.dumps(r)+"\n" for r in records))
    return {"tasks": len(counts), "trials": len(records),
            "execution_errors": sum(bool(r["exception"]) for r in records)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tasks", type=Path, required=True, help="evolution-set/tasks.json")
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--harness", choices=(*READERS, "deepseek-harness"), default="mini-swe")
    args = parser.parse_args()
    print(json.dumps(import_runs(args.job, args.output, args.tasks, args.attempts, harness=args.harness), indent=2))


if __name__ == "__main__":
    main()
