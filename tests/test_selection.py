"""The selection stage: fixed thresholds on host-only replay statistics and the review's answer protocol."""

import json
import signal
import time

from pathlib import Path

import pytest

from transharness.evolution.selection import finish, prepare, read_review, threshold

RULES = {"stage": "replayed", "other_pairs_both_fired_below_fraction": 0.9, "lose_only_at_least_win_only": True}

def final(lose_only=4, win_only=1, both=10, neither=17, stage="replayed"):
    return {"stage": stage, "other_tasks": {"lose_only": lose_only, "win_only": win_only, "both": both,
                                            "neither": neither}, "unsolved": {"fired": 80, "n": 162}}

def test_threshold_passes_a_conditional_patch_that_leans_to_losing_runs():
    result = threshold(final(), RULES)
    assert result["passed"] and result["values"]["n_other_pairs"] == 32 and result["values"]["both_fraction"] == 0.3125

@pytest.mark.parametrize("both,neither,passed", [(28, 0, True), (29, 0, False), (32, 0, False)])
def test_threshold_rejects_a_patch_acting_on_both_runs_of_nearly_every_other_pair(both, neither, passed):
    assert threshold(final(lose_only=2, win_only=2, both=both, neither=32 - 4 - both), RULES)["passed"] is passed

def test_both_rule_can_be_disabled():
    assert threshold(final(lose_only=0, win_only=0, both=32, neither=0),
                     {**RULES, "other_pairs_both_fired_below_fraction": None})["passed"]

def test_threshold_rejects_a_patch_acting_more_on_winning_runs():
    result = threshold(final(lose_only=6, win_only=11, both=8, neither=7), RULES)
    assert not result["passed"] and "fewer than on the winning run only" in result["failed"][0]

def test_threshold_rejects_an_unreplayed_patch_without_statistics():
    assert threshold({"stage": "gate_failed"}, RULES) == {"passed": False,
                                                          "failed": ["stage is 'gate_failed', not 'replayed'"]}

def answer(out: Path, data, markdown=True):
    out.mkdir(parents=True, exist_ok=True)
    (out / "selection-review.json").write_text(json.dumps(data))
    if markdown:
        (out / "selection-review.md").write_text("review")
    return out

VALID = {check: {"verdict": "pass", "evidence": ["lose step 3: ..."]} for check in ("diagnosis", "carry_over", "instruction")}

def test_review_selects_only_when_all_three_pass(tmp_path):
    assert read_review(answer(tmp_path / "a", VALID)) == {
        "verdicts": {"diagnosis": "pass", "carry_over": "pass", "instruction": "pass"}, "passed": True}
    failing = {**VALID, "instruction": {"verdict": "fail", "evidence": ["intervention.txt: remove ..."]}}
    assert read_review(answer(tmp_path / "b", failing))["passed"] is False

@pytest.mark.parametrize("broken", [
    {k: v for k, v in VALID.items() if k != "carry_over"},
    {**VALID, "diagnosis": {"verdict": "probably", "evidence": ["x"]}},
    {**VALID, "carry_over": {"verdict": "pass", "evidence": []}},
    {**VALID, "instruction": {"verdict": "pass", "evidence": ["  "]}},
    {**VALID, "overall": "pass"},
])
def test_malformed_answers_are_protocol_errors_not_verdicts(tmp_path, broken):
    result = read_review(answer(tmp_path, broken))
    assert set(result) == {"protocol_error"}

def test_missing_markdown_is_a_protocol_error(tmp_path):
    assert "protocol_error" in read_review(answer(tmp_path, VALID, markdown=False))


@pytest.mark.parametrize("exit_status", ["LimitsExceeded", "error", None])
def test_unfinished_construction_is_reported_before_review(tmp_path, monkeypatch, exit_status):
    from transharness.evolution import session

    pair_id = "pair-0001"
    directory = tmp_path / pair_id
    directory.mkdir()
    (directory / "pair-record.json").write_text('{"task":"fixture"}')
    (tmp_path / "baseline-settings.json").write_text("{}")
    roles = []

    def run_phase(root, pair, role, baseline, image):
        roles.append(role)
        return {"exit_status": exit_status}

    monkeypatch.setattr(session, "run_phase", run_phase)
    with pytest.raises(RuntimeError, match="author session did not submit"):
        session.run_pair(tmp_path, pair_id)
    assert roles == ["author"]


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="construction workers run on Linux")
def test_session_deadline_interrupts_a_blocked_provider():
    from transharness.evolution.session import SessionDeadlineExceeded, session_deadline

    with pytest.raises(SessionDeadlineExceeded), session_deadline(0.04):
        time.sleep(3)
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)

