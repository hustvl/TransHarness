"""Wrap upstream 2.4.6; delegate unchanged paths, including empty H0, to upstream."""
from __future__ import annotations

import json
from jsonschema import ValidationError, validate

from minisweagent.agents.interactive import InteractiveAgent
from minisweagent.exceptions import FormatError, InterruptAgentFlow, Submitted
from minisweagent.models.litellm_model import LitellmModel
from minisweagent.models.utils.actions_toolcall import BASH_TOOL, parse_toolcall_actions

from transharness.runtime.api import ContractError, Runtime


def action_parts(action: dict) -> tuple[str, dict]:
    if "tool_name" in action:
        return action["tool_name"], action["arguments"]
    return "bash", {"command": action["command"]}


class Environment:
    def __init__(self, base, runtime: Runtime):
        self.base, self.runtime = base, runtime

    def __getattr__(self, name):
        return getattr(self.base, name)

    def execute(self, action: dict, *args, **kwargs):
        runtime = self.runtime
        if not runtime.plugins:
            return self.base.execute(action, *args, **kwargs)
        name, arguments = action_parts(action)
        event = runtime.event("before_action", tool_step=runtime.action_step, tool=name, args=arguments)
        denial = runtime.deny(event)
        if denial is not None:
            runtime.action_step += 1
            return {"output": "", "returncode": -1, "exception_info": f"Action denied: {denial}"}
        try:
            if name == "bash":
                return self.base.execute(action, *args, **kwargs)
            plugin, tool = runtime.extra_tools[name]
            runtime.validate_plugin(plugin)
            result = tool.execute(event.args, lambda command: self.base.execute({"command": command}))
            runtime.validate_plugin(plugin)
            if not isinstance(result, dict) or not {"output", "returncode"} <= result.keys():
                raise ContractError("new tool must return output and returncode")
            runtime.activations.append({"plugin": plugin.name, "slot": "tools", "phase": "tool_execute",
                                        "model_step": runtime.model_step, "tool_step": len(runtime.history),
                                        "kind": "tool", "text": tool.description})
            return {"exception_info": "", **result}
        except Submitted:
            messages = runtime.messages("completion", runtime.event("before_submit", tool_step=runtime.action_step))
            if messages:
                raise InterruptAgentFlow(*messages)
            raise
        finally:
            runtime.action_step += 1


class Model:
    def __init__(self, base, runtime: Runtime):
        self.base, self.runtime = base, runtime

    def __getattr__(self, name):
        return getattr(self.base, name)

    def format_observation_messages(self, message: dict, outputs: list[dict], template_vars=None):
        results = self.base.format_observation_messages(message, outputs, template_vars)
        if not self.runtime.plugins:
            return results
        actions = message.get("extra", {}).get("actions", [])
        notices = []
        for index, (action, result) in enumerate(zip(actions, results, strict=True)):
            name, arguments = action_parts(action)
            extra = result.get("extra", {})
            content, added = self.runtime.observe(name, arguments, result["content"],
                                                   extra.get("returncode"), extra.get("exception_info") or "")
            if content != result["content"]:
                result = dict(result, content=content)
                results[index] = result
            notices.extend(added)
        # All tool_call_id responses precede user notices, including multi-action replies.
        return results + notices


class Agent(InteractiveAgent):
    def __init__(self, model, env, *, runtime: Runtime | None = None, **kwargs):
        self.evolution = runtime if runtime is not None else Runtime()
        super().__init__(Model(model, self.evolution), Environment(env, self.evolution), **kwargs)

    def query(self):
        runtime = self.evolution
        runtime.model_step = self.n_calls
        if runtime.plugins:
            if not runtime.started:
                runtime.started = True
                self.add_messages(*runtime.messages("agent_loop", runtime.event("session_start")))
            self.add_messages(*runtime.messages("agent_loop", runtime.event("before_query")))
        return super().query()

    def execute_actions(self, message: dict) -> list[dict]:
        if self.evolution.extra_tools:
            extra = message.get("extra", {})
            # InteractiveAgent reads command for confirmation. Environment dispatches by tool_name.
            actions = [
                {**action, "command": f'{action["tool_name"]} {json.dumps(action["arguments"])}'}
                if action.get("tool_name") in self.evolution.extra_tools else action
                for action in extra.get("actions", [])
            ]
            message = {**message, "extra": {**extra, "actions": actions}}
        return super().execute_actions(message)


class ExtensibleLitellmModel(LitellmModel):
    """Only replace tool schema/parsing when extra tools are actually declared."""
    def __init__(self, *, runtime: Runtime, **kwargs):
        self.runtime = runtime
        super().__init__(**kwargs)

    def _query(self, messages, **kwargs):
        if not self.runtime.extra_tools:
            return super()._query(messages, **kwargs)
        import litellm
        tools = [BASH_TOOL] + [{"type": "function", "function": {
            "name": tool.name, "description": tool.description, "parameters": tool.parameters}}
            for _, tool in self.runtime.extra_tools.values()]
        return litellm.completion(model=self.config.model_name, messages=messages, tools=tools,
                                  **(self.config.model_kwargs | kwargs))

    def _parse_actions(self, response):
        if not self.runtime.extra_tools:
            return super()._parse_actions(response)
        calls = response.choices[0].message.tool_calls or []
        if not calls:
            return super()._parse_actions(response)
        actions = []
        for call in calls:
            if call.function.name == "bash":
                actions.extend(parse_toolcall_actions([call], format_error_template=self.config.format_error_template,
                    template_kwargs={"finish_reason": response.choices[0].finish_reason}))
            elif call.function.name in self.runtime.extra_tools:
                try:
                    arguments = json.loads(call.function.arguments)
                    validate(arguments, self.runtime.extra_tools[call.function.name][1].parameters)
                except (ValueError, TypeError, ValidationError) as exc:
                    raise FormatError({"role": "user", "content": f"Invalid tool arguments: {exc}",
                                       "extra": {"interrupt_type": "FormatError"}}) from exc
                actions.append({"tool_name": call.function.name, "arguments": arguments, "tool_call_id": call.id})
            else:
                raise FormatError({"role": "user", "content": f"Unknown tool: {call.function.name}",
                                   "extra": {"interrupt_type": "FormatError"}})
        return actions
