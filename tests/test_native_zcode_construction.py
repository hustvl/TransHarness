import ast
import json
from pathlib import Path
import subprocess

import pytest

from transharness.native.zcode import evolve
from transharness.native.zcode.construction import agent_session, backend, candidate_check, protocol, session


def test_migration_preserves_frozen_algorithm_functions_and_prompts(source_fingerprint):
    provenance = json.loads((backend.HERE / "source.json").read_text())
    for identity, expected in provenance["algorithm_functions_sha256"].items():
        file, name = identity.split(":")
        module = ast.parse((backend.HERE / file).read_text())
        function = next(n for n in module.body if isinstance(n, ast.FunctionDef) and n.name == name)
        assert source_fingerprint(function) == expected, identity
    for name, expected in provenance["source_sha256"].items():
        if name.startswith("prompts/"):
            assert backend.sha(backend.HERE / name) == expected
    for name, expected in provenance["public_sha256"].items():
        assert backend.sha(backend.HERE / name) == expected


def record(archive, task, trial, reward, *, exception=None, role="canonical"):
    directory = archive / trial / "agent"
    directory.mkdir(parents=True)
    (directory / "source-harness.txt").write_text("zcode\n")
    (directory / "trajectory.json").write_text("{}")
    (directory / "native-run.json").write_text(json.dumps({
        "observationContract": "atif-observable-v1", "messages": [], "events": [{
            "type": "model_request", "id": trial, "sequenceNumber": 1,
            "payload": {"querySource": "main_turn", "messages": []}}]}))
    return {"task": task, "trial": trial, "reward": reward, "exception": exception,
            "overlay_role": role, "org": "example-org", "repo": "example-repo",
            "path": f"{trial}/agent/trajectory.json"}


def test_archive_bridge_retains_all_other_pairs_and_only_three_clean_unsolved_runs(tmp_path):
    archive = tmp_path / "archive"
    rows = []
    for task in ("a", "b"):
        rows += [record(archive, task, f"{task}-{i}", reward) for i, reward in enumerate([0, 1, 0])]
    rows += [record(archive, "unsolved", f"u-{i}", 0) for i in range(3)]
    rows += [record(archive, "incomplete", f"e-{i}", 0,
                    exception={"type": "error"} if i == 0 else None) for i in range(3)]
    rows += [record(archive, "a", "overlay", 1, role="historical")]
    (archive / "index.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    spec = evolve.prepare(archive, tmp_path / "spec.json")
    assert [p["pair_id"] for p in spec["pairs"]] == ["p0001", "p0002", "p0003", "p0004"]
    assert [p["task"] for p in spec["pairs"]] == ["a", "a", "b", "b"]
    assert len(spec["unsolved"]) == 3
    assert {r["task"] for r in spec["unsolved"]} == {"unsolved"}
    assert "example-repo" in spec["forbidden"]
    assert all("nativeEvents" in session.read_trace(Path(p["winner"])) for p in spec["pairs"])


@pytest.mark.parametrize("change, passed, protocol_error", [
    (None, True, False), ("fail", False, False), (True, False, True), ("empty_evidence", False, True)])
def test_selection_requires_three_evidence_backed_verdicts(tmp_path, change, passed, protocol_error):
    answer = {name: {"verdict": "pass", "evidence": ["lose event 0; win event 0"]}
              for name in ("diagnosis", "carry_over", "instruction")}
    if change == "empty_evidence":
        answer["instruction"]["evidence"] = []
    elif change is not None:
        answer["instruction"]["verdict"] = change
    (tmp_path / "selection-review.json").write_text(json.dumps(answer))
    (tmp_path / "selection-review.md").write_text("Evidence and reasoning.")
    result = protocol.read_review(tmp_path)
    assert (result.get("passed") is True) == passed
    assert ("protocol_error" in result) == protocol_error


def candidate(out):
    out.mkdir()
    text = "Check the current requirements before continuing."
    files = {"diagnosis.md": "The run proceeds without checking the requirements.",
        "defect.json": json.dumps({"transferable": True, "target_module": "agent_loop",
            "wrong_action_steps": [0, 0], "harness_source": {"kind": "none"},
            "defect": {"situation": "before continuing", "wrong_action": "skip checking", "should": "check"}}),
        "proposal.json": json.dumps({"target_module": "agent_loop", "candidate_variant": "review-boundary"}),
        "patch.json": json.dumps({"slot": "agent_loop", "name": "review-boundary"}),
        "candidate.ts": "source", "intervention.txt": text}
    for name, value in files.items():
        (out / name).write_text(value)
    return text


def test_replay_counts_exclude_startup_and_reports_hide_other_tasks(tmp_path, monkeypatch):
    out = tmp_path / "out"
    text = candidate(out)
    paths = {}
    for name in ("win", "lose", "other-win", "other-lose", "unsolved"):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({"events": [{"kind": "step", "id": "step"}]}))
        paths[name] = str(path)
    corpus = {"own": {"win": paths["win"], "lose": paths["lose"]},
              "other_pairs": [{"winner": paths["other-win"], "loser": paths["other-lose"]}],
              "unsolved": [paths["unsolved"]], "forbidden": []}

    def native_check(out, parent, library, zcode, destination, traces, node):
        destination.mkdir()
        records = []
        for path in traces:
            effects = [{"candidate": "review-boundary", "slot": "agent_loop", "occurrence": "startup",
                        "effect": {"kind": "message", "text": text}}]
            if "lose" in path.stem:
                effects += [{**effects[0], "occurrence": "step"}]
            records.append({"interventions": effects})
        return {"bundleDigest": "frozen", "replay": records}

    monkeypatch.setattr(candidate_check, "native_check", native_check)
    result = candidate_check.check(out, corpus, tmp_path, tmp_path / "checked")
    assert result["stage"] == "replayed"
    assert result["other_tasks"] == {"lose_only": 1, "win_only": 0, "both": 0, "neither": 0}
    assert result["unsolved"] == {"fired": 0, "n": 1}
    assert result["lose_fires"] == [0]
    assert "other_tasks" not in candidate_check.report(result)
    assert "unsolved" not in candidate_check.report(result)


def test_native_session_mounts_only_assigned_inputs_read_only(tmp_path, monkeypatch):
    phase, checkout, h0 = (tmp_path / name for name in ("selector", "runtime", "h0"))
    for path in (phase / "out", phase / "candidate", checkout, h0):
        path.mkdir(parents=True)
    (phase / "session.json").write_text(json.dumps({"role": "selector", "prompt": "review"}))
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        (phase / ".runtime/run.json").write_text("{}")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(agent_session.subprocess, "run", run)
    agent_session.run_session(phase, h0, checkout, {}, {"providerId": "provider", "modelId": "model"},
                              "/usr/bin/node")
    command, = calls
    assert command[0] == "bwrap"
    mounts = [(command[i], command[i+1]) for i in range(len(command)-2)
              if command[i] in {"--bind", "--ro-bind"}]
    assert ("--ro-bind", str(phase)) in mounts
    assert ("--bind", str(phase / "out")) in mounts
    assert all(path != str(phase / "candidate") or mode == "--ro-bind" for mode, path in mounts)
    assert str(tmp_path) not in [path for _, path in mounts]
