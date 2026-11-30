import json

import pytest

from transharness.evaluate import summarize_job


def test_score_requires_complete_scored_runs(tmp_path):
    outcomes = [(1, None), (0, None), (None, {"type": "EnvironmentError"})]
    for trial, (reward, error) in enumerate(outcomes):
        case = tmp_path / str(trial)
        case.mkdir()
        (case / "result.json").write_text(json.dumps({"verifier_result": {"rewards": {"reward": reward}},
                                                      "exception_info": error, "task_name": "fixture",
                                                      "trial_name": str(trial)}))
    assert summarize_job(tmp_path, attempts=3, tasks={"fixture"}) == {
        "expected": 3, "scored": 2, "solved": 1, "execution_errors": 1, "complete": False,
        "success_rate": None,
    }


@pytest.mark.parametrize("matching_path", [True, False])
def test_namespaced_runner_result_requires_the_expected_task_path(tmp_path, matching_path):
    tasks = tmp_path / "tasks"
    result_path = (tasks if matching_path else tmp_path / "other") / "cancel-async-tasks"
    trial = tmp_path / "trial"
    trial.mkdir()
    (trial / "result.json").write_text(json.dumps({
        "task_name": "terminal-bench/cancel-async-tasks",
        "task_id": {"path": str(result_path)},
        "trial_name": "cancel-async-tasks-trial",
        "verifier_result": {"rewards": {"reward": 0}},
    }))
    score = summarize_job(tmp_path, 1, {"cancel-async-tasks"}, task_directory=tasks)
    assert score["complete"] == matching_path
    assert score["scored"] == int(matching_path)
    assert score["execution_errors"] == int(not matching_path)
    assert score["success_rate"] == (0.0 if matching_path else None)
