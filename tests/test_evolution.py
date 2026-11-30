"""The intervention checker: defect validation, gate, contract, replay and the load-only report."""

import json
import os

from pathlib import Path

import pytest

from transharness.evolution.check import check, report

from transharness.evolution.session import copy_regular, instruction

ARCHIVE = Path(os.environ.get("TRANSHARNESS_TEST_ARCHIVE", "data/source-trajectories"))

pytestmark = pytest.mark.skipif(not ARCHIVE.is_dir(), reason="archived Mini runs are not present")

def corpus():
    index = [json.loads(line) for line in (ARCHIVE / "index.jsonl").read_text().splitlines()]
    path = lambda r: str(ARCHIVE / r["trial"] / "agent" / "trajectory.json")
    by_task = {}
    for r in index:
        by_task.setdefault(r["task"], []).append(r)
    mixed = [runs for runs in by_task.values() if {0, 1} <= {r["reward"] for r in runs}]
    pair = lambda runs: {"winner": path(next(r for r in runs if r["reward"])),
                         "loser": path(next(r for r in runs if not r["reward"]))}
    own = pair(mixed[0])
    unsolved = [path(r) for runs in by_task.values() if not any(r["reward"] for r in runs) for r in runs][:2]
    return {"own": {"win": own["winner"], "lose": own["loser"]}, "other_pairs": [pair(mixed[1])],
            "unsolved": unsolved, "forbidden": ["element-web", "navidrome"]}

TEXT = "Before you stop, re-run the check that covers your change and read its summary."

SOURCE = '''from transharness.runtime.api import Plugin, Effect

class Candidate(Plugin):
    def __init__(self):
        super().__init__("rerun-before-stop", "{slot}", {text!r})

    def on_event(self, event):
        if {condition}:
            return Effect("message", self.intervention)
        return None

def create():
    return Candidate()
'''

def write(out: Path, *, slot="completion", condition='event.phase == "before_submit"', text=TEXT, steps=(0, 0),
          variant="rerun-before-stop"):
    out.mkdir(exist_ok=True)
    (out / "diagnosis.md").write_text("diagnosis")
    (out / "defect.json").write_text(json.dumps({
        "transferable": True, "task_specific_error": "x",
        "defect": {"situation": "s", "wrong_action": "w", "should": "c"},
        "target_module": slot, "wrong_action_steps": list(steps), "harness_source": {"kind": "none"}}))
    (out / "proposal.json").write_text(json.dumps({"candidate_variant": variant, "target_module": slot,
                                                   "trigger": "t", "hypothesis": "h"}))
    (out / "intervention.txt").write_text(text + "\n")
    (out / "patch.py").write_text(SOURCE.format(slot=slot, text=text, condition=condition))
    return out

def test_loadable_patch_reports_only_loading_and_own_losing_run(tmp_path):
    result = check(write(tmp_path / "out"), corpus())
    assert result["stage"] == "replayed" and not result["violations"]
    assert result["lose_fires"] and result["unsolved"]["n"] == 2
    shown = report(result)
    assert "submit command" in shown and "It can be loaded" in shown
    assert "never-solved" not in shown and "other" not in shown

def test_safety_violation_is_reported(tmp_path):
    # An observation message after a failed result breaks the slot's contract.
    out = write(tmp_path / "out", slot="observation", condition='event.phase == "after_action"')
    result = check(out, corpus())
    assert result["stage"] == "replay_reject" and any("failed" in v for v in result["violations"])
    assert "safety violations (must be none): \n" in report(result)

