"""Validate candidate evidence, enforce the runtime contract, and replay activation.

The author sees loading failures and activation on its paired unsuccessful run.
Cross-task replay statistics remain outside the author's context. Candidate
Python executes only inside the isolated, credential-free checker container.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from transharness.runtime.api import Plugin, SLOTS
from transharness.runtime.check import load_plugin, replay, static_gate
from transharness.trajectories.profile import profile, read

FILES = ("diagnosis.md", "defect.json", "proposal.json", "patch.py", "intervention.txt")
# The author is asked for at most 60 words; the validator permits up to 90.
INTERVENTION_MAX_WORDS = 90
BANNED = (r"task_complete", r"just submit", r"retry the last", r"repeat the previous command", r"whitelist")
GRADING = (r"fail[\W_]*to[\W_]*pass", r"pass[\W_]*to[\W_]*pass", r"test[\W_]*patch",
           r"gold(?:en)?[\W_]*patch", r"swe[\W_]*bench", r"/logs/")


def grading_reference(blob: str) -> str | None:
    match = next((m for m in (re.search(p, blob, re.I) for p in GRADING) if m), None)
    return match.group(0) if match else None


HARNESS_SOURCES = ("instruction", "mechanism", "absence", "none")


def validate_defect(record: dict) -> tuple[bool, str]:
    """Validate defect evidence, slot choice, and the attributed harness behavior."""
    if record.get("transferable") is not True:
        return False, "defect record is not transferable"
    defect = record.get("defect")
    parts = ("situation", "wrong_action", "should")
    if not isinstance(defect, dict) or not all(isinstance(defect.get(k), str) and defect[k].strip() for k in parts):
        return False, "defect must state situation, wrong_action, and should"
    if record.get("target_module") not in SLOTS:
        return False, f"defect target_module must be one of {', '.join(SLOTS)}"
    wrong = record.get("wrong_action_steps")
    if not (isinstance(wrong, list) and len(wrong) == 2
            and all(isinstance(s, int) and not isinstance(s, bool) for s in wrong) and 0 <= wrong[0] <= wrong[1]):
        return False, "defect must give the losing run's wrong_action_steps as [first, last]"
    source = record.get("harness_source")
    if not isinstance(source, dict) or source.get("kind") not in HARNESS_SOURCES:
        return False, f"defect must give harness_source.kind as one of {', '.join(HARNESS_SOURCES)}"
    cited = source.get("steps")
    if source["kind"] != "none" and not (
            isinstance(source.get("harness_ref"), str) and source["harness_ref"].strip() and isinstance(cited, list)
            and all(isinstance(s, int) and not isinstance(s, bool) and s >= 0 for s in cited)):
        return False, "a harness_source other than none must give harness_ref and the losing run's steps (a list)"
    if source["kind"] == "absence" and not cited:
        return False, "an absence must cite the losing-run steps where the agent acted without the information"
    return True, "ok"


def read_out(out: Path) -> tuple[dict, list[str]]:
    found, problems = {}, []
    for name in FILES:
        path = out / name
        if not path.is_file():
            problems.append(f"missing /work/out/{name}")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if name.endswith(".json"):
            try:
                found[name] = json.loads(text)
            except json.JSONDecodeError as exc:
                problems.append(f"/work/out/{name} is not valid JSON: {exc}")
                continue
            if not isinstance(found[name], dict):
                problems.append(f"/work/out/{name} must hold one JSON object")
                del found[name]
        else:
            found[name] = text
    return found, problems


def gate(found: dict, forbidden: list[str]) -> list[str]:
    """Validate the proposed intervention against the candidate contract."""
    defect, proposal = found["defect.json"], found["proposal.json"]
    source, intervention = found["patch.py"], found["intervention.txt"].strip()
    slot, variant = proposal.get("target_module"), str(proposal.get("candidate_variant") or "")
    problems = []
    if slot not in SLOTS:
        problems.append(f"gate manifest: proposal.json target_module must be one of {', '.join(SLOTS)}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", variant):
        problems.append("gate variant_name: candidate_variant must be lowercase kebab-case")
    if slot != defect.get("target_module"):
        problems.append("gate protocol: proposal target_module must equal the defect's")
    lower = source.lower()
    hit = next((item for item in forbidden if item and item.lower() in lower), None)
    pattern = next((p for p in BANNED if re.search(p, source, re.I)), None)
    if hit or pattern:
        problems.append(f"gate name_leak: forbidden {'name ' + hit if hit else 'pattern ' + str(pattern)} in patch.py")
    grading = grading_reference("\n".join([source, str(proposal.get("hypothesis") or ""),
                                           json.dumps(defect, ensure_ascii=False), intervention]))
    if grading:
        problems.append(f"gate grading_leak: defect, hypothesis, and source must not reference evaluation artifacts"
                        f" ({grading})")
    words = len(intervention.split())
    if not intervention or words > INTERVENTION_MAX_WORDS:
        problems.append(f"gate intervention_length: intervention has {words} words; state the one check in at most"
                        f" {INTERVENTION_MAX_WORDS}")
    if re.search(r"[A-Za-z0-9_-]+\.(?:ts|tsx|js|jsx|py|go|java|rb)\b",
                 json.dumps(defect.get("defect"), ensure_ascii=False)):
        problems.append("gate answer_feature: defect must not encode task-specific source filenames")
    problems += [f"gate contract: {p}" for p in static_gate(source)]
    return problems


def fires(record: dict) -> list[dict]:
    """Activations that depend on the run (everything but the session-start message)."""
    return [a for a in record["activations"] if a["phase"] != "session_start"]


def replay_all(patch: Path, corpus: dict) -> dict:
    """Replay the plugin over its own pair, the other tasks' pairs, and runs of never-solved tasks."""
    cache, violations = {}, []

    def run(path: str, group: str):
        if path not in cache:
            try:
                cache[path] = replay(Path(path), patch)
            except Exception as exc:  # a contract violation stops that run's replay; it is reported
                cache[path] = None
                violations.append(f"{group}: {type(exc).__name__}: {exc}")
        return cache[path]

    own = {side: run(corpus["own"][side], f"this pair's {side} run") for side in ("win", "lose")}
    other = {"lose_only": 0, "win_only": 0, "both": 0, "neither": 0}
    for pair in corpus["other_pairs"]:
        win, lose = run(pair["winner"], "another task's run"), run(pair["loser"], "another task's run")
        if win is None or lose is None:
            continue
        w, l = bool(fires(win)), bool(fires(lose))
        other["both" if w and l else "win_only" if w else "lose_only" if l else "neither"] += 1
    unsolved = [run(path, "a never-solved task's run") for path in corpus["unsolved"]]
    return {"own": own, "other_tasks": other,
            "unsolved": {"fired": sum(bool(r and fires(r)) for r in unsolved), "n": len(unsolved)},
            "violations": sorted(set(violations))}


