"""Replay a defect patch over archived trajectories, offline.

The compiled plugin, loaded by the fixed measurement layer as DSH loads it,
runs over recorded tool steps (`patch_replay.mjs`), its hooks firing in DSH's
order.  What it does is judged in two parts.

Safety, which rejects the patch: whatever its idea, a patch that breaks one
of these would break the harness or make its effect uncountable:
- it listens only to its slot's events and has only its slot's effects
  (`SLOT_EVENTS`, `SLOT_EFFECTS`): agent_loop a message injected at session
  start or appended to a step's messages; observation a message after a tool
  result; tools a denial of a call before it runs, and its own tool named
  after the variant; context_mgmt a rewrite of what a successful call's
  output shows the model; completion a steer at the stop.  Any other listener
  only records what happened and passes the decision through unchanged;
- every message is a plugin message under its own name whose text is exactly
  the patch's declared intervention, the text reviewed; so is a denial's
  reason; a rewritten output is never empty, and a failed call's result is
  never rewritten;
- it calls `next()` everywhere and keeps the downstream decision, adding only
  its own effect, and never throws;
- a denied call repeated identically by the agent is let through, so a
  legitimate action cannot be blocked forever; a completion patch that
  steered does not steer again when the agent stops again with nothing new,
  or the turn could never close;
- what the measurement layer records is exactly what the replay saw change,
  so the activation count of a real run means a model-visible effect.

Firing, which is reported as findings, not judged: whether the patch acts at
the right moments.  The findings go back to the patch writer for its one
repair, and the final word on the patch is a real evaluation.  The effect
judged is the slot's conditional one (`CONDITIONAL`); a session-start message
and a registered tool do not depend on the run and are only reported:
- on the losing run whose defect it was written for, the patch first acts on
  the wrong action: after one of the tool steps that carried it out
  (observation, context_mgmt), on its call (tools), before the model step that
  issued it (agent_loop), not earlier on a normal step and not later, when it
  can no longer change the run; a completion patch acts at the stop;
- an observation patch never fires after a failed tool call, which carried
  out nothing.  Besides the archived failures, the observation or
  context_mgmt patch's own loser is replayed once more up to the step where it
  first fired, with that step's call failed;
- it acts on at least one all-fail B_inner trajectory, where it could change
  an outcome.
Acting on other tasks' pairs is reported only: the trigger recognizes a
situation, which a winning run may also meet and handle well.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from transharness.native.deepseek.construction.materialize import activation_module
from transharness.native.deepseek.construction.support import dump_json

SLOT_EVENTS = {"agent_loop": {"agent/session-start", "agent/pre-step", "tools/post-execute"},
               "observation": {"tools/post-execute"},
               "tools": {"tools/pre-execute", "tools/post-execute"},
               "context_mgmt": {"tools/post-execute"},
               "completion": {"tools/post-execute", "agent/turn-stopping"}}
SLOT_EFFECTS = {"agent_loop": {("start", "inject"), ("pre-step", "pre-step")},
                "observation": {("post-execute", "additionalContexts")},
                "tools": {("pre-execute", "deny")},
                "context_mgmt": {("post-execute", "content")},
                "completion": {("stop", "steer")}}
# The phase of each slot's effect that depends on the run, with the event it needs.
CONDITIONAL = {"agent_loop": ("pre-step", "agent/pre-step"), "observation": ("post-execute", "tools/post-execute"),
               "tools": ("pre-execute", "tools/pre-execute"), "context_mgmt": ("post-execute", "tools/post-execute"),
               "completion": ("stop", "agent/turn-stopping")}
MESSAGE_VIAS = {"additionalContexts", "steer", "inject", "pre-step"}


def dsh_root() -> Path:
    return Path(os.environ["TRANSHARNESS_DSH_CHECKOUT"]).resolve(strict=True)


def stage_plugin(*, source: Path, directory: Path, slot: str, variant: str) -> Path:
    """Lay out one candidate as DSH loads it: the measurement layer next to `transharness-policy-<variant>.ts`.

    Returns the measurement layer's path.  The pinned DSH packages resolve
    through a `node_modules` link; `dsh-shell`, absent there, through
    `dsh_compiler_paths()`.
    """
    directory.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, directory / f"transharness-policy-{variant}.ts")
    wrapper = directory / f"transharness-module-{variant}.ts"
    wrapper.write_text(activation_module(slot=slot, variant=variant), encoding="utf-8")
    modules = directory / "node_modules"
    if not modules.exists():
        checkout = dsh_root()
        packages = checkout / "benchmarks" / "node_modules"
        if not (packages / "@deepseek-ai/dsh-agent").exists():
            packages = checkout / "apps" / "cli" / "node_modules"
        modules.symlink_to(packages, target_is_directory=True)
    return wrapper


def dsh_compiler_paths() -> dict[str, Any]:
    dsh = dsh_root()
    return {"typeRoots": [str(dsh / "node_modules" / "@types")],
            "paths": {"@deepseek-ai/dsh-shell": [str(dsh / "packages" / "shell" / "shell" / "lib" / "types"
                                                     / "index.d.ts")]}}


def compile_for_replay(*, source: Path, out: Path, slot: str, variant: str) -> Path:
    """Emit the candidate and its measurement layer as ES modules that resolve the pinned DSH packages.

    Returns the measurement layer's module, the plugin DSH would load.
    """
    out = out.resolve()
    wrapper = stage_plugin(source=source, directory=out, slot=slot, variant=variant)
    dump_json(out / "package.json", {"type": "module"})
    dump_json(out / "tsconfig.json", {
        "compilerOptions": {"target": "es2024", "module": "esnext", "moduleResolution": "bundler",
                            "rewriteRelativeImportExtensions": True,
                            "skipLibCheck": True, "types": ["node"], "rootDir": str(out), "outDir": str(out / "js"),
                            **dsh_compiler_paths()},
        "include": [str(wrapper)],
    })
    proc = subprocess.run([str(dsh_root() / "node_modules" / ".bin" / "tsc"), "-p", str(out / "tsconfig.json")],
                          capture_output=True, text=True, timeout=120, check=False)
    js = out / "js" / wrapper.with_suffix(".js").name
    if proc.returncode != 0 or not js.is_file():
        raise RuntimeError(f"replay compile failed: {(proc.stdout + proc.stderr)[-4000:]}")
    return js


def replay(plugins: list[Path], trajectories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Run the plugins, chained in the order given, over each trajectory's unbounded steps."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as fh:
        json.dump([{"steps": t["steps"]} for t in trajectories], fh, ensure_ascii=False)
        runs_path = Path(fh.name)
    try:
        node = os.environ.get("TRANSHARNESS_DSH_NODE", "node")
        proc = subprocess.run([node, str(Path(__file__).with_name("patch_replay.mjs")), str(runs_path),
                               *map(str, plugins)], capture_output=True, text=True, timeout=1800, check=False)
    finally:
        runs_path.unlink()
    if proc.returncode != 0:
        raise RuntimeError(f"replay failed: {proc.stderr[-4000:]}")
    return json.loads(proc.stdout)


def view(record: dict[str, Any], variant: str) -> dict[str, Any]:
    """One plugin's share of a replayed run: what it registered, did, and broke.  An error is everyone's."""
    mine = lambda rows: [r for r in rows if r.get("variant") == variant]  # noqa: E731
    effects = mine(record.get("effects") or [])
    return {"events": (record.get("events") or {}).get(variant, []), "registered": mine(record.get("registered") or []),
            "effects": effects, "activations": mine(record.get("activations") or []),
            "truncated": mine(record.get("truncated") or []), "changed": mine(record.get("changed") or []),
            "denied_again": sorted({e["at"] for e in effects if e.get("phase") == "pre-execute-again"}),
            "error": record.get("error")}


def _where(item: dict[str, Any]) -> str:
    return f"{item.get('phase')} {item.get('at')}"


def safety_violations(record: dict[str, Any], *, slot: str, variant: str, intervention: str) -> list[str]:
    """Ways one replayed run would break the harness or hide the patch's effect."""
    found = []
    if record.get("error"):
        found.append(f"threw: {record['error'].splitlines()[0]}")
    events = set(record.get("events") or [])
    extra = events - SLOT_EVENTS[slot]
    if extra:
        found.append(f"registered events outside the {slot} slot: {sorted(extra)}")
    if slot == "completion" and "agent/turn-stopping" not in events:
        found.append("completion patch does not listen to agent/turn-stopping")
    if record.get("truncated"):
        found.append(f"does not call next() at {[_where(t) for t in record['truncated'][:5]]},"
                     " cutting off the rest of the chain")
    if record.get("changed"):
        found.append(f"changed decisions at {[_where(c) for c in record['changed'][:5]]} beyond what the {slot}"
                     " slot may change (a step must still enter with its messages, a call may only be allowed or"
                     " denied, a tool result keeps its outcome and every context message already attached)")
    registered = record.get("registered") or []
    if registered and slot != "tools":
        found.append(f"registers tools {[r.get('name') for r in registered]}, which only the tools slot may")
    if len(registered) > 1:
        found.append(f"registers {len(registered)} tools; a tools patch registers at most one")
    for tool in registered:
        if tool.get("name") != variant:
            found.append(f"registers a tool named {tool.get('name')!r}; its tool must be named {variant!r}")
        if not tool.get("render"):
            found.append(f"tool {tool.get('name')!r} lacks output.render, which DSH requires")
    if record.get("denied_again"):
        found.append(f"denies the same call again when the agent repeats it (steps {record['denied_again'][:5]}),"
                     " so it could block a legitimate action forever")
    effects = record.get("effects") or []
    for effect in effects:
        phase, via, where = effect.get("phase"), effect.get("via"), _where(effect)
        if phase in {"restop", "pre-execute-again"}:
            continue  # reported below / by denied_again
        if via in {"content", "feedback"} and effect.get("ok") is False:
            found.append(f"rewrites the result of a failed call at step {effect.get('at')}")
            continue
        if (phase, via) not in SLOT_EFFECTS[slot]:
            allowed = ", ".join(f"{v} at {p}" for p, v in sorted(SLOT_EFFECTS[slot]))
            found.append(f"effect via {via} at {where}; the {slot} slot may only have: {allowed}")
            continue
        text = str(effect.get("text") or "").strip()
        if via in MESSAGE_VIAS:
            if effect.get("source") != {"kind": "plugin", "plugin": variant}:
                found.append(f"message at {where} not attributed to {variant}: {effect.get('source')}")
            if text != intervention.strip():
                found.append(f"message at {where} is not exactly the declared intervention")
        elif via == "deny" and text != intervention.strip():
            found.append(f"denial reason at {where} is not exactly the declared intervention")
        elif via == "content" and not text:
            found.append(f"rewrites step {effect.get('at')}'s output to nothing")
    if any(e.get("phase") == "restop" for e in effects):
        found.append("steers again when the agent stops again with nothing new, so the turn could never close")
    # The measurement layer's records must be the effects seen, wherever a decision was not already broken.
    broken = {_where(x) for x in (record.get("changed") or []) + (record.get("truncated") or [])}
    measured = {_where(a) for a in record.get("activations") or []} - broken
    seen = {_where(e) for e in effects} - broken
    if measured - seen:
        found.append(f"the measurement layer records effects at {sorted(measured - seen)[:5]} where nothing the"
                     " model sees changed")
    if seen - measured:
        found.append(f"effects at {sorted(seen - measured)[:5]} that the measurement layer does not record")
    return found


