"""The fixed checker for agent-written patches.

An agent session writes its patch as files in its `out/` directory; the
checker validates them, gates and builds the plugin, and replays it against
recorded source runs kept outside the agent's container. Sessions receive only
loading and safety errors and activations on their own losing run. The host
records the full replay statistics for the subsequent fixed selection.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from transharness.native.deepseek.construction.classify import validate_defect, validate_wrong_action
from transharness.native.deepseek.construction.gates import grading_reference
from transharness.native.deepseek.construction.history import full_pair_inputs, labels_from_archive, predicate_case
from transharness.native.deepseek.construction.materialize import materialize
from transharness.native.deepseek.construction.offline import _check_patch, _success_steps, dsh_source_fingerprint
from transharness.native.deepseek.construction.bundle import ModuleBundle
from transharness.native.deepseek.construction.support import dump_json, load_json
from transharness.native.deepseek.construction.support import forbidden_from_lock

FILES = ("diagnosis.md", "defect.json", "proposal.json", "patch.ts", "intervention.txt")


class Corpus:
    """Labels, pairs, and the replay trajectories, loaded once for every check."""

    def __init__(self, archive: Path, lock: Path) -> None:
        self.forbidden = forbidden_from_lock(load_json(lock))
        self.attempts, self.labels = labels_from_archive(archive)
        self.bundle = ModuleBundle.h0().to_dict()["modules"]
        self.b_inner = [v for v in (predicate_case(Path(r["case"]), bundle=self.bundle, forbidden=self.forbidden,
                                                   bounded=False)
                                    for t in self.labels["B_inner"] for r in self.attempts.get(t) or []) if v is not None]
        # Every source pair (a task can have two), for cross-task replay.
        self._pairs: list[tuple[str, dict[str, Any]]] = []
        for other in self.labels["pairs"]:
            win, lose = (predicate_case(Path(other[side]), bundle=self.bundle, forbidden=self.forbidden, bounded=False)
                         for side in ("winner", "loser"))
            if win is not None and lose is not None:
                self._pairs.append((other["task"], {"winner": win, "loser": lose}))

    def pair(self, round_id: int) -> dict[str, Any]:
        """The round's pair record ({task, winner, loser} case paths), in source order."""
        if not 1 <= round_id <= len(self.labels["pairs"]):
            raise ValueError(f"Invalid pair index: {round_id}")
        return self.labels["pairs"][round_id - 1]

    def context(self, round_id: int) -> dict[str, Any]:
        record = self.pair(round_id)
        view = full_pair_inputs(pairs=[record], bundle=self.bundle, forbidden=self.forbidden)["pair_0"]
        others = [cases for task, cases in self._pairs if task != record["task"]]
        return {"record": record, "pair": {"winner": view["win"], "loser": view["lose"]},
                "other_pairs": others, "b_inner": self.b_inner}


def _read(out: Path, files: tuple[str, ...]) -> tuple[dict[str, Any], list[str]]:
    """The agent's files, and what is missing or unreadable."""
    found: dict[str, Any] = {}
    problems: list[str] = []
    for name in files:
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


