"""Typed five-slot contract and fixed measurement layer (Python standard library only)."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import json
from types import MappingProxyType
from typing import Any, Literal

SLOTS = ("agent_loop", "observation", "tools", "context_mgmt", "completion")
PHASES = {"agent_loop": {"session_start", "before_query"}, "observation": {"after_action"},
          "tools": {"before_action"}, "context_mgmt": {"after_action"}, "completion": {"before_submit"}}


def frozen(value):
    if isinstance(value, Mapping):
        return MappingProxyType({key: frozen(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(frozen(item) for item in value)
    return value


def plain(value):
    if isinstance(value, Mapping):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return value


@dataclass(frozen=True)
class ToolRecord:
    index: int
    model_step: int
    tool: str
    args: Mapping[str, Any]
    observation: str
    returncode: int | None
    exception_info: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.exception_info


@dataclass(frozen=True)
class Event:
    phase: str
    model_step: int
    tool_step: int
    history: tuple[ToolRecord, ...]
    tool: str = ""
    args: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    observation: str = ""
    returncode: int | None = None
    exception_info: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.exception_info


@dataclass(frozen=True)
class Effect:
    kind: Literal["message", "deny", "rewrite"]
    text: str


@dataclass(frozen=True)
class Tool:
    """New capability; commands are executed only through the provided shell callable."""
    name: str
    description: str
    parameters: dict
    execute: Callable[[Mapping[str, Any], Callable[[str], dict]], dict]


@dataclass
class Plugin:
    name: str
    slot: str
    intervention: str

    def on_event(self, event: Event) -> Effect | None:
        return None

    def tools(self) -> tuple[Tool, ...]:
        return ()


class ContractError(ValueError):
    pass


class Runtime:
    """Candidates return effects; only this fixed layer applies and attributes them.

    history contains model-visible observations finalized by previous formatting calls.
    For a multi-action reply, before_action/before_submit do not see its pending observations.
    Candidates cannot rewrite history or messages through this API.
    Evolution keeps at most one plugin per slot; shared_slots admits an evaluated combination,
    whose plugins act in the given order and keep their own per-plugin limits.
    """
    def __init__(self, plugins: tuple[Plugin, ...] = (), *, shared_slots: bool = False):
        self.plugins = plugins
        self.history: list[ToolRecord] = []
        self.activations: list[dict] = []
        self.model_step = 0
        self.action_step = 0
        self.started = False
        self.denied: set[tuple[str, str]] = set()
        self.steered: set[str] = set()
        self.extra_tools: dict[str, tuple[Plugin, Tool]] = {}
        self.identities: dict[int, tuple[str, str, str]] = {}
        names = set()
        occupied = set()
        for plugin in plugins:
            if plugin.slot not in SLOTS or plugin.name in names or (plugin.slot in occupied and not shared_slots):
                raise ContractError("known slot, unique name, and at most one plugin per slot required")
            names.add(plugin.name)
            occupied.add(plugin.slot)
            self.identities[id(plugin)] = (plugin.name, plugin.slot, plugin.intervention)
            tools = plugin.tools()
            self.validate_plugin(plugin)
            if tools and plugin.slot != "tools":
                raise ContractError("only tools plugins may declare tools")
            for tool in tools:
                if tool.name != plugin.name or tool.name == "bash" or tool.name in self.extra_tools:
                    raise ContractError("new tool name must equal its unique plugin name")
                if tool.description != plugin.intervention:
                    raise ContractError("tool description must equal intervention")
                self.extra_tools[tool.name] = (plugin, tool)

    def validate_plugin(self, plugin: Plugin):
        if (plugin.name, plugin.slot, plugin.intervention) != self.identities[id(plugin)]:
            raise ContractError("plugin name, slot and declared intervention cannot change at runtime")

    def event(self, phase: str, **kwargs) -> Event:
        index = kwargs.pop("tool_step", len(self.history))
        return Event(phase, self.model_step, index, tuple(self.history),
                     **{key: frozen(value) for key, value in kwargs.items()})

    def effects(self, slot: str, event: Event):
        if event.phase not in PHASES[slot]:
            raise ContractError(f"{slot} cannot handle {event.phase}")
        for plugin in self.plugins:
            self.validate_plugin(plugin)
            if plugin.slot != slot:
                continue
            if slot == "completion" and plugin.name in self.steered:
                continue
            effect = plugin.on_event(event)
            self.validate_plugin(plugin)
            if effect is None:
                continue
            expected = {"agent_loop": "message", "observation": "message", "tools": "deny",
                        "context_mgmt": "rewrite", "completion": "message"}[slot]
            if not isinstance(effect, Effect) or effect.kind != expected or not effect.text:
                raise ContractError(f"{plugin.name}: expected nonempty {expected} effect")
            if slot != "context_mgmt" and effect.text != plugin.intervention:
                raise ContractError(f"{plugin.name}: text differs from declared intervention")
            if slot in {"context_mgmt", "observation"} and not event.ok:
                raise ContractError(f"{plugin.name}: cannot intervene on a failed/unknown result")
            yield plugin, effect

    def record(self, plugin: Plugin, event: Event, effect: Effect):
        self.validate_plugin(plugin)
        self.activations.append({"plugin": plugin.name, "slot": plugin.slot, "phase": event.phase,
                                 "model_step": event.model_step, "tool_step": event.tool_step,
                                 "kind": effect.kind, "text": effect.text})

    def messages(self, slot: str, event: Event) -> list[dict]:
        messages = []
        for plugin, effect in self.effects(slot, event):
            if slot == "completion":
                self.steered.add(plugin.name)  # one steer per plugin per session; final submission remains possible
            self.record(plugin, event, effect)
            messages.append({"role": "user", "content": effect.text,
                             "extra": {"mini_evo_plugin": plugin.name, "mini_evo_slot": slot}})
        return messages

    def deny(self, event: Event) -> str | None:
        args = json.dumps(plain(event.args), sort_keys=True)
        key = (event.tool, args)
        if key in self.denied:
            return None
        for plugin, effect in self.effects("tools", event):
            self.denied.add(key)
            self.record(plugin, event, effect)
            return effect.text
        return None

    def observe(self, tool: str, args: dict, content: str, returncode: int | None,
                exception_info: str = "") -> tuple[str, list[dict]]:
        event = self.event("after_action", tool=tool, args=args, observation=content,
                           returncode=returncode, exception_info=exception_info)
        current = content
        for plugin, effect in self.effects("context_mgmt", event):
            # Same information, potentially in a different order. This API uses a line-preserving contract.
            if sorted(current.splitlines()) != sorted(effect.text.splitlines()):
                raise ContractError(f"{plugin.name}: rewriting must preserve the multiset of lines")
            current = effect.text
            self.record(plugin, event, effect)
            event = self.event("after_action", tool=tool, args=args, observation=current,
                               returncode=returncode, exception_info=exception_info)
        extra = self.messages("observation", event)
        self.history.append(ToolRecord(len(self.history), self.model_step, tool, frozen(args),
                                       current, returncode, exception_info))
        return current, extra
