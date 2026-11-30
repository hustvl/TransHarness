"""Native Qwen migration: frozen sources, scored inputs, admission and JS runtime."""
import ast
import json
import os
from pathlib import Path
import subprocess

import pytest

from transharness.native.qwen_code.construction import common, session, selection
from transharness.native.qwen_code.runtime.runtime import DEFAULT_ROOT, host_node

HERE = common.PACKAGE.parent
POLICY = Path(__file__).resolve().parents[1] / "policies/qwen-flash/qwen-code"


def test_frozen_algorithm_and_resources_match_server_fingerprints(source_fingerprint):
    provenance = json.loads((HERE / "source.json").read_text())
    assert len(provenance["algorithm_functions_sha256"]) >= 40
    for identity, expected in provenance["algorithm_functions_sha256"].items():
        file, name = identity.split(":")
        module = ast.parse((HERE / file).read_text())
        node = next(n for n in module.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name == name)
        assert source_fingerprint(node) == expected, identity
    for rel, record in provenance["files"].items():
        if (rel.startswith("runtime/") and Path(rel).suffix == ".mjs") or rel.startswith(("construction/prompts/", "construction/reference/")):
            assert common.sha(HERE / rel) == record["server_sha256"], rel
    metadata = json.loads((POLICY / "bundle.json").read_text())
    assert len(metadata["plugins"]) == 8
    assert [row["pair"] for row in metadata["sources"]] == ["p0001", "p0003", "p0005", "p0009", "p0011", "p0013", "p0019", "p0023"]
    for source, plugin in zip(metadata["sources"], metadata["plugins"]):
        assert common.sha(POLICY / plugin["path"]) == source["sha256"]
    for name in ("api.mjs", "host.mjs", "gate.mjs", "events.mjs", "identity.mjs", "hook.mjs", "replay.mjs"):
        assert (HERE / "runtime" / name).read_bytes() == (POLICY / "code" / name).read_bytes()


def source_record(archive, task, trial, reward, baseline):
    agent = archive / trial / "agent"
    agent.mkdir(parents=True)
    common.write_json(agent / "trajectory.json", {"schema_version": "ATIF-v1.7", "steps": [
        {"step_id": 1, "source": "user", "message": "Exact native task context."}]})
    common.write_json(agent / "run-settings.json", baseline)
    return {"task": task, "trial": trial, "reward": reward, "exception": None}


def test_prepare_preserves_native_settings_pairing_and_full_corpus(tmp_path):
    archive = tmp_path / "archive"
    runtime = tmp_path / "runtime"
    common.write_json(runtime / "manifest.json", {})
    baseline = {"settings": {"modelProviders": {"openai": [{"baseUrl": "https://example.invalid/v1"}]}}, "cli_args": []}
    rows = []
    for n, outcomes in enumerate(([0, 1, 0], [0, 0, 0], [1, 0, 1])):
        task = f"instance_owner__project{n}-" + "a" * 40
        rows += [source_record(archive, task, f"t{n}-{i}", reward, baseline) for i, reward in enumerate(outcomes)]
    rows += [{**rows[0], "trial": "unused", "overlay_role": "historical"},
             {**rows[0], "trial": "broken", "exception": {"type": "error"}}]
    (archive / "index.jsonl").write_text(''.join(json.dumps(row) + '\n' for row in rows))
    root = tmp_path / "construction"
    result = session.prepare(root, archive=archive, runtime=runtime)
    assert result["pairs"] == ["p0001", "p0003"]
    assert result["replay"] == {"mixed_tasks": 2, "all_pairs": 4, "mixed_trajectories": 6,
        "unsolved_tasks": 1, "unsolved_trajectories": 3, "unique_trajectories": 9}
    assert json.loads((root / "baseline-settings.json").read_text()) == baseline
    assert len(list((root / "corpus").glob("*/trajectory.json"))) == 9
    corpus = json.loads((root / "p0001/checker-corpus.json").read_text())
    assert len(corpus["other_pairs"]) == 2 and len(corpus["unsolved"]) == 3
    assert common.verify_frozen(root) == result
    tools = tmp_path / "tools"
    session.write_tools(tools)
    assert (tools / "lib/transharness/native/qwen_code/runtime/trajectory.py").is_file()
    assert (tools / "lib/transharness/native/qwen_code/construction/traj.py").is_file()
    assert "transharness.native.qwen_code.construction.traj" in (tools / "traj").read_text()


@pytest.mark.parametrize("status,damage,expected", [
    ("finished", None, ["p0001"]), ("timeout", None, []), ("error", None, []),
    (None, None, []), ("finished", "json", []), ("finished", "markdown", [])])
def test_native_selector_requires_completion_and_current_valid_protocol(tmp_path, status, damage, expected):
    rules = json.loads(selection.RULES.read_text())
    common.write_json(tmp_path / "manifest.json", {"source": "source", "model": "qwen3.8-flash", "rules": rules,
        "code_sha256": {}, "input_sha256": {}})
    common.write_json(tmp_path / "thresholds.json", {"p0001": {"threshold": {"passed": True}}})
    common.write_json(tmp_path / "p0001/summary.json", {"passed": True, "exit_status": status})
    out = tmp_path / "p0001/selector/out"
    common.write_json(out / "selection-review.json", {} if damage == "json" else {
        key: {"verdict": "pass", "evidence": ["lose tool step 0, win tool step 0"]} for key in rules["semantic_checks"]})
    if damage != "markdown":
        (out / "selection-review.md").write_text("Evidence.")
    assert selection.finish(tmp_path)["selected"] == expected


def test_native_final_bundle_contract():
    if not host_node(DEFAULT_ROOT).is_file():
        pytest.skip("Set QWENCODE_RUNTIME to the pinned native runtime")
    code = """import {loadHosts} from './host.mjs';
const hosts=loadHosts(process.argv[1]);
const events=[{phase:'session_start',modelStep:0,toolStep:0,history:[]},
 {phase:'before_query',modelStep:0,toolStep:0,history:[]}];
for(const e of events)for(const h of hosts)h.accept(e);
console.log(JSON.stringify(hosts.map(h=>h.identity)));
"""
    result = subprocess.run([str(host_node(DEFAULT_ROOT)), "--input-type=module", "-e", code, str(POLICY / "bundle.json")],
        cwd=HERE / "runtime", env={**os.environ, "QWENCODE_RUNTIME": str(DEFAULT_ROOT.resolve())},
        capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert len(json.loads(result.stdout)) == 8