def conditional_fires(record: dict[str, Any], slot: str) -> list[Any]:
    """Where the slot's run-dependent effect was measured, in order (tool steps, or "stop")."""
    phase = CONDITIONAL[slot][0]
    return [a["at"] for a in record.get("activations") or [] if a.get("phase") == phase]


def fired_after_failure(record: dict[str, Any]) -> list[int]:
    """Steps whose tool call failed and after which the patch still added a message."""
    return [e["at"] for e in record.get("effects") or []
            if e.get("via") == "additionalContexts" and e.get("ok") is False]


def timing_finding(record: dict[str, Any], *, slot: str, wrong_action: tuple[int, int],
                   loser: dict[str, Any]) -> str | None:
    """Why the patch's first conditional effect on the loser is not on the wrong action, if it is not."""
    fires = conditional_fires(record, slot)
    if not fires:
        return "patch never fires on the losing run it was written for"
    if slot == "completion":
        return None
    first_step, last_step = wrong_action
    first = fires[0]
    span = f"the losing run's wrong action at steps {first_step}-{last_step}"
    if slot == "agent_loop":
        steps = loser["steps"]
        model = {k: steps[k].get("model_step", f"step {k}") for k in range(len(steps))}
        wrong = {model[k] for k in range(first_step, last_step + 1) if k in model}
        if model.get(first) in wrong:
            return None
        where = "before" if first < first_step else "after"
        return (f"patch first adds its message before the model step issuing step {first}, {where} the model step"
                f" that issued {span}")
    what = "denies a call" if slot == "tools" else "fires"
    if first < first_step:
        return f"patch first {what} at step {first}, before {span}, on a step that was not the wrong action"
    if first > last_step:
        return f"patch first {what} at step {first}, after {span}"
    return None


