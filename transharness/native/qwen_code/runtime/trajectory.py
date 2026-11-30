"""Strict ATIF-v1.7 reader. Missing observations remain missing, never synthesized."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def read(path: Path) -> dict:
    record = json.loads(Path(path).read_text())
    if record.get("schema_version") != "ATIF-v1.7" or not isinstance(
        record.get("steps"), list
    ):
        raise ValueError("Expected ATIF-v1.7 steps")
    return record


def observation(result: dict) -> str:
    content = json.loads(result["content"])
    if (
        not isinstance(content, dict)
        or len(content) != 1
        or next(iter(content)) not in ("output", "error")
    ):
        raise ValueError("Expected native output/error envelope")
    text = next(iter(content.values()))
    if not isinstance(text, str):
        raise ValueError("Non-text native observation")
    return text


def steps(record: dict) -> list[dict]:
    tools, ids, model_step = [], set(), -1
    for step in record["steps"]:
        if step["source"] == "agent":
            model_step += 1
        results = {
            r["source_call_id"]: r
            for r in step.get("observation", {}).get("results", [])
        }
        if len(results) != len(step.get("observation", {}).get("results", [])):
            raise ValueError("Duplicate observation ID")
        for call in step.get("tool_calls", []):
            call_id = call["tool_call_id"]
            if call_id in ids:
                raise ValueError("Duplicate tool call ID")
            ids.add(call_id)
            result = results.pop(call_id, None)
            native = (
                result.get("extra", {}).get("native_tool_result") if result else None
            )
            display = native.get("resultDisplay") if native else None
            tools.append(
                {
                    "index": len(tools),
                    "modelStep": model_step,
                    "call_id": call_id,
                    "reasoning": step.get("reasoning_content", ""),
                    "text": step.get("message", ""),
                    "tool": call["function_name"],
                    "args": call["arguments"],
                    "observation": observation(result) if result else None,
                    "missing_observation": result is None,
                    "ok": native["status"] == "success" if native else None,
                    "exitCode": display.get("exitCode")
                    if isinstance(display, dict)
                    else None,
                    "error": native.get("errorType") if native else None,
                    "native": native,
                }
            )
        if results:
            raise ValueError("Orphan observations")
    return tools

