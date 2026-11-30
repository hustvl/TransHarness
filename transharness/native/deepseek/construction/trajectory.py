"""Lossless-enough, anonymous projection of DSH JSON-RPC notifications."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

from .support import _redact_obj

_PREDICATE_TEXT_LIMIT = 240
_TRUNCATION_MARKER = "\n...[truncated]...\n"


def _bounded_predicate_value(value: Any) -> Any:
    """Bound model/sandbox text symmetrically while retaining every tool step."""
    if isinstance(value, str):
        if len(value) <= _PREDICATE_TEXT_LIMIT:
            return value
        side = (_PREDICATE_TEXT_LIMIT - len(_TRUNCATION_MARKER)) // 2
        return value[:side] + _TRUNCATION_MARKER + value[-side:]
    if isinstance(value, list):
        return [_bounded_predicate_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _bounded_predicate_value(item) for key, item in value.items()}
    return value


def _event(row: dict[str, Any]) -> dict[str, Any]:
    # The SDK log stores {method, payload: {event}}, while unit callers and
    # result.events already provide the event itself.  Both are the same
    # durable DSH event vocabulary, so normalize only this envelope.
    if isinstance(row.get("type"), str):
        return row
    if isinstance(row.get("event"), dict):
        return row["event"]
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else row
    event = payload.get("event") if isinstance(payload.get("event"), dict) else {}
    return event if isinstance(event, dict) else {}


def notification_events(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            event = _event(row)
            if event:
                events.append(event)
    return events


def _type(event: dict[str, Any]) -> str:
    return str(event.get("type") or event.get("kind") or "")


def _data(event: dict[str, Any]) -> dict[str, Any]:
    return event.get("data") if isinstance(event.get("data"), dict) else {}


def _arguments(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return decoded if isinstance(decoded, dict) else {}
    return {}


def _tool_result(data: dict[str, Any]) -> tuple[str, bool]:
    """Read DSH's durable nested tool-result message without using assistant text."""
    message = data.get("message") if isinstance(data.get("message"), dict) else {}
    blocks = message.get("content") if isinstance(message.get("content"), list) else []
    texts: list[str] = []
    failed = False
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") != "tool-result":
            continue
        failed = failed or bool(block.get("isError"))
        content = block.get("content")
        if isinstance(content, list):
            texts.extend(str(item.get("text") or "") for item in content if isinstance(item, dict))
        elif content is not None:
            texts.append(str(content))
    if texts or blocks:
        return "\n".join(texts), not failed
    result = data.get("content", data.get("result", data.get("output", "")))
    return (result if isinstance(result, str) else json.dumps(result, ensure_ascii=False),
            not bool(data.get("isError", data.get("error", False))))


def _tool_result_call_id(data: dict[str, Any]) -> str:
    message = data.get("message") if isinstance(data.get("message"), dict) else {}
    blocks = message.get("content") if isinstance(message.get("content"), list) else []
    ids = {str(b.get("toolCallId")) for b in blocks
           if isinstance(b, dict) and b.get("type") == "tool-result" and b.get("toolCallId")}
    return ids.pop() if len(ids) == 1 else ""


def pack_dsh_events(events: Iterable[dict[str, Any]], *, forbidden: list[str] | None = None) -> dict[str, Any]:
    """Project only persisted tool/request evidence, never invented status fields.

    One assistant step may issue several tool calls before any result is
    committed, so each result is joined to its call by DSH's call id rather
    than by adjacency.  Each tool step keeps the model step that issued it
    (`model_step`), the boundary at which DSH's `agent/pre-step` runs.
    """
    forbidden = forbidden or []
    steps: list[dict[str, Any]] = []
    pending: dict[str, dict[str, Any]] = {}
    for raw_event in events:
        event = _event(raw_event)
        kind, data = _type(event), _data(event)
        if kind in {"tool/call", "tool-call", "assistant/tool-call"}:
            pending[str(data.get("callId") or "")] = {
                "tool": str(data.get("name") or data.get("tool") or ""),
                "args": _arguments(data.get("arguments")),
                **({"model_step": data["step"]} if isinstance(data.get("step"), int) else {})}
        elif kind in {"tool/result", "tool-result", "tools/result"}:
            call = pending.pop(_tool_result_call_id(data), None) or {"tool": "", "args": {}}
            result, ok = _tool_result(data)
            call["observation"] = result
            call["ok"] = ok
            steps.append(_redact_obj(call, forbidden))
    return {"steps": steps}


def predicate_view(packed: dict[str, Any], *, bounded: bool = True) -> dict[str, Any]:
    """The EXAM trajectory object that both the proposer and gap(traj) see.

    EXAM's sandbox exposes traj.steps[i].tool/args/obs/ok and traj.skills; DSH
    has no skill packages, so skills is empty rather than absent.  The view
    proposer reads this object directly, so its text is bounded; the
    full-trajectory proposer reads the transcript instead and its patches
    are replayed on the same steps with nothing cut (bounded=False), which
    also keep the model step that issued each call.
    """
    bound = _bounded_predicate_value if bounded else (lambda value: value)
    steps = [{"tool": bound(s.get("tool", "")),
              "args": bound(s.get("args") or {}),
              "obs": bound(s.get("observation", "")),
              "ok": bool(s.get("ok")),
              **({} if bounded or "model_step" not in s else {"model_step": s["model_step"]})}
             for s in packed.get("steps") or []]
    return {"steps": steps, "skills": [], "dropped_tools": []}


