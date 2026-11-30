"""Frozen baseline settings with optional native hook registration; H0 has no hooks."""

from copy import deepcopy
from pathlib import Path
import shlex

from .runtime import DEFAULT_ROOT

EVENTS = (
    "SessionStart",
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "PostToolBatch",
    "Stop",
)


def settings(
    baseline: dict,
    manifest: Path | None = None,
    *,
    endpoint: str | None = None,
    runtime: Path = DEFAULT_ROOT,
    code: Path = Path(__file__).parent,
    node: Path | None = None,
    plugin_timeout_ms: int = 10000,
) -> dict:
    if type(plugin_timeout_ms) is not int or plugin_timeout_ms <= 0:
        raise ValueError("positive integer plugin timeout required")
    result = deepcopy(baseline["settings"])
    if "hooks" in result:
        raise ValueError("Frozen baseline unexpectedly contains hooks")
    if endpoint is not None:
        result["modelProviders"]["openai"][0]["baseUrl"] = endpoint
    if manifest is not None:
        result["hooks"] = {
            event: [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": shlex.join(
                                [
                                    str(node or runtime / "bin/node"),
                                    str(code.resolve() / "hook.mjs"),
                                    event,
                                    str(manifest.resolve()),
                                    str(plugin_timeout_ms),
                                ]
                            ),
                        }
                    ],
                }
            ]
            for event in EVENTS
        }
    return result
