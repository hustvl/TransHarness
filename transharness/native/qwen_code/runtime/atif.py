"""Native main-chat JSONL -> ATIF-v1.7, preserving native metadata and hook evidence.

The optional raw hook journal is essential to reproduce actual concurrent dispatch
order and pre-additionalContext/pre-scheduler-budget observations. It is evidence,
not serialized plugin Events. No hook text is removed by string matching.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path


def jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()
    ]


def convert(chat: Path, hooks: Path | None = None) -> dict:
    if hooks:
        errors = Path(hooks).with_name("errors.jsonl")
        if errors.exists() and errors.read_text().strip():
            raise ValueError(
                f"Native hook runner errors must be resolved before conversion: {errors}"
            )
    records = jsonl(chat)
    if not records or any("sessionId" not in r for r in records):
        raise ValueError(
            (
                "Expected native chat JSONL; stream requires its companion chat "
                "for native metadata"
            )
        )
    if len({r["sessionId"] for r in records}) != 1:
        raise ValueError("Multiple native sessions")
    result = {
        "schema_version": "ATIF-v1.7",
        "session_id": records[0]["sessionId"],
        "agent": {"name": "qwen-code", "version": "0.26.5"},
        "steps": [],
    }
    by_call = {}
    for record in records:
        kind = record["type"]
        if kind == "tool_result":
            native = record["toolCallResult"]
            call_id = native["callId"]
            if call_id not in by_call:
                continue  # Native internal calls never become main-agent calls.
            step = by_call[call_id]
            responses = [
                p["functionResponse"]
                for p in record["message"]["parts"]
                if "functionResponse" in p
            ]
            if len(responses) != 1 or responses[0]["id"] != call_id:
                raise ValueError("Unrepresentable native tool result")
            step.setdefault("observation", {"results": []})["results"].append(
                {
                    "source_call_id": call_id,
                    "content": json.dumps(responses[0]["response"], ensure_ascii=False),
                    "extra": {
                        "native_tool_result": native,
                        "native_uuid": record["uuid"],
                    },
                }
            )
            continue
        if kind == "assistant" and record.get("provenance") != "assistant_output":
            continue
        if kind not in ("assistant", "user") and not (
            kind == "system" and record.get("subtype") == "memory_catalog_snapshot"
        ):
            continue
        parts = record.get("message", {}).get("parts", [])
        step = {
            "step_id": len(result["steps"]) + 1,
            "source": "agent" if kind == "assistant" else kind,
            "message": "".join(
                p.get("text", "") for p in parts if not p.get("thought")
            ),
            "extra": {
                "native_uuid": record["uuid"],
                "native_type": kind,
                "native_subtype": record.get("subtype"),
                "native_provenance": record.get("provenance"),
            },
        }
        if kind == "assistant":
            step.update(
                reasoning_content="".join(
                    p.get("text", "") for p in parts if p.get("thought")
                ),
                model_name=record.get("model"),
                reasoning_effort="xhigh",
                llm_call_count=1,
            )
            step["extra"]["native_usage_metadata"] = record.get("usageMetadata", {})
            usage = record.get("usageMetadata", {})
            step["metrics"] = {
                "prompt_tokens": usage.get("promptTokenCount", 0),
                "completion_tokens": usage.get("candidatesTokenCount", 0),
                "cached_tokens": usage.get("cachedContentTokenCount", 0),
                "extra": {"thoughts_tokens": usage.get("thoughtsTokenCount", 0)},
            }
            calls = [
                {
                    "tool_call_id": p["functionCall"]["id"],
                    "function_name": p["functionCall"]["name"],
                    "arguments": p["functionCall"]["args"],
                }
                for p in parts
                if "functionCall" in p
            ]
            if calls:
                step["tool_calls"] = calls
                for call in calls:
                    if call["tool_call_id"] in by_call:
                        raise ValueError("Duplicate native main call")
                    by_call[call["tool_call_id"]] = step
            result["agent"]["model_name"] = record.get("model")
        result["steps"].append(step)
    if hooks:
        journal = jsonl(hooks)
        if any(r["input"]["session_id"] != result["session_id"] for r in journal):
            raise ValueError("Hook journal session mismatch")
        result["extra"] = {"native_hooks": journal}
        observations = {
            r["source_call_id"]: r
            for step in result["steps"]
            for r in step.get("observation", {}).get("results", [])
        }
        for entry in journal:
            inp = entry["input"]
            target = observations.get(inp.get("tool_call_id"))
            if target and inp["hook_event_name"] in (
                "PostToolUse",
                "PostToolUseFailure",
            ):
                text = (
                    inp["tool_response"]["llmContent"]
                    if inp["hook_event_name"] == "PostToolUse"
                    else inp["error"]
                )
                if not isinstance(text, str):
                    raise ValueError("Non-text per-tool result")
                target["extra"]["native_pre_hook_observation"] = text
            if inp["hook_event_name"] == "PostToolBatch":
                for call in inp["tool_calls"]:
                    target = observations.get(call["tool_call_id"])
                    if target and "native_pre_hook_observation" not in target["extra"]:
                        response_parts = call["tool_response"]["response_parts"]
                        texts = [
                            p["functionResponse"]["response"]
                            for p in response_parts
                            if "functionResponse" in p
                        ]
                        if len(texts) != 1:
                            raise ValueError("Unrepresentable batch observation")
                        target["extra"]["native_pre_hook_observation"] = texts[0].get(
                            "output", texts[0].get("error")
                        )
    return result


def convert_stream(stream: Path, chat: Path, hooks: Path | None = None) -> dict:
    """Stream deltas are not extra model replies. Chat is authoritative for metadata.

    The stream alone omits errorType/executionStatus; do not invent them.
    """
    rows = jsonl(stream)
    record = convert(chat, hooks)
    sessions = {r["session_id"] for r in rows if r.get("session_id")}
    if sessions != {record["session_id"]}:
        raise ValueError("Stream/chat session mismatch")
    record.setdefault("extra", {})["native_stream"] = deepcopy(rows)
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chat", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--hooks", type=Path)
    parser.add_argument("--stream", type=Path)
    args = parser.parse_args()
    record = (
        convert_stream(args.stream, args.chat, args.hooks)
        if args.stream
        else convert(args.chat, args.hooks)
    )
    args.output.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