def timing(replayed: dict, wrong: list[int], tools_only: bool) -> tuple[bool, object, list[str]]:
    """Recorded for the host, as DSH's replay judge: whether the patch acts on its own losing run first at
    the wrong action, on a never-solved task, and on failed runs more than on successful ones."""
    lose = replayed["own"]["lose"]
    conditional = not tools_only and bool(lose) and any(fires(r) for r in replayed["own"].values() if r)
    first = fires(lose)[0]["tool_step"] if lose and fires(lose) else None
    findings = []
    if tools_only:
        return False, None, findings
    if lose and not lose["activations"]:
        findings.append("never acts on its own losing run")
    elif conditional and first is not None and not wrong[0] <= first <= wrong[1]:
        findings.append(f"first acts on its own losing run at tool step {first}, outside the wrong action {wrong}")
    if conditional and replayed["unsolved"]["fired"] == 0:
        findings.append("never acts on a run of a task the agent never solved")
    other = replayed["other_tasks"]
    if conditional and other["win_only"] > other["lose_only"]:
        findings.append("on other tasks acts on successful runs more often than on failed ones")
    return conditional, first, findings


def check(out: Path, corpus: dict) -> dict:
    found, problems = read_out(out)
    defect = found.get("defect.json")
    if isinstance(defect, dict) and defect.get("transferable") is False:
        return {"stage": "no_transferable_defect", "problems": []}
    if problems:
        return {"stage": "incomplete", "problems": problems}
    grading = grading_reference(json.dumps(defect, ensure_ascii=False))
    if grading is not None:
        return {"stage": "grading_reject",
                "problems": [f"defect.json references evaluation information ({grading}); this is final"]}
    valid, why = validate_defect(defect)
    lose_path = Path(corpus["own"]["lose"])
    reader, lose = read(lose_path)
    n_steps = len(reader.steps(lose))
    if valid and defect["wrong_action_steps"][1] >= n_steps:
        valid, why = False, (f"wrong_action_steps {defect['wrong_action_steps']} lie outside the losing run's"
                             f" {n_steps} steps")
    if valid and defect["harness_source"]["kind"] != "none" and any(s >= n_steps for s in defect["harness_source"]["steps"]):
        valid, why = False, f"harness_source steps lie outside the losing run's {n_steps} steps"
    if not valid:
        return {"stage": "defect_reject", "problems": [f"defect.json: {why}"]}
    problems = gate(found, corpus["forbidden"])
    if problems:
        return {"stage": "gate_reject", "problems": problems}
    proposal, intervention = found["proposal.json"], found["intervention.txt"].strip()
    try:
        plugin = load_plugin(out / "patch.py")
    except Exception as exc:
        return {"stage": "contract_reject", "problems": [f"patch.py cannot be loaded: {type(exc).__name__}: {exc}"]}
    identity = (plugin.name, plugin.slot, plugin.intervention)
    expected = (proposal["candidate_variant"], proposal["target_module"], intervention)
    if identity != expected:
        return {"stage": "contract_reject",
                "problems": ["the plugin's name, slot and intervention must equal proposal.json's candidate_variant,"
                             " target_module and intervention.txt"]}
    harness = profile(lose_path.parent)
    if harness != "mini-swe" and plugin.tools():
        return {"stage": "contract_reject", "problems": [f"{harness} has a fixed native tool schema"]}
    tools_only = bool(plugin.tools()) and type(plugin).on_event is Plugin.on_event
    replayed = replay_all(out / "patch.py", corpus)
    conditional, first, findings = timing(replayed, defect["wrong_action_steps"], tools_only)
    own = replayed["own"]
    return {"stage": "replay_reject" if replayed["violations"] else "replayed",
            "problems": replayed["violations"], "violations": replayed["violations"], "findings": findings,
            "conditional": conditional, "tools_only": tools_only, "first_fire": first,
            "win_fires": [a["tool_step"] for a in fires(own["win"])] if own["win"] else None,
            "lose_fires": [a["tool_step"] for a in fires(own["lose"])] if own["lose"] else None,
            "lose_activations": own["lose"]["activations"] if own["lose"] else None,
            "other_tasks": replayed["other_tasks"], "unsolved": replayed["unsolved"]}


