"""Fixed static gate and isolated replay checker; no model calls or historical shell execution."""
from __future__ import annotations

import argparse
import ast
import builtins
import hashlib
import json
from pathlib import Path
import re

from transharness.runtime.api import ContractError, Plugin, Runtime, SLOTS
from transharness.runtime.trajectory import read, steps

BUILTINS = {"__import__", "__build_class__", "super", "len", "str", "int", "float", "bool", "list", "dict",
            "tuple", "set", "frozenset", "range", "enumerate", "zip", "sorted", "any", "all", "sum", "min", "max",
            "abs", "isinstance", "ValueError", "TypeError", "Exception"}
ALLOWED_API = {"Plugin", "Event", "Effect", "Tool", "ToolRecord"}


def static_gate(source: str, *, forbidden: list[str] = ()) -> list[str]:
    problems = []
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"syntax: {exc}"]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name not in {"re", "json"} for alias in node.names):
                problems.append("imports limited to re, json, and the public mini evolution API")
        if isinstance(node, ast.ImportFrom):
            if node.module != "transharness.runtime.api" or any(a.name not in ALLOWED_API for a in node.names):
                problems.append("from-import must name public API types explicitly")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_") and node.attr != "__init__":
            problems.append("private/introspection attributes are outside the plugin API")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            problems.append("dunder names are outside the plugin API")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in {"open", "eval", "exec", "compile", "getattr", "setattr", "globals", "locals", "vars",
                                "input", "breakpoint", "__import__"}:
                problems.append(f"forbidden call: {node.func.id}")
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            problems.append("plugin state belongs to its instance")
    lower = source.lower()
    for item in forbidden:
        if item and item.lower() in lower:
            problems.append(f"task/repository identity in patch: {item}")
    for pattern in (r"/logs/", r"fail[\W_]*to[\W_]*pass", r"pass[\W_]*to[\W_]*pass",
                    r"gold(?:en)?[\W_]*patch", r"test[\W_]*patch", r"swe[\W_]*bench"):
        if re.search(pattern, source, re.I):
            problems.append("patch references grading artifacts")
    return sorted(set(problems))


def load_plugin(path: Path) -> Plugin:
    source = path.read_text()
    problems = static_gate(source)
    if problems:
        raise ContractError("; ".join(problems))
    # This function is called in a key-free, no-network checker container or for trusted test fixtures.
    def permitted_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name not in {"re", "json", "transharness.runtime.api"}:
            raise ContractError("import outside public plugin contract")
        if name == "transharness.runtime.api" and not set(fromlist) <= ALLOWED_API:
            raise ContractError("only public plugin types can be imported")
        return builtins.__import__(name, globals, locals, fromlist, level)
    allowed = {key: getattr(builtins, key) for key in BUILTINS}
    allowed["__import__"] = permitted_import
    namespace = {"__name__": "candidate", "__builtins__": allowed}
    exec(compile(source, str(path), "exec"), namespace)
    plugin = namespace["create"]()
    if not isinstance(plugin, Plugin):
        raise ContractError("create() must return a Plugin")
    Runtime((plugin,))
    return plugin


def replay(path: Path, patch: Path) -> dict:
    runtime = Runtime((load_plugin(patch),))
    if path.with_name("source-harness.txt").is_file():
        from transharness.trajectories.profile import read as read_source

        reader, data = read_source(path)
        if reader.__name__ != "transharness.runtime.trajectory":
            return reader.replay(runtime, data)
    entries = steps(read(path))
    runtime.messages("agent_loop", runtime.event("session_start"))
    grouped = {}
    for entry in entries:
        grouped.setdefault(entry["model_step"], []).append(entry)
    # The recorded terminal status is authoritative. It is not inferred from shell syntax.
    setting_path = path.resolve().parent / "run-settings.json"
    terminal = json.loads(setting_path.read_text()).get("exit_status") if setting_path.is_file() else None
    submit_seen = terminal == "Submitted"
    for model_step, group in grouped.items():
        runtime.model_step = model_step
        runtime.messages("agent_loop", runtime.event("before_query"))
        # Match native execution: all before_action hooks precede formatting this reply's observations.
        for entry in group:
            event = runtime.event("before_action", tool_step=entry["index"], tool=entry["tool"], args=entry["args"])
            if entry["not_executed"]:
                # Submission and actions skipped after submission share this ATIF representation.
                # Their individual before_action events cannot be recovered and are not invented.
                continue
            runtime.deny(event)
        if model_step == max(grouped) and submit_seen:
            runtime.messages("completion", runtime.event("before_submit", tool_step=group[-1]["index"]))
        for entry in group:
            runtime.observe(entry["tool"], entry["args"], entry["observation"], entry["returncode"], entry["exception_info"])
    return {"trajectory": str(path), "steps": len(entries), "submit_observed": submit_seen,
            "activations": runtime.activations}

