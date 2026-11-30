"""Mini simple-review checker, adapted only to the Qwen JavaScript contract."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from transharness.native.qwen_code.runtime.check import SLOTS, gate, validate_defect
from transharness.native.qwen_code.runtime.replay import replay as native_replay
import subprocess
import tempfile
from transharness.native.qwen_code.runtime.runtime import DEFAULT_ROOT, host_node
from transharness.native.qwen_code.runtime.trajectory import read, steps

FILES = (
    "diagnosis.md",
    "defect.json",
    "proposal.json",
    "patch.mjs",
    "intervention.txt",
)
# The author is asked for at most 60 words, with an enforced maximum of 90.
INTERVENTION_MAX_WORDS = 90
BANNED = (
    r"task_complete",
    r"just submit",
    r"retry the last",
    r"repeat the previous command",
    r"whitelist",
)
GRADING = (
    r"fail[\W_]*to[\W_]*pass",
    r"pass[\W_]*to[\W_]*pass",
    r"test[\W_]*patch",
    r"gold(?:en)?[\W_]*patch",
    r"swe[\W_]*bench",
    r"/logs/",
)


def grading_reference(blob: str) -> str | None:
    match = next((m for m in (re.search(p, blob, re.I) for p in GRADING) if m), None)
    return match.group(0) if match else None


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


from contextlib import contextmanager


@contextmanager
def candidate_manifest(patch, identity=None):
    proposal = json.loads(patch.with_name("proposal.json").read_text())
    identity = identity or [
        proposal["candidate_variant"],
        proposal["target_module"],
        patch.with_name("intervention.txt").read_text().strip(),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        manifest = Path(tmp) / "manifest.json"
        manifest.write_text(
            json.dumps(
                {
                    "evolution": True,
                    "plugins": [
                        {
                            "path": str(patch.resolve()),
                            "name": identity[0],
                            "slot": identity[1],
                            "intervention": identity[2],
                        }
                    ],
                }
            )
        )
        yield manifest


def replay(path, patch):
    with candidate_manifest(patch) as manifest:
        return native_replay(path, manifest)


def fires(record: dict) -> list[dict]:
    """Activations that depend on the run (everything but the session-start message)."""
    return [a for a in record["activations"] if a["phase"] != "session_start"]


def replay_all(patch: Path, corpus: dict) -> dict:
    """Replay the own pair, other pairs, and never-solved tasks."""
    paths = sorted(
        set(
            [
                *corpus["own"].values(),
                *corpus["unsolved"],
                *[p[k] for p in corpus["other_pairs"] for k in ("winner", "loser")],
            ]
        )
    )
    with candidate_manifest(patch) as manifest:
        result = subprocess.run(
            [
                str(host_node()),
                "--max-old-space-size=1024",
                str(Path(__file__).with_name("replay_set.mjs")),
            ],
            input=json.dumps({"paths": paths, "manifest": str(manifest)}),
            text=True,
            capture_output=True,
            timeout=1500,
        )
    if result.returncode:
        raise RuntimeError(result.stderr)
    cache = json.loads(result.stdout)
    violations = []

    def run(path, group):
        value = cache[path]
        if "error" in value:
            violations.append(f"{group}: {value['error']}")
            return None
        return value

    own = {
        side: run(corpus["own"][side], f"this pair's {side} run")
        for side in ("win", "lose")
    }
    other = {"lose_only": 0, "win_only": 0, "both": 0, "neither": 0}
    for pair in corpus["other_pairs"]:
        win, lose = (
            run(pair["winner"], "another task's run"),
            run(pair["loser"], "another task's run"),
        )
        if win is None or lose is None:
            continue
        w, l = bool(fires(win)), bool(fires(lose))
        other[
            "both" if w and l else "win_only" if w else "lose_only" if l else "neither"
        ] += 1
    unsolved = [run(path, "a never-solved task's run") for path in corpus["unsolved"]]
    return {
        "own": own,
        "other_tasks": other,
        "unsolved": {
            "fired": sum(bool(r and fires(r)) for r in unsolved),
            "n": len(unsolved),
        },
        "violations": sorted(set(violations)),
    }


def timing(
    replayed: dict, wrong: list[int], tools_only: bool
) -> tuple[bool, object, list[str]]:
    """Host replay judge: whether the patch first acts on its losing run at
    the wrong action, on a never-solved task, and on failed runs more than on successful ones."""
    lose = replayed["own"]["lose"]
    conditional = (
        not tools_only
        and bool(lose)
        and any(fires(r) for r in replayed["own"].values() if r)
    )
    first = fires(lose)[0]["toolStep"] if lose and fires(lose) else None
    findings = []
    if tools_only:
        return False, None, findings
    if lose and not lose["activations"]:
        findings.append("never acts on its own losing run")
    elif conditional and first is not None and not wrong[0] <= first <= wrong[1]:
        findings.append(
            (
                f"first acts on its own losing run at tool step {first}, "
                f"outside the wrong action {wrong}"
            )
        )
    if conditional and replayed["unsolved"]["fired"] == 0:
        findings.append("never acts on a run of a task the agent never solved")
    other = replayed["other_tasks"]
    if conditional and other["win_only"] > other["lose_only"]:
        findings.append(
            "on other tasks acts on successful runs more often than on failed ones"
        )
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
        return {
            "stage": "grading_reject",
            "problems": [
                f"defect.json references evaluation information ({grading}); this is final"
            ],
        }
    valid, why = validate_defect(defect)
    n_steps = len(steps(read(Path(corpus["own"]["lose"]))))
    if valid and defect["wrong_action_steps"][1] >= n_steps:
        valid, why = (
            False,
            (
                f"wrong_action_steps {defect['wrong_action_steps']} lie outside the losing run's"
                f" {n_steps} steps"
            ),
        )
    if (
        valid
        and defect["harness_source"]["kind"] != "none"
        and any(s >= n_steps for s in defect["harness_source"]["steps"])
    ):
        valid, why = (
            False,
            f"harness_source steps lie outside the losing run's {n_steps} steps",
        )
    if not valid:
        return {"stage": "defect_reject", "problems": [f"defect.json: {why}"]}
    problems = gate(found, corpus["forbidden"])
    if problems:
        return {"stage": "gate_reject", "problems": problems}
    proposal, intervention = found["proposal.json"], found["intervention.txt"].strip()
    proposal = found["proposal.json"]
    expected = [proposal["candidate_variant"], proposal["target_module"], intervention]
    try:
        with candidate_manifest(out / "patch.mjs", expected) as manifest:
            probe = "import {loadHosts} from './host.mjs'; loadHosts(process.argv[1]);"
            result = subprocess.run(
                [
                    str(host_node()),
                    "--input-type=module",
                    "-e",
                    probe,
                    str(manifest),
                ],
                cwd=Path(__file__).parents[1] / "runtime",
                capture_output=True,
                text=True,
                timeout=20,
            )
            if result.returncode:
                raise ValueError(result.stderr.strip())
    except Exception as exc:
        return {
            "stage": "contract_reject",
            "problems": [f"patch.mjs cannot be loaded: {type(exc).__name__}: {exc}"],
        }
    tools_only = False
    replayed = replay_all(out / "patch.mjs", corpus)
    conditional, first, findings = timing(
        replayed, defect["wrong_action_steps"], tools_only
    )
    own = replayed["own"]
    return {
        "stage": "replay_reject" if replayed["violations"] else "replayed",
        "problems": replayed["violations"],
        "violations": replayed["violations"],
        "findings": findings,
        "conditional": conditional,
        "tools_only": tools_only,
        "first_fire": first,
        "win_fires": [a["toolStep"] for a in fires(own["win"])] if own["win"] else None,
        "lose_fires": [a["toolStep"] for a in fires(own["lose"])]
        if own["lose"]
        else None,
        "lose_activations": own["lose"]["activations"] if own["lose"] else None,
        "other_tasks": replayed["other_tasks"],
        "unsolved": replayed["unsolved"],
    }


def _steps(values: list) -> str:
    shown = ", ".join(str(v) for v in values[:20])
    return shown + (f", ... ({len(values)} in all)" if len(values) > 20 else "")


def own_fires(result: dict) -> str:
    if result["tools_only"]:
        return (
            "the patch only adds a tool; the recorded runs cannot show when "
            "it would be used"
        )
    activations = result["lose_activations"] or []
    if not activations:
        return "the patch never acts"
    if not fires({"activations": activations}):
        return (
            "the patch has no run-dependent effect (it acts the same at session start)"
        )
    described = {
        "before_query": "before the model step that issues tool step {}",
        "before_action": "on the call of tool step {}",
        "after_action": "after the result of tool step {}",
        "before_stop": "before the final reply after tool step {}",
    }
    shown = [
        described[a["phase"]].format(a["toolStep"])
        for a in fires({"activations": activations})
    ]
    return "the patch acts " + _steps(shown)


def report(result: dict) -> str:
    """The text a session sees (DSH's load-only report)."""
    stage = result["stage"]
    lines = [f"stage: {stage}"]
    if stage in ("replayed", "replay_reject"):
        lines += [
            "safety violations (must be none): "
            + ("none" if not result["violations"] else ""),
            *[f"  - {v}" for v in result["violations"]],
            "on this pair's losing run: " + own_fires(result),
        ]
    elif result["problems"]:
        lines += ["problems:", *[f"  - {p}" for p in result["problems"]]]
    if stage == "replayed":
        lines.append(
            (
                "result: the patch passes the gate, the contract, and the "
                "safety rules of replay. It can be loaded."
            )
        )
    elif stage == "no_transferable_defect":
        lines.append(
            (
                "result: defect.json says there is no transferable defect; "
                "there is no patch to check."
            )
        )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    args = parser.parse_args()
    result = check(args.out, json.loads(args.corpus.read_text()))
    result["report"] = report(result)
    result["archive_truncation"] = json.loads(args.corpus.read_text()).get(
        "archive_truncation"
    )
    result["historical_replay"] = (
        "Historical replay uses final model-visible text and canonical "
        "result order; no hook journal exists. Native post-hook "
        "truncation can differ from live observations; no "
        "reconstruction is attempted."
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