def _steps(values: list) -> str:
    shown = ", ".join(str(v) for v in values[:20])
    return shown + (f", ... ({len(values)} in all)" if len(values) > 20 else "")


def own_fires(result: dict) -> str:
    if result["tools_only"]:
        return "the patch only adds a tool; the recorded runs cannot show when it would be used"
    activations = result["lose_activations"] or []
    if not activations:
        return "the patch never acts"
    if not fires({"activations": activations}):
        return "the patch has no run-dependent effect (it acts the same at session start)"
    described = {"before_query": "before the model step that issues tool step {}",
                 "before_action": "on the call of tool step {}", "after_action": "after the result of tool step {}",
                 "before_submit": "at the submit command (tool step {})"}
    shown = [described[a["phase"]].format(a["tool_step"])
             for a in fires({"activations": activations})]
    return "the patch acts " + _steps(shown)


def report(result: dict) -> str:
    """The text a session sees (DSH's load-only report)."""
    stage = result["stage"]
    lines = [f"stage: {stage}"]
    if stage in ("replayed", "replay_reject"):
        lines += ["safety violations (must be none): " + ("none" if not result["violations"] else ""),
                  *[f"  - {v}" for v in result["violations"]],
                  "on this pair's losing run: " + own_fires(result)]
    elif result["problems"]:
        lines += ["problems:", *[f"  - {p}" for p in result["problems"]]]
    if stage == "replayed":
        lines.append("result: the patch passes the gate, the contract, and the safety rules of replay."
                     " It can be loaded.")
    elif stage == "no_transferable_defect":
        lines.append("result: defect.json says there is no transferable defect; there is no patch to check.")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    args = parser.parse_args()
    result = check(args.out, json.loads(args.corpus.read_text()))
    result["report"] = report(result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