@pytest.mark.parametrize("change, stage", [
    (lambda out: (out / "intervention.txt").write_text("different words\n"), "contract_reject"),
    (lambda out: (out / "patch.py").write_text((out / "patch.py").read_text().replace("re-run", "element-web re-run")),
     "gate_reject"),
    (lambda out: (out / "defect.json").write_text(json.dumps({**json.loads((out / "defect.json").read_text()),
                                                               "wrong_action_steps": [0, 100000]})), "defect_reject"),
    (lambda out: (out / "patch.py").unlink(), "incomplete"),
    (lambda out: (out / "defect.json").write_text(json.dumps({**json.loads((out / "defect.json").read_text()),
                                                               "harness_source": {"kind": "prompt"}})), "defect_reject"),
    (lambda out: (out / "defect.json").write_text(json.dumps({**json.loads((out / "defect.json").read_text()),
                                                               "harness_source": {"kind": "mechanism"}})), "defect_reject"),
    (lambda out: (out / "defect.json").write_text(json.dumps({**json.loads((out / "defect.json").read_text()),
                                                               "harness_source": {"kind": "mechanism", "harness_ref": "30 s",
                                                                                  "steps": [100000]}})), "defect_reject"),
    (lambda out: (out / "defect.json").write_text(json.dumps({**json.loads((out / "defect.json").read_text()),
                                                               "harness_source": {"kind": "instruction", "harness_ref": "x",
                                                                                  "steps": []}})), "replayed"),
    (lambda out: (out / "defect.json").write_text(json.dumps({**json.loads((out / "defect.json").read_text()),
                                                               "harness_source": {"kind": "absence", "harness_ref": "x",
                                                                                  "steps": []}})), "defect_reject"),
    (lambda out: (out / "defect.json").write_text(json.dumps({**json.loads((out / "defect.json").read_text()),
                                                               "harness_source": {"kind": "absence", "harness_ref": "x",
                                                                                  "steps": [0]}})), "replayed"),
    (lambda out: (out / "defect.json").write_text('{"transferable": false, "why_not": "chance"}'),
     "no_transferable_defect"),
])
def test_rejections(tmp_path, change, stage):
    out = write(tmp_path / "out")
    change(out)
    assert check(out, corpus())["stage"] == stage

def test_session_seed_skips_links_and_rework_extends_author_instruction(tmp_path):
    source = tmp_path / "out"
    source.mkdir()
    (source / "notes.md").write_text("notes")
    (source / "link").symlink_to("/etc/passwd")
    copy_regular(source, tmp_path / "seed")
    assert [p.name for p in (tmp_path / "seed").iterdir()] == ["notes.md"]
    assert instruction("rework").startswith(instruction("author")) and "# Rework" in instruction("rework")

def test_reader_pages_fit_one_mini_observation(tmp_path):
    import subprocess
    import sys
    index = [json.loads(line) for line in (ARCHIVE / "index.jsonl").read_text().splitlines()]
    longest = max(index, key=lambda r: (ARCHIVE / r["trial"] / "agent" / "trajectory.json").stat().st_size)
    for side in ("win", "lose"):
        (tmp_path / side).mkdir()
        (tmp_path / side / "trajectory.json").symlink_to(ARCHIVE / longest["trial"] / "agent" / "trajectory.json")
    run = lambda *a: subprocess.run([sys.executable, "-m", "transharness.evolution.traj", *a, "--pair", str(tmp_path)],
                                    capture_output=True, text=True, check=True).stdout
    assert all(len(run(*command)) < 10000 for command in (("task",), ("list", "lose"), ("show", "lose", "0"),
                                                          ("grep", "lose", "e")))
    assert "next page: traj list lose --from 40" in run("list", "lose")

def test_task_is_the_part_inserted_into_the_harness_template():
    from transharness.evolution.traj import task_of
    for record in [json.loads(line) for line in (ARCHIVE / "index.jsonl").read_text().splitlines()]:
        trajectory = json.loads((ARCHIVE / record["trial"] / "agent" / "trajectory.json").read_text())
        before, after = trajectory["agent"]["extra"]["agent_config"]["instance_template"].split("{{task}}")
        task = task_of(trajectory)
        message = next(s["message"] for s in trajectory["steps"] if s["source"] == "user")
        assert message.startswith(before + task) and "Recommended Workflow" not in task
        assert message[len(before + task):].startswith(after[:after.index("{{")])

