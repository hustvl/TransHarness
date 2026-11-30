"""Evaluate a baseline or evolved harness on target tasks."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

from transharness.data import result_task_name
from transharness.evaluation.entry import add_arguments, run_job
from transharness.runtime.support import write_json


def summarize_job(job, attempts, tasks, *, task_directory=None):
    expected = len(tasks) * attempts
    counts = Counter()
    trials = set()
    successes = scored = failures = 0
    for path in job.glob("*/result.json"):
        result = json.loads(path.read_text(encoding="utf-8"))
        reward = ((result.get("verifier_result") or {}).get("rewards") or {}).get("reward")
        name = result_task_name(result, tasks, task_directory=task_directory)
        trial = result.get("trial_name")
        if name is None or not trial or trial in trials or result.get("exception_info") or reward not in (0, 1):
            failures += 1
        else:
            successes += int(reward)
            scored += 1
            counts[name] += 1
            trials.add(trial)
    complete = failures == 0 and all(counts[name] == attempts for name in tasks)
    return {"expected": expected, "scored": scored, "solved": successes,
            "execution_errors": failures, "complete": complete,
            "success_rate": successes / expected if complete else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    parser.add_argument("--bundle", type=Path, help="Generated or released strategy collection")
    args = parser.parse_args()
    try:
        result = run_job(args)
        if result.get("launched"):
            tasks = json.loads((args.output / "inputs.json").read_text(encoding="utf-8"))["tasks"]
            result["score"] = summarize_job(Path(result["job"]), args.attempts, set(tasks),
                                            task_directory=args.tasks)
            write_json(args.output / "score.json", result["score"])
        print(json.dumps(result, ensure_ascii=False))
        if result.get("score") and not result["score"]["complete"]:
            parser.exit(2, "Evaluation has incomplete trials. See score.json and the runner logs.\n")
    except (OSError, ValueError, KeyError, ImportError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
