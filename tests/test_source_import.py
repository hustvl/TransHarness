import json

import pytest

from transharness.data.import_runs import import_runs
from transharness.evaluate import summarize_job
from transharness.evolution.pairing import prepare
from transharness.evolution.session import prepare as prepare_construction


@pytest.mark.parametrize(("task", "metadata", "repositories", "namespace"), [
    ("instance_owner__project-" + "a" * 40, {}, {"owner/project", "project"}, ""),
    ("sort_records", {"org": "owner", "repo": "project"}, {"owner/project", "project"}, "suite/"),
    ("sum_values", {}, set(), ""),
])
def test_runner_output_connects_to_construction(tmp_path, task, metadata, repositories, namespace):
    job = tmp_path / "job"
    tasks = tmp_path / "tasks.json"
    tasks.write_text(json.dumps({"tasks": [{"name": task, **metadata}]}))
    for i, reward in enumerate([1, 0, 0]):
        p = job / f"trial-{i}"
        (p / "agent").mkdir(parents=True)
        (p / "result.json").write_text(json.dumps({"task_name": namespace + task, "trial_name": p.name,
            "task_id": {"path": str(tmp_path / "tasks" / task)},
            "verifier_result": {"rewards": {"reward": reward}}, "exception_info": None}))
        (p / "agent/trajectory.json").write_text(json.dumps({"schema_version": "ATIF-v1.7", "steps": []}))
        (p / "agent/mini-swe-agent.trajectory.json").write_text(json.dumps({"info": {
            "config": {"agent": {}, "model": {"model_name": "example/model"}}, "exit_status": "Submitted"}}))
    task_directory = tmp_path / "tasks"
    other_directory = tmp_path / "other"
    (task_directory / task).mkdir(parents=True)
    (other_directory / task).mkdir(parents=True)
    with pytest.raises(ValueError, match="outside the evolution set"):
        import_runs(job, tmp_path / "wrong", tasks, task_directory=other_directory)
    assert not (tmp_path / "wrong").exists()
    assert summarize_job(job, 3, {task}, task_directory=other_directory)["scored"] == 0

    archive = tmp_path / "archive"
    assert import_runs(job, archive, tasks, task_directory=task_directory)["trials"] == 3
    assert summarize_job(job, 3, {task}, task_directory=task_directory)["scored"] == 3
    if namespace:
        index = archive / "index.jsonl"
        rows = [json.loads(line) for line in index.read_text().splitlines()]
        del rows[0]["overlay_role"]
        index.write_text("".join(json.dumps(row) + "\n" for row in rows))
    baseline = tmp_path / "baseline.json"
    baseline.write_text('{"model_config":{"model_name":"example/model"}}')
    selection = tmp_path / "pairs"
    assert prepare(archive, selection, baseline)["all_pairs"] == 2
    construction = tmp_path / "construction"
    prepare_construction(construction, ["pair-0001"], selection=selection, archive=archive)
    corpus = json.loads((construction / "pair-0001/checker-corpus.json").read_text())
    assert set(corpus["forbidden"]) == {task, *repositories}
    with pytest.raises(ValueError, match="repetitions"):
        import_runs(job, tmp_path / "incomplete", tasks, attempts=2)
    assert not (tmp_path / "incomplete").exists()