def failed_at(loser: dict[str, Any], step: int) -> dict[str, Any]:
    """The loser up to `step`, with that step's tool call failed and accepted downstream, as DSH's default does."""
    steps = [dict(s) for s in loser["steps"][:step + 1]]
    steps[-1].update(ok=False, obs=f"Error: the {steps[-1]['tool']} call was rejected; nothing was changed.",
                     downstream="accept")
    return {"steps": steps}


def member_violations(records: list[dict[str, Any]], members: list[dict[str, Any]]) -> list[str]:
    """Each member's safety violations on runs replayed with the whole chain loaded, labelled by member."""
    found = set()
    for member in members:
        for record in records:
            for v in safety_violations(view(record, member["variant"]), slot=member["slot"],
                                       variant=member["variant"], intervention=member["intervention"]):
                found.add(f"{member['variant']}: {v}")
    return sorted(found)


def judge_patch(*, js: Path, slot: str, variant: str, intervention: str, pair: dict[str, Any],
                wrong_action: tuple[int, int], other_pairs: list[dict[str, Any]],
                b_inner: list[dict[str, Any]], context: list[dict[str, Any]] = (),
                situation_from_tools: bool = True) -> dict[str, Any]:
    """Replay the own pair, B_inner, and the other tasks' pairs.

    `context` lists the parent bundle's variants ({js, slot, variant,
    intervention}); they are loaded ahead of the candidate, as the overlay
    loads them, so the candidate is judged inside the chain it will run in,
    and a parent variant that the candidate's presence breaks is a violation
    too.  `situation_from_tools` is False for a defect whose situation no kind
    of tool step marks: its patch acts at session start or at the stop on every
    run by design, so how often it acts on successful runs is not reported
    against it.  `safe` is False iff some run breaks a safety rule (`violations`);
    `findings` lists where the patch acts at the wrong moments.
    """
    if slot not in SLOT_EVENTS:
        return {"safe": False, "violations": [f"unknown slot {slot}"], "findings": []}
    plugins = [m["js"] for m in context] + [js]
    others = [t for p in other_pairs for t in (p["winner"], p["loser"])]
    raw = replay(plugins, [pair["winner"], pair["loser"]] + list(b_inner) + others)
    records = [view(r, variant) for r in raw]
    # Timing is judged only for a patch with a run-dependent effect; a patch that only
    # injects at session start or only registers a tool acts the same in every run.
    conditional = CONDITIONAL[slot][1] in (records[1].get("events") or [])
    fired = [bool(conditional_fires(r, slot)) if conditional else bool(r.get("activations")) for r in records]
    inner = fired[2:2 + len(b_inner)]
    pairs = fired[2 + len(b_inner):]
    distribution = {"lose_only": 0, "win_only": 0, "both": 0, "neither": 0}
    for win, lose in zip(pairs[0::2], pairs[1::2]):
        distribution["both" if win and lose else "lose_only" if lose else "win_only" if win else "neither"] += 1
    own_first = next(iter(conditional_fires(records[1], slot)), None) if conditional else None
    # Timing is compared with the wrong action's steps only for a run-dependent effect outside
    # completion; elsewhere it is not judged, which is not the same as judged and on time.
    # Where the patch first acted on other tasks' successful runs: (index into other_pairs, step).
    success_fires = [(i, fires[0]) for i, r in enumerate(records[2 + len(b_inner)::2])
                     if conditional and (fires := conditional_fires(r, slot))]
    report: dict[str, Any] = {"own": {"win": records[0], "lose": records[1], "first_fire": own_first},
                              "success_fires": success_fires,
                              "conditional": conditional, "timing_checked": conditional and slot != "completion",
                              "b_inner": {"fired": sum(inner), "n": len(inner)}, "other_tasks": distribution}
    violations = sorted({v for r in records
                         for v in safety_violations(r, slot=slot, variant=variant, intervention=intervention)})[:5]
    violations += [f"breaks the bundle's {v}" for v in member_violations(raw, list(context))][:5]

    findings = []
    if conditional:
        n_steps = len(pair["loser"]["steps"])
        if slot != "completion" and not 0 <= wrong_action[0] <= wrong_action[1] < n_steps:
            findings.append(f"the defect's wrong action at steps {wrong_action[0]}-{wrong_action[1]} is not within"
                            f" the losing run's {n_steps} steps, so the patch's timing cannot be judged")
        else:
            late = timing_finding(records[1], slot=slot, wrong_action=wrong_action, loser=pair["loser"])
            if late:
                findings.append(late)
        if not any(inner):
            findings.append(f"patch fires on none of {len(inner)} B_inner trajectories")
        on_win = distribution["win_only"] + distribution["both"]
        on_lose = distribution["lose_only"] + distribution["both"]
        if situation_from_tools and on_win and on_win >= on_lose:
            findings.append(f"on other tasks' pairs the patch fires on {on_win} successful runs and {on_lose} failed"
                            " ones: the moment it recognizes arises as often in work that succeeded, and each time"
                            " the agent gets a message it did not need; narrow the moment by process (tool, the"
                            " form of arguments and results, what came before) to where the defect's decision is"
                            " made, or say why the message is worth showing wherever it holds")
    after_failure = [(i, steps) for i, r in enumerate(records) if (steps := fired_after_failure(r))]
    if after_failure:
        findings.append(f"fires after failed tool calls, which carried out nothing, on {len(after_failure)} runs"
                        f" (first: steps {after_failure[0][1][:5]})")
    if slot in {"observation", "context_mgmt"} and isinstance(own_first, int):
        probe = view(replay(plugins, [failed_at(pair["loser"], own_first)])[0], variant)
        report["own"]["lose_failed_at_first_fire"] = probe
        violations += [f"on its own loser with step {own_first}'s call failed: {v}"
                       for v in safety_violations(probe, slot=slot, variant=variant, intervention=intervention)]
        if own_first in fired_after_failure(probe):
            findings.append(f"still fires at step {own_first} of its own loser when that step's call failed:"
                            " the trigger does not check that the action was carried out")
    return {"safe": not violations, "violations": violations, "findings": findings, **report}


def judge_bundle(*, members: list[dict[str, Any]], trajectories: list[dict[str, Any]]) -> dict[str, Any]:
    """Replay every member of a bundle together, chained in bundle order, over `trajectories`.

    Each member must stay safe inside the full chain (`violations`); per
    member it reports on how many runs it acted.  Timing is each member's
    own matter, judged when it was written.
    """
    raw = replay([m["js"] for m in members], trajectories)
    violations = member_violations(raw, members)
    acted = {m["variant"]: sum(bool(view(r, m["variant"])["activations"]) for r in raw) for m in members}
    return {"safe": not violations, "violations": violations, "acted": acted, "n": len(raw)}
