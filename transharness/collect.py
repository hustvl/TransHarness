"""Collect baseline executions for an evolution set."""
import argparse
import json
from pathlib import Path
import subprocess

from transharness.data.import_runs import import_runs
from transharness.evaluation.entry import RUNNERS, add_arguments, run_job


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    parser.add_argument("--task-manifest", type=Path, help="The evolution set's tasks.json")
    parser.add_argument("--job", type=Path, help="Index an existing scored job")
    args = parser.parse_args()
    args.bundle = None
    try:
        if args.job:
            if not args.task_manifest or args.run:
                raise ValueError("--job requires --task-manifest and indexes an existing job")
            result = import_runs(args.job, args.output, args.task_manifest, args.attempts,
                                 harness=args.harness, task_directory=args.tasks)
        else:
            scored = (args.runner or ("workspace" if args.cwd else RUNNERS[args.harness])) != "workspace"
            if scored and args.run:
                if not args.task_manifest or not args.tasks:
                    raise ValueError("Scored source collection requires --tasks and --task-manifest")
                expected = {row["name"] for row in json.loads(args.task_manifest.read_text())["tasks"]}
                discovered = {path.parent.name for path in args.tasks.glob("*/task.toml")}
                if not expected or expected != discovered:
                    raise ValueError("The task directory must match the evolution-set manifest")
            result = run_job(args)
            if scored and args.run:
                archive = args.output / "archive"
                result["archive"] = str(archive)
                result["records"] = import_runs(Path(result["job"]), archive, args.task_manifest,
                                                args.attempts, harness=args.harness, task_directory=args.tasks)
        print(json.dumps(result, ensure_ascii=False))
        if args.run and result.get("records", {}).get("execution_errors"):
            parser.exit(2, "Source collection has incomplete trials. See the local archive and runner logs.\n")
    except (OSError, ValueError, KeyError, ImportError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