def check(corpus: Corpus, *, round_id: int, out: Path, work: Path, show_success_steps: bool) -> dict[str, Any]:
    """Check the patch files in `out`; `work` (host-only) receives the check's artifacts.

    The agent-facing report includes loading and safety errors and where the patch
    acts on its own losing run. Full replay statistics stay in the host result;
    `show_success_steps` adds successful-run activation details for the host's final check.
    """
    work.mkdir(parents=True, exist_ok=True)
    ctx = corpus.context(round_id)
    found, problems = _read(out, FILES)
    defect = found.get("defect.json")
    if isinstance(defect, dict) and defect.get("transferable") is False:
        return _result(work, "no_transferable_defect", [], ctx)
    if problems:
        return _result(work, "incomplete", problems, ctx)
    proposal_file = found["proposal.json"]
    grading = grading_reference(json.dumps(defect, ensure_ascii=False))
    if grading is not None:
        return _result(work, "grading_reject",
                       [f"defect.json references evaluation information ({grading}); this is final"], ctx)
    valid, why = validate_defect(defect)
    if valid:
        valid, why = validate_wrong_action(defect, len(ctx["pair"]["loser"]["steps"]))
    if not valid:
        return _result(work, "defect_reject", [f"defect.json: {why}"], ctx)
    slot = str(proposal_file.get("target_module") or "")
    variant = str(proposal_file.get("candidate_variant") or "")
    proposal = {"target_module": slot, "candidate_variant": variant,
                "trigger": proposal_file.get("trigger"), "hypothesis": proposal_file.get("hypothesis"),
                "intervention": found["intervention.txt"].strip(), "source": found["patch.ts"],
                "allowed_paths": [f"modules/{slot}/{variant}.ts", "manifest.json"]}
    manifest = {"candidate_id": variant or "agent", "generation": 1, "parent_bundle": "h0", "origin": "agent",
                "defect": defect}
    wrong_action = (defect["wrong_action_steps"][0], defect["wrong_action_steps"][1])
    checked = _check_patch(out=work, proposal=proposal, manifest=manifest, parent=ModuleBundle.h0(),
                           forbidden=corpus.forbidden, pair=ctx["pair"], wrong_action=wrong_action,
                           other_pairs=ctx["other_pairs"], b_inner=ctx["b_inner"])
    result = _result(work, checked["stage"], checked["problems"], ctx, checked=checked)
    if show_success_steps and "replay" in checked:
        result["success_steps"] = _success_steps(checked, ctx["other_pairs"])
        result["report"] += _success_report(result["success_steps"])
        dump_json(work / "result.json", {k: v for k, v in result.items() if k != "checked"})
    return result


def _result(work: Path, stage: str, problems: list[str], ctx: dict[str, Any],
            checked: dict[str, Any] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"stage": stage, "problems": list(problems)}
    lines = [f"stage: {stage}"]
    if checked is not None and "replay" in checked:
        replay = checked["replay"]
        own = replay["own"]
        result.update(
            violations=replay["violations"], findings=replay["findings"],
            win_fires=[a["at"] for a in own["win"].get("activations") or []],
            lose_fires=[a["at"] for a in own["lose"].get("activations") or []],
            first_fire=own["first_fire"], conditional=replay["conditional"],
            timing_checked=replay["timing_checked"], b_inner=replay["b_inner"], other_tasks=replay["other_tasks"])
        lines += ["safety violations (must be none): " + ("none" if not replay["violations"] else ""),
                  *[f"  - {v}" for v in replay["violations"]], "on this pair's losing run: " + _own_fires(replay)]
        result["checked"] = checked
    elif problems:
        lines += ["problems:", *[f"  - {p}" for p in problems]]
    if stage == "replayed":
        lines.append("result: the patch passes the gate, the build, and the safety rules of replay. It can be loaded.")
    elif stage == "no_transferable_defect":
        lines.append("result: defect.json says there is no transferable defect; there is no patch to check.")
    result["report"] = "\n".join(lines) + "\n"
    dump_json(work / "result.json", {k: v for k, v in result.items() if k != "checked"})
    return result


def _own_fires(replay: dict[str, Any]) -> str:
    """Whether and where the patch acts on the losing run it was written for: the one thing about where
    it acts that the session report shows; whether that moment fits is left to the agent."""
    if not replay["conditional"]:
        return "the patch has no run-dependent effect (it acts the same at session start, or only adds a tool)"
    fires = [a["at"] for a in replay["own"]["lose"].get("activations") or []]
    if not fires:
        return "the patch never acts"
    return f"the patch acts at steps: {_steps(fires)}"


def _steps(steps: list[Any]) -> str:
    if not steps:
        return "none"
    shown = ", ".join(str(s) for s in steps[:20])
    return shown + (f", ... ({len(steps)} in all)" if len(steps) > 20 else "")


def _success_report(steps: list[dict[str, Any]]) -> str:
    if not steps:
        return "steps where the patch acted on other tasks' successful runs: none\n"
    lines = ["steps where the patch first acted on other tasks' successful runs (other tasks; describe any misfit"
             " in general terms, never quote them):"]
    lines += [f"  - {json.dumps(s, ensure_ascii=False)}" for s in steps]
    return "\n".join(lines) + "\n"


def materialize_checked(result: dict[str, Any], dest: Path) -> dict[str, Any]:
    """Materialize a replayed patch as a loadable bundle."""
    checked = result["checked"]
    return materialize(dest=dest, bundle=ModuleBundle.from_dict(checked["gated"]["bundle"]),
                       library=checked["library"], dsh_source_fingerprint=dsh_source_fingerprint(),
                       candidate_manifest=checked["manifest"])