def test_reference_describes_the_installed_harness_and_carries_its_source(tmp_path):
    import yaml
    import minisweagent
    from minisweagent.environments.local import LocalEnvironmentConfig
    from transharness.evolution.session import write_reference
    write_reference(tmp_path / "reference", author_instruction=None)
    reference = tmp_path / "reference"
    upstream = Path(minisweagent.__file__).parent
    for path in upstream.rglob("*.py"):
        if "__pycache__" not in path.parts:
            assert (reference / "minisweagent" / path.relative_to(upstream)).read_bytes() == path.read_bytes()
    assert (reference / "minisweagent" / "LICENSE.md").is_file()
    harness = (reference / "harness.md").read_text()
    config = yaml.safe_load((upstream / "config" / "mini.yaml").read_text())
    assert minisweagent.__version__ == "2.4.6" and LocalEnvironmentConfig().timeout == 30
    assert config["agent"]["system_template"].strip() in harness
    assert all(f"`{k}={v}`" in harness for k, v in config["environment"]["env"].items())
    assert all(s in config["model"]["observation_template"] for s in ("< 10000", "[:5000]", "[-5000:]", "Output too long."))
    assert all(s in config["agent"]["instance_template"] for s in ("Recommended Workflow", "Command Execution Rules"))
    # Each reference file is read whole within one Mini observation, and none carries corpus statistics.
    for name in ("harness.md", "plugin.md"):
        text = (reference / name).read_text()
        assert len(text) < 9000 and "archived runs" not in text and "%" not in text

def test_prepare_freezes_model_and_excludes_historical_and_exception_trials(tmp_path):
    from transharness.evolution.session import prepare
    own = corpus()["own"]
    selection = tmp_path / "selection"
    selection.mkdir()
    source = {"source_id": "t0001", "task": "instance_owner__mixed-" + "a" * 40,
              "wins": [{"trajectory": "win.trajectory.json"}],
              "losses": [{"trajectory": "lose.trajectory.json"}]}
    for side in ("win", "lose"):
        (selection / f"{side}.trajectory.json").symlink_to(own[side])
    pair = {"pair_id": "p0001", "task": source["task"], "winner": "win.trajectory.json",
            "loser": "lose.trajectory.json"}
    (selection / "pairs.jsonl").write_text(json.dumps(pair) + "\n")
    (selection / "evolution-sources.json").write_text(json.dumps([source]))
    archive = tmp_path / "archive"
    archive.mkdir()
    records = []
    for n in range(3):
        agent = archive / f"trial{n}" / "agent"
        agent.mkdir(parents=True)
        for name in ("trajectory.json", "run-settings.json"):
            (agent / name).write_bytes((Path(own["lose"]).parent / name).read_bytes())
        records.append({"task": "instance_owner__unsolved-" + "b" * 40, "trial": f"trial{n}",
                        "reward": 0, "exception": None, "overlay_role": "canonical"})
    # A historical win must not disqualify the canonical 0/3 task. Neither excluded
    # record has a trajectory: preparation must not try to copy either one.
    records.extend([{**records[0], "trial": "historical", "reward": 1, "overlay_role": "historical"},
                    {**records[0], "trial": "timeout", "exception": "AgentTimeoutError"}])
    (archive / "index.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
    baseline = tmp_path / "settings.json"
    baseline.write_text(json.dumps({"agent_config": {}, "model_config": {"model_name": "old"}}))
    model = {"model_name": "zai/glm-5.3-flash", "cost_tracking": "ignore_errors", "model_kwargs": {
        "api_base": "https://api.z.ai/api/paas/v4", "reasoning_effort": "max",
        "extra_body": {"thinking": {"type": "enabled"}}}}
    model_path = tmp_path / "model.json"
    model_path.write_text(json.dumps(model))
    root = tmp_path / "batch"
    manifest = prepare(root, ["p0001"], selection=selection, archive=archive,
                       baseline_settings=baseline, model_config=model_path, key_env="ZAI_API_KEY")
    assert manifest["archive_records"] == {"canonical": 4, "valid": 3, "excluded": 1}
    assert manifest["replay"]["unsolved_runs"] == 3
    assert manifest["key_env"] == "ZAI_API_KEY" and manifest["endpoint"] == model["model_kwargs"]["api_base"]
    assert json.loads((root / "baseline-settings.json").read_text())["model_config"] == model
    assert len(json.loads((root / "p0001/checker-corpus.json").read_text())["unsolved"]) == 3
