import json
import shutil
from types import SimpleNamespace

import pytest

from transharness.native.deepseek.construction import agent_check, agent_session, offline


def test_successful_replay_reports_the_triggering_tool_arguments():
    checked = {"replay": {"success_fires": [(0, 0)]}}
    pairs = [{"winner": {"steps": [{"tool": "read", "ok": True, "args": {"path": "example.py"}}]}}]
    assert offline._success_steps(checked, pairs) == [
        {"tool": "read", "ok": True, "args": '{"path": "example.py"}', "result": ""},
    ]


@pytest.mark.parametrize("outcome", ["pass", "text_fixed", "return"])
def test_final_flow_preserves_reviewed_files_and_reworks_only_on_return(tmp_path, monkeypatch, outcome):
    record = {"task": "task"}
    for side in ("winner", "loser"):
        case = tmp_path / side
        case.mkdir()
        (case / "notifications.jsonl").write_text("")
        record[side] = str(case)
    corpus = SimpleNamespace(pair=lambda round_id: record)
    runtime = agent_session.Runtime(tmp_path, tmp_path, tmp_path, tmp_path,
                                    "model", "high", "https://example.invalid")
    monkeypatch.setattr(agent_session, "trial_mounts", lambda *args: [])
    seen = []

    def run_session(session, *, server, round_id, role):
        seen.append(role)
        shutil.copytree(session / "seed", session / "out")
        check = session / "check"
        check.mkdir()
        (check / "report-1.txt").write_text(f"checked {role}")
        out = session / "out"
        if role == "simple":
            (out / "intervention.txt").write_text("author")
        elif role == "simple_reviewer":
            assert (out / "intervention.txt").read_text() == "author"
            assert (out / "author-checks" / "report-1.txt").read_text() == "checked simple"
            assert (session / "work" / "reference" / "author.md").read_text() == agent_session.instruction("simple")
            (out / "intervention.txt").write_text("reviewed")
            (out / "review.json").write_text(json.dumps({"outcome": outcome}))
        else:
            assert role == "rework"
            assert (out / "intervention.txt").read_text() == "reviewed"
            assert (out / "reviewer-checks" / "report-1.txt").read_text() == "checked simple_reviewer"
            task = next((session / "tasks").iterdir())
            assert (task / "instruction.md").read_text() == agent_session.instruction("rework")
            (out / "intervention.txt").write_text("reworked")
        return {"pier_returncode": 0, "finish_reason": "completed"}

    expected = "reworked" if outcome == "return" else "reviewed"

    def check(corpus, *, round_id, out, work, show_success_steps):
        assert show_success_steps is True
        assert (out / "intervention.txt").read_text() == expected
        work.mkdir(parents=True)
        return {"stage": "replayed", "report": "checked", "checked": {}}

    monkeypatch.setattr(agent_session, "run_session", run_session)
    monkeypatch.setattr(agent_session, "check", check)
    monkeypatch.setattr(agent_session, "materialize_checked", lambda result, dest: {"materialized_sha256": "frozen"})
    root = tmp_path / "construction"
    result, = agent_session.run(root, rounds=[1], concurrency=1, corpus=corpus, runtime=runtime)
    assert "error" not in result
    assert seen == ["simple", "simple_reviewer"] + (["rework"] if outcome == "return" else [])
    final = root / "r1" / "final" / "out"
    assert (final / "intervention.txt").read_text() == expected
    assert not (final / "author-checks").exists()
    assert not (final / "reviewer-checks").exists()
    assert result["final"]["materialized_sha256"] == "frozen"


def test_session_check_keeps_cross_task_statistics_out_of_agent_report(tmp_path, monkeypatch):
    corpus = SimpleNamespace(forbidden=[], context=lambda round_id: {
        "pair": {"loser": {"steps": [{}, {}]}}, "other_pairs": [], "b_inner": []})
    out = tmp_path / "out"
    out.mkdir()
    files = {
        "diagnosis.md": "The losing run stops before checking its change.",
        "defect.json": json.dumps({"transferable": True, "target_module": "completion",
            "wrong_action_steps": [1, 1], "defect": {
                "situation": "unchecked change", "wrong_action": "stop", "should": "check"}}),
        "proposal.json": json.dumps({"candidate_variant": "check-before-stop", "target_module": "completion"}),
        "patch.ts": "source", "intervention.txt": "Check your change.",
    }
    for name, text in files.items():
        (out / name).write_text(text)
    replay = {"violations": [], "findings": ["host-only timing finding"],
              "own": {"win": {"activations": [{"at": 0}]},
                      "lose": {"activations": [{"at": 1}]}, "first_fire": 1},
              "conditional": True, "timing_checked": True, "b_inner": {"n": 3, "fired": 1},
              "other_tasks": {"both": 1, "neither": 2, "win_only": 0, "lose_only": 1}}
    monkeypatch.setattr(agent_check, "_check_patch", lambda **kwargs: {
        "stage": "replayed", "problems": [], "replay": replay})
    result = agent_check.check(corpus, round_id=1, out=out, work=tmp_path / "check", show_success_steps=False)
    assert result["stage"] == "replayed"
    assert result["other_tasks"] == replay["other_tasks"]
    assert result["findings"] == replay["findings"]
    assert result["win_fires"] == [0]
    assert "host-only timing finding" not in result["report"]
    assert "winning run" not in result["report"]
    assert "other tasks" not in result["report"]
    assert "the patch acts at steps: 1" in result["report"]