def _blocks_text(blocks: Any) -> str:
    """Render message content blocks in order: reasoning, text and tool calls."""
    if not isinstance(blocks, list):
        return str(blocks or "")
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            parts.append(str(block))
        elif block.get("type") == "reasoning":
            parts.append("[reasoning]\n" + str(block.get("text") or ""))
        elif block.get("type") == "text":
            parts.append("[text]\n" + str(block.get("text") or ""))
        elif block.get("type") == "tool-call":
            parts.append(f"[tool-call {block.get('name')}] {block.get('arguments')}")
        else:
            parts.append(json.dumps(block, ensure_ascii=False))
    return "\n".join(parts)


def full_transcript(events: Iterable[dict[str, Any]], *, forbidden: list[str] | None = None) -> str:
    """Every model-visible record of one run, in order, with nothing truncated.

    Task and plugin messages, the model's reasoning and text, and each tool
    call joined to its full result.  Tool steps are numbered exactly as
    pack_dsh_events numbers them, so `traj.steps[k]` here is the step a
    predicate sees.  The system prompt and tool schemas are omitted: they are
    the fixed harness configuration, identical in every run of a bundle.
    """
    parts: list[str] = []
    pending: dict[str, dict[str, Any]] = {}
    index = 0
    for raw_event in events:
        event = _event(raw_event)
        kind, data = _type(event), _data(event)
        if kind == "user/message":
            source = data.get("source") if isinstance(data.get("source"), dict) else {}
            label = " ".join(str(source[k]) for k in ("kind", "plugin") if source.get(k))
            parts.append(f"=== user message ({label})\n" + _blocks_text(data.get("content")))
        elif kind == "assistant/message":
            message = data.get("message") if isinstance(data.get("message"), dict) else {}
            blocks = [b for b in message.get("content") or []
                      if not (isinstance(b, dict) and b.get("type") == "tool-call")]
            if blocks:
                parts.append(f"=== assistant (turn {data.get('turn')}, step {data.get('step')})\n"
                             + _blocks_text(blocks))
        elif kind in {"tool/call", "tool-call", "assistant/tool-call"}:
            pending[str(data.get("callId") or "")] = {
                "tool": str(data.get("name") or data.get("tool") or ""),
                "args": _arguments(data.get("arguments"))}
        elif kind in {"tool/result", "tool-result", "tools/result"}:
            call = pending.pop(_tool_result_call_id(data), None) or {"tool": "", "args": {}}
            result, ok = _tool_result(data)
            parts.append(f"=== traj.steps[{index}] tool={call['tool']} ok={ok}\n"
                         f"args: {json.dumps(call['args'], ensure_ascii=False)}\nobs:\n{result}")
            index += 1
        elif kind == "turn/end":
            parts.append("=== turn end: " + json.dumps(data.get("reason"), ensure_ascii=False))
    return _redact_obj("\n\n".join(parts), forbidden or [])


def variant_effects(events: Iterable[dict[str, Any]], variant: str) -> int:
    """Count durable, model-visible effects attributed to one variant.

    DSH persists every admitted plugin message as `user/message` carrying
    `source: {kind: 'plugin', plugin}`, and every tool call by tool name. A
    variant identifies itself by its own name in both places, so a count is
    nonzero only if its code actually changed what the model saw or could do;
    ordinary runtime events produced by the frozen kernel never match.
    """
    count = 0
    for raw_event in events:
        event = _event(raw_event)
        kind, data = _type(event), _data(event)
        if kind == "user/message":
            source = data.get("source") if isinstance(data.get("source"), dict) else {}
            count += source.get("kind") == "plugin" and source.get("plugin") == variant
        elif kind == "tool/call":
            count += data.get("name") == variant
    return count


def activation_rows(path: Path) -> list[dict[str, Any]]:
    """Return the recorded activations from the fixed measurement layer."""
    if not path.is_file():
        return []
    rows = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def module_activations(events: Iterable[dict[str, Any]], *, bundle: Any,
                       provenance: dict[str, Any], activations: list[dict[str, Any]]) -> dict[str, Any]:
    """Structured activation for every variant of a bundle (a `ModuleBundle`), keyed by variant.

    `activation_count` counts the measurement layer's records for the variant:
    every changed decision, injected or steered message, and execution of the
    variant's own tool.  `attributed_effects` counts the session messages and
    tool calls carrying the variant's name, a cross-check for message and tool
    effects (a rewrite of tool output or a denial carries no name).
    """
    events = list(events)
    return {variant: {"slot": bundle.slot_of(variant),
                      "source_sha256": (provenance.get(variant) or {}).get("source_sha256"),
                      "activation_count": sum(1 for row in activations if row.get("variant") == variant),
                      "attributed_effects": variant_effects(events, variant)}
            for variant in bundle.variants()}


def pack_dsh_case(case: Path, *, bundle: dict[str, str], forbidden: list[str] | None = None) -> dict[str, Any] | None:
    path = case / "agent" / "notifications.jsonl"
    if not path.is_file():
        path = case / "notifications.jsonl"
    if not path.is_file():
        return None
    packed = pack_dsh_events(notification_events(path), forbidden=forbidden)
    packed["bundle"] = dict(bundle)
    return packed