def test_native_zcode_output_can_be_collected(tmp_path):
    job = tmp_path / "job"
    trial = job / "trial-0"
    agent = trial / "agent"
    agent.mkdir(parents=True)
    (trial / "result.json").write_text(json.dumps({
        "task_name": "task", "trial_name": trial.name, "verifier_result": {"rewards": {"reward": 1}},
    }))
    (agent / "trajectory.json").write_text(json.dumps({
        "schema_version": "ATIF-v1.7", "agent": {"name": "zcode-evolution"},
        "steps": [{"step_id": 1, "source": "agent", "message": "Finished", "extra": {"stopReason": "stop"}}],
    }))
    (agent / "native-run.json").write_text('{"observationContract":"atif-observable-v1","events":[]}')
    task_manifest = tmp_path / "tasks.json"
    task_manifest.write_text('{"tasks":[{"name":"task"}]}')
    task = tmp_path / "tasks/task"
    task.mkdir(parents=True)
    (task / "instruction.md").write_text("Verify the requested behavior.")
    archive = tmp_path / "archive"
    outcome = import_runs(job, archive, task_manifest, attempts=1, harness="zcode", task_directory=task.parent)
    assert outcome == {"tasks": 1, "trials": 1, "execution_errors": 0}
    collected = archive / trial.name / "agent"
    assert (collected / "instruction.md").read_text() == "Verify the requested behavior."
    assert (collected / "native-run.json").read_bytes() == (agent / "native-run.json").read_bytes()


def test_dsh_native_history_uses_imported_canonical_task_names(tmp_path):
    from transharness.native.deepseek.construction.agent_check import Corpus
    from transharness.native.deepseek.construction.history import archived_attempts

    task = "sort_records"
    tasks = tmp_path / "tasks.json"
    tasks.write_text(json.dumps({"tasks": [{"name": task, "org": "owner", "repo": "project"}]}))
    job = tmp_path / "job"
    originals = []
    for i, reward in enumerate([1, 0, 0]):
        trial = job / f"trial-{i}"
        agent = trial / "agent"
        agent.mkdir(parents=True)
        result = trial / "result.json"
        result.write_text(json.dumps({"task_name": "suite/" + task, "trial_name": trial.name,
            "task_id": {"path": str(tmp_path / "tasks" / task)},
            "verifier_result": {"rewards": {"reward": reward}}, "exception_info": None}))
        originals.append(result.read_bytes())
        (agent / "trajectory.json").write_text('{}')
        (agent / "instruction.md").write_text("Sort the records.")
        (agent / "notifications.jsonl").write_text('{"type":"turnStarted"}\n')
    archive = tmp_path / "archive"
    import_runs(job, archive, tasks, harness="deepseek-harness")
    assert set(archived_attempts(archive)) == {task}
    corpus = Corpus(archive, tasks)
    assert {p["task"] for p in corpus.labels["pairs"]} == {task}
    assert len(corpus.labels["pairs"]) == 2
    for i, original in enumerate(originals):
        assert (archive / f"trial-{i}/result.json").read_bytes() == original
    rows = [json.loads(line) for line in (archive / "index.jsonl").read_text().splitlines()]
    rows[0]["overlay_role"] = "historical"
    rows[1]["exception"] = {"type": "error"}
    (archive / "index.jsonl").write_text(''.join(json.dumps(row) + '\n' for row in rows))
    assert [r["case"] for r in archived_attempts(archive)[task]] == [str(archive / "trial-2")]


def test_native_qwen_collection_retains_exact_run_settings(tmp_path):
    job = tmp_path / "job"
    agent = job / "trial-0/agent"
    agent.mkdir(parents=True)
    (agent.parent / "result.json").write_text(json.dumps({"task_name": "task", "trial_name": "trial-0",
        "verifier_result": {"rewards": {"reward": 1}}, "exception_info": None}))
    (agent / "trajectory.json").write_text(json.dumps({"schema_version": "ATIF-v1.7",
        "agent": {"name": "qwen-code", "version": "0.26.5"}, "steps": [
            {"step_id": 1, "source": "user", "message": "Exact native context."}]}))
    (agent / "instruction.md").write_text("Task instruction.")
    settings = '{"settings":{"general":{"chatRecording":true}},"cli_args":["--yolo"]}\n'
    (agent / "run-settings.json").write_text(settings)
    tasks = tmp_path / "tasks.json"
    tasks.write_text('{"tasks":[{"name":"task"}]}')
    archive = tmp_path / "archive"
    import_runs(job, archive, tasks, attempts=1, harness="qwen-code")
    assert (archive / "trial-0/agent/run-settings.json").read_text() == settings