def fake_run(root: Path) -> Path:
    stats = {"p0001": final(both=31, neither=1, lose_only=0, win_only=0), "p0003": final(),
             "p0005": final(lose_only=1, win_only=5, both=4, neither=22)}
    for pair_id, result in stats.items():
        directory = root / pair_id
        (directory / "final" / "candidate").mkdir(parents=True)
        for name in ("diagnosis.md", "defect.json", "proposal.json", "patch.py", "intervention.txt", "notes.md",
                     "review.md", "review.json"):
            (directory / "final" / "candidate" / name).write_text(name)
        (directory / "final" / "bundle.json").write_text(json.dumps({"last_session": "reviewer"}))
        for side in ("win", "lose"):
            (directory / "pair" / side).mkdir(parents=True)
            (directory / "pair" / side / "trajectory.json").write_text("{}")
        (directory / "summary.json").write_text(json.dumps({"materialized": True, "review_outcome": "pass",
                                                            "final": result}))
    (root / "p0007").mkdir()
    (root / "p0007" / "summary.json").write_text(json.dumps({"review_outcome": "return", "final": {"stage": "replayed"}}))
    (root / "manifest.json").write_text(json.dumps({"pairs": ["p0001", "p0003", "p0005", "p0007"], "variant": "v"}))
    (root / "baseline-settings.json").write_text(json.dumps({"model_config": {"model_name": "m"}}))
    return root

def test_prepare_freezes_only_surviving_pairs_and_finish_combines_both_steps(tmp_path):
    source = fake_run(tmp_path / "run")
    root = tmp_path / "selection"
    manifest = prepare(root, source)
    assert manifest["review"] == ["p0003"]
    assert (root / "p0003" / "candidate" / "patch.py").is_file() and not (root / "p0001").exists()
    assert json.loads((root / "p0003" / "candidate" / "provenance.json").read_text())["last_session"] == "reviewer"
    assert "p0003/pair/lose/trajectory.json" in manifest["input_sha256"]
    thresholds = json.loads((root / "thresholds.json").read_text())
    assert thresholds["p0007"]["threshold"]["failed"] == ["no materialized patch"]
    answer(root / "p0003" / "selector" / "out", VALID)
    (root / "p0003" / "summary.json").write_text(json.dumps({"exit_status": "Submitted", **read_review(root / "p0003" / "selector" / "out")}))
    selection = finish(root)
    assert selection["selected"] == ["p0003"]
    assert selection["pairs"]["p0005"]["selected"] is False and "semantic" not in selection["pairs"]["p0005"]
    with pytest.raises(FileExistsError):
        prepare(root, source)

def test_unreviewed_survivor_is_not_selected(tmp_path):
    root = tmp_path / "selection"
    prepare(root, fake_run(tmp_path / "run"))
    selection = finish(root)
    assert selection["selected"] == [] and selection["pairs"]["p0003"]["semantic"]["protocol_error"] == "review did not run"


def test_selection_exports_a_loadable_frozen_bundle(tmp_path):
    import hashlib
    from transharness.evolution.selection import build_bundle
    from transharness.evaluation.launch import safe_bundle
    from transharness.evaluation.mini_bundle import load_runtime
    from transharness.runtime.api import SLOTS
    source = fake_run(tmp_path / 'construction')
    candidate = source / 'p0003/final/candidate/patch.py'
    candidate.write_text('''from transharness.runtime.api import Plugin, Effect
class Check(Plugin):
    def __init__(self):
        super().__init__("test-check", "agent_loop", "Review current requirements.")
    def on_event(self, event):
        if event.phase == "session_start":
            return Effect("message", self.intervention)
def create():
    return Check()
''')
    slots = {slot: [] for slot in SLOTS}
    slots['agent_loop'] = ['candidate/patch.py']
    metadata = {'last_session': 'reviewer', 'name': 'test-check', 'slots': slots,
                'plugin_sha256': {'candidate/patch.py': hashlib.sha256(candidate.read_bytes()).hexdigest()}}
    (source / 'p0003/final/bundle.json').write_text(json.dumps(metadata))
    root = tmp_path / 'selection'
    prepare(root, source)
    review = read_review(answer(root / 'p0003/selector/out', VALID))
    (root / 'p0003/summary.json').write_text(json.dumps({'exit_status': 'Submitted', **review}))
    assert finish(root)['selected'] == ['p0003']
    output = tmp_path / 'deployment'
    build_bundle(root, output, 'test-composition')
    assert len(safe_bundle(output)['plugin_sha256']) == 1
    runtime = load_runtime(output / 'bundle.json')
    assert runtime.messages('agent_loop', runtime.event('session_start'))


@pytest.mark.parametrize("status", ["timeout", "error", "Interrupted", None])
def test_finish_rejects_interrupted_review_even_with_pass_files(tmp_path, status):
    root = tmp_path / "selection"
    prepare(root, fake_run(tmp_path / "run"))
    review = read_review(answer(root / "p0003/selector/out", VALID))
    (root / "p0003/summary.json").write_text(json.dumps({"exit_status": status, **review}))
    assert finish(root)["selected"] == []


def test_finish_rechecks_actual_review_instead_of_stale_pass_summary(tmp_path):
    root = tmp_path / "selection"
    prepare(root, fake_run(tmp_path / "run"))
    out = answer(root / "p0003/selector/out", VALID)
    (root / "p0003/summary.json").write_text(json.dumps({"exit_status": "Submitted", **read_review(out)}))
    (out / "selection-review.json").write_text('{}')
    assert finish(root)["selected"] == []
