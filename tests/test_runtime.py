"""Behavioral differential tests against installed upstream mini-swe-agent 2.4.6."""
import copy
import hashlib
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("MSWEA_GLOBAL_CONFIG_DIR", "/tmp/transharness-test-config")
os.environ.setdefault("MSWEA_SILENT_STARTUP", "1")
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "true")

from minisweagent.agents.interactive import InteractiveAgent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.exceptions import FormatError, Submitted
from minisweagent.models.litellm_model import LitellmModel

from transharness.runtime.adapter import Agent, Environment, ExtensibleLitellmModel, Model
from transharness.runtime.api import ContractError, Effect, Plugin, Runtime, Tool
from transharness.runtime.check import load_plugin, replay, static_gate
from transharness.runtime.bundle import ModuleBundle, load_bundle
from transharness.runtime.api import SLOTS
from transharness.runtime.trajectory import steps

CONFIG = {"system_template": "Solve the issue.", "instance_template": "{{task}}", "mode": "yolo",
          "confirm_exit": False, "cost_limit": 0}
SUBMIT = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"


def test_empty_bundle_and_add_one_preserve_parent():
    parent = ModuleBundle.h0()
    child = parent.add_one(lambda: Plugin("example", "agent_loop", "Review evidence."))
    assert parent.factories == ()
    assert len(child.runtime().plugins) == 1
    assert child.runtime().plugins[0] is not child.runtime().plugins[0]
    with pytest.raises(ContractError):
        child.add_one(lambda: Plugin("another", "agent_loop", "Other evidence."))


def test_nested_tool_arguments_can_be_denied_once():
    plugin = Plugin("nested", "tools", "Check the argument contract.")
    plugin.on_event = lambda event: Effect("deny", plugin.intervention)
    runtime = Runtime((plugin,))
    event = runtime.event("before_action", tool="nested", args={"items": [{"value": 1}]})
    assert runtime.deny(event) == plugin.intervention
    assert runtime.deny(event) is None


def test_plugin_cannot_change_declared_identity_to_forge_attribution():
    plugin = Plugin("original", "agent_loop", "Declared advice.")
    def mutate(event):
        plugin.intervention = "Undeclared advice."
        return Effect("message", plugin.intervention)
    plugin.on_event = mutate
    runtime = Runtime((plugin,))
    with pytest.raises(ContractError, match="cannot change"):
        runtime.messages("agent_loop", runtime.event("session_start"))


def test_materialized_bundle_loads_fresh_plugin_and_rechecks_hash(tmp_path):
    patch = tmp_path / "patch.py"
    patch.write_text('from transharness.runtime.api import Plugin\n'
                     'def create():\n    return Plugin("example", "agent_loop", "Review evidence.")\n')
    slots = {slot: [] for slot in SLOTS}
    slots["agent_loop"] = ["patch.py"]
    metadata = {"slots": slots, "plugin_sha256": {"patch.py": hashlib.sha256(patch.read_bytes()).hexdigest()}}
    manifest = tmp_path / "bundle.json"
    manifest.write_text(json.dumps(metadata))
    bundle = load_bundle(manifest)
    assert bundle.runtime().plugins[0] is not bundle.runtime().plugins[0]
    patch.write_text(patch.read_text().replace("Review evidence.", "Changed evidence."))
    with pytest.raises(ContractError, match="hash"):
        bundle.runtime()


@pytest.mark.parametrize(("settings", "submitted"), [({}, False), ({"exit_status": "Submitted"}, True)])
def test_replay_accepts_archived_settings_without_terminal_status(tmp_path, settings, submitted):
    trajectory = tmp_path / "trajectory.json"
    trajectory.write_text(json.dumps({"schema_version": "ATIF-v1.7", "steps": []}))
    trajectory.with_name("run-settings.json").write_text(json.dumps(settings))
    patch = tmp_path / "patch.py"
    patch.write_text('from transharness.runtime.api import Plugin\n'
                     'def create():\n    return Plugin("example", "agent_loop", "Review evidence.")\n')

    assert replay(trajectory, patch)["submit_observed"] is submitted


@pytest.mark.parametrize(("result_ids", "exit_codes", "error"), [
    (("b", "a"), [0, 1], None),
    ((None, None), [1, 0], None),
    (("b", "b"), None, "duplicate"),
    (("b", None), None, "do not match"),
    (("b", "c"), None, "do not match"),
])
def test_replay_matches_tool_results_to_calls(result_ids, exit_codes, error):
    calls = [{"tool_call_id": call_id, "function_name": "bash", "arguments": {"command": command}}
             for call_id, command in (("a", "true"), ("b", "false"))]
    results = [{"content": json.dumps({"returncode": exit_code}), "source_call_id": call_id}
               for call_id, exit_code in zip(result_ids, (1, 0), strict=True)]
    if None not in result_ids:
        results.insert(0, {"content": "additional feedback"})
    trajectory = {"steps": [{"source": "agent", "step_id": 1, "tool_calls": calls,
                             "observation": {"results": results}}]}
    if error:
        with pytest.raises(ValueError, match=error):
            steps(trajectory)
    else:
        assert [(row["call_id"], row["returncode"]) for row in steps(trajectory)] == list(zip("ab", exit_codes))


def reply(*commands, text="analysis", reasoning="recorded reasoning"):
    actions = [{"command": command, "tool_call_id": f"call-{i}"} for i, command in enumerate(commands)]
    return {"role": "assistant", "content": text, "reasoning_content": reasoning,
            "tool_calls": [{"id": a["tool_call_id"], "type": "function", "function": {
                "name": "bash", "arguments": json.dumps({"command": a["command"]})}} for a in actions],
            "extra": {"actions": actions, "cost": .01}}


class ScriptedModel(LitellmModel):
    def __init__(self, responses):
        super().__init__(model_name="deepseek/deepseek-flash", cost_tracking="ignore_errors")
        self.responses = iter(responses)
        self.requests = []

    def query(self, messages, **kwargs):
        self.requests.append(copy.deepcopy(messages))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return copy.deepcopy(response)


def semantic(value):
    if isinstance(value, dict):
        return {k: semantic(v) for k, v in value.items() if k not in {"timestamp", "agent_type", "traceback"}}
    if isinstance(value, list):
        return [semantic(v) for v in value]
    return value


def differential(responses, tmp_path, **config):
    records = []
    for cls in (InteractiveAgent, Agent):
        model = ScriptedModel(responses)
        env = LocalEnvironment(cwd=str(tmp_path), timeout=2)
        agent = cls(model, env, **(CONFIG | config))
        result = agent.run("Repair this program.")
        records.append(semantic({"result": result, "state": agent.serialize(), "requests": model.requests,
                                 "calls": agent.n_calls, "cost": agent.cost}))
    assert records[0] == records[1]
    return records[0]


@pytest.mark.parametrize("responses", [
    [reply("printf hello"), reply(SUBMIT)],
    [reply("printf hello", "printf world"), reply(SUBMIT)],
    [reply("printf hello", SUBMIT, "printf must-not-run")],
    [reply("printf error >&2; exit 7"), reply(SUBMIT)],
    [reply("printf '中文\\n'"), reply(SUBMIT)],
    [reply("printf data > example.txt"), reply("cat example.txt"), reply(SUBMIT)],
    [FormatError({"role": "user", "content": "bad format", "extra": {"cost": .03}}), reply(SUBMIT)],
    [FormatError({"role": "user", "content": "bad format", "extra": {"cost": .03}})] * 3,
])
def test_empty_h0_matches_original_local_execution(responses, tmp_path):
    differential(responses, tmp_path)


@pytest.mark.parametrize("config", [{"step_limit": 1}, {"cost_limit": .001}])
def test_h0_preserves_budget_exit(tmp_path, config):
    result = differential([reply("printf first"), reply(SUBMIT)], tmp_path, **config)
    assert result["result"]["exit_status"] == "LimitsExceeded"


def test_h0_preserves_timeout_result(tmp_path):
    # Exercise actual environment timeout without waiting for the ordinary 30-second default.
    records = []
    for cls in (InteractiveAgent, Agent):
        model = ScriptedModel([reply("sleep 2"), reply(SUBMIT)])
        agent = cls(model, LocalEnvironment(cwd=str(tmp_path), timeout=1), **CONFIG)
        agent.run("task")
        records.append(semantic(agent.messages))
    assert records[0] == records[1]
    assert records[0][2]["role"] == "assistant"


class Hook(Plugin):
    def __init__(self, slot, phase, kind="message", text="Review the evidence before deciding."):
        super().__init__("review-evidence", slot, text)
        self.phase, self.kind = phase, kind

    def on_event(self, event):
        if event.phase == self.phase:
            return Effect(self.kind, self.intervention)
        return None


def test_agent_loop_and_observation_messages_have_real_attribution(tmp_path):
    plugin = Hook("agent_loop", "session_start")
    runtime = Runtime((plugin,))
    model = ScriptedModel([reply(SUBMIT)])
    Agent(model, LocalEnvironment(cwd=str(tmp_path)), runtime=runtime, **CONFIG).run("task")
    assert model.requests[0][2]["extra"]["mini_evo_plugin"] == plugin.name
    assert len(runtime.activations) == 1


def test_observation_preserves_all_tool_responses_before_user_notice(tmp_path):
    plugin = Hook("observation", "after_action")
    runtime = Runtime((plugin,))
    model = ScriptedModel([reply("printf a", "printf b"), reply(SUBMIT)])
    # Only intervene on successful, executed observations.
    plugin.on_event = lambda event: Effect("message", plugin.intervention) if event.ok else None
    agent = Agent(model, LocalEnvironment(cwd=str(tmp_path)), runtime=runtime, **CONFIG)
    agent.run("task")
    history = model.requests[1]
    assert [m["role"] for m in history] == ["system", "user", "assistant", "tool", "tool", "user", "user"]
    assert [r.observation for r in runtime.history[:2]] == [history[3]["content"], history[4]["content"]]


def test_denied_identical_call_is_allowed_on_repeat(tmp_path):
    runtime = Runtime((Hook("tools", "before_action", "deny"),))
    env = Environment(LocalEnvironment(cwd=str(tmp_path)), runtime)
    action = {"command": "printf done"}
    first = env.execute(action); second = env.execute(action); third = env.execute(action)
    assert first["returncode"] == -1 and second["output"] == third["output"] == "done"
    assert len(runtime.activations) == 1


def test_completion_steers_once_then_preserves_final_submit_and_partial_observations(tmp_path):
    runtime = Runtime((Hook("completion", "before_submit"),))
    model = ScriptedModel([reply("printf before", SUBMIT, "printf not-run"), reply(SUBMIT)])
    agent = Agent(model, LocalEnvironment(cwd=str(tmp_path)), runtime=runtime, **CONFIG)
    outcome = agent.run("task")
    assert outcome["exit_status"] == "Submitted" and agent.n_calls == 2
    first = model.requests[1]
    assert [m["role"] for m in first[3:]] == ["tool", "tool", "tool", "user"]
    assert "before" in first[3]["content"]
    assert "action was not executed" in first[4]["content"]
    assert len(runtime.activations) == 1


def test_slot_scope_failed_result_and_context_information_are_enforced():
    runtime = Runtime((Hook("observation", "after_action"),))
    with pytest.raises(ContractError, match="failed"):
        runtime.observe("bash", {"command": "test"}, "error", 1)
    rewrite = Hook("context_mgmt", "after_action", "rewrite", "lost information")
    with pytest.raises(ContractError, match="preserve"):
        Runtime((rewrite,)).observe("bash", {}, "one\ntwo", 0)
    rewrite.on_event = lambda event: Effect("rewrite", "two\none")
    rewritten, notices = Runtime((rewrite,)).observe("bash", {}, "one\ntwo", 0)
    assert rewritten == "two\none" and not notices
    with pytest.raises(ContractError, match="expected"):
        Runtime((Hook("tools", "before_action", "rewrite"),)).deny(Runtime().event("before_action"))


def test_event_history_and_args_are_immutable():
    runtime = Runtime();runtime.observe("bash", {"command": "one"}, "output", 0)
    event = runtime.event("before_action", args={"nested": {"value": "a"}})
    with pytest.raises(TypeError):
        event.args["nested"]["value"] = "b"
    with pytest.raises(TypeError):
        event.history[0].args["command"] = "mutated"


def test_extra_tool_schema_parsing_execution_and_formatting(monkeypatch, tmp_path):
    import litellm
    from litellm import ModelResponse

    class Capability(Plugin):
        def tools(self):
            return (Tool(self.name, self.intervention, {"type": "object", "properties": {
                "text": {"type": "string"}}, "required": ["text"], "additionalProperties": False},
                lambda args, shell: shell("printf '" + args["text"] + "'")),)

    runtime = Runtime((Capability("show-text", "tools", "Show the supplied text."),))
    captured = []
    def complete(**kwargs):
        captured.append(kwargs)
        return ModelResponse(choices=[{"message": {"role": "assistant", "content": "", "tool_calls": [{
            "id": "cap-1", "type": "function", "function": {"name": "show-text", "arguments": '{"text":"hello"}'}}]},
                                      "finish_reason": "tool_calls"}])
    monkeypatch.setattr(litellm, "completion", complete)
    model = ExtensibleLitellmModel(runtime=runtime, model_name="deepseek/deepseek-flash", cost_tracking="ignore_errors")
    result = model.query([{"role": "user", "content": "task"}])
    assert [t["function"]["name"] for t in captured[0]["tools"]] == ["bash", "show-text"]
    output = Environment(LocalEnvironment(cwd=str(tmp_path)), runtime).execute(result["extra"]["actions"][0])
    assert output["output"] == "hello"
    obs = model.format_observation_messages(result, [output])
    assert obs[0]["tool_call_id"] == "cap-1"


def test_exported_mini_bundle_dispatches_custom_and_bash_tools(monkeypatch, tmp_path):
    import litellm
    from litellm import ModelResponse

    from transharness.evaluation.export_bundle import export
    from transharness.evaluation.mini_bundle import BundleAgent

    source = tmp_path / "source"
    source.mkdir()
    plugin = source / "counter.py"
    plugin.write_text('''from transharness.runtime.api import Plugin, Tool
class Counter(Plugin):
    def tools(self):
        return (Tool(self.name, self.intervention, {"type": "object", "properties": {
            "text": {"type": "string"}}, "required": ["text"]},
            lambda args, shell: {"output": str(len(args["text"].split())), "returncode": 0}),)
def create():
    return Counter("count-words", "tools", "Count words.")
''')
    slots = {slot: [] for slot in SLOTS}
    slots["tools"] = [plugin.name]
    (source / "bundle.json").write_text(json.dumps({"harness": "mini-swe", "slots": slots,
        "plugin_sha256": {plugin.name: hashlib.sha256(plugin.read_bytes()).hexdigest()}}))
    output = tmp_path / "exported"
    export(source, output)

    calls = []

    def tool_call(call_id, name, args):
        return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}

    def complete(**kwargs):
        calls.append(kwargs)
        actions = [tool_call("count", "count-words", {"text": "one two"}),
                   tool_call("shell", "bash", {"command": "printf shell"})] if len(calls) == 1 else [
                   tool_call("submit", "bash", {"command": SUBMIT})]
        return ModelResponse(choices=[{"message": {"role": "assistant", "content": "", "tool_calls": actions},
                                      "finish_reason": "tool_calls"}])

    monkeypatch.setattr(litellm, "completion", complete)
    path = Path(__file__).resolve().parents[1] / "configs/evaluation/mini-swe.json"
    options = json.loads(path.read_text())["agents"][0]
    assert options["kwargs"]["model_class"] == "litellm"
    model = LitellmModel(model_name=options["model_name"], model_kwargs=options["kwargs"]["model_kwargs"],
                        cost_tracking="ignore_errors")
    agent = BundleAgent(model, LocalEnvironment(cwd=str(tmp_path)), bundle=str(output / "bundle.json"), **CONFIG)
    assert agent.run("Count these words.")["exit_status"] == "Submitted"
    assert [entry["function"]["name"] for entry in calls[0]["tools"]] == ["bash", "count-words"]
    assert calls[0]["extra_body"]["reasoning_effort"] == "max"
    replies = {m["tool_call_id"]: m["content"] for m in calls[1]["messages"] if m["role"] == "tool"}
    assert replies["count"] == "<returncode>0</returncode>\n<output>\n2</output>"
    assert replies["shell"] == "<returncode>0</returncode>\n<output>\nshell</output>"
    assert [row["phase"] for row in agent.evolution.activations] == ["tool_execute"]


def test_h0_api_payload_preserves_reasoning_tools_and_thinking(monkeypatch):
    import litellm
    from litellm import ModelResponse
    captured = []
    def complete(**kwargs):
        captured.append(kwargs)
        return ModelResponse(choices=[{"message": {"role": "assistant", "content": "done", "tool_calls": [{
            "id": "a", "type": "function", "function": {"name": "bash", "arguments": '{"command":"true"}'}}]},
                                      "finish_reason": "tool_calls"}])
    monkeypatch.setattr(litellm, "completion", complete)
    history = [{"role": "assistant", "content": "work", "reasoning_content": "retain this reasoning",
                "tool_calls": [{"id": "old", "type": "function", "function": {"name": "bash", "arguments": "{}"}}],
                "extra": {"private": "not on wire"}}, {"role": "tool", "tool_call_id": "old", "content": "ok"}]
    kwargs = {"model_name": "deepseek/deepseek-flash", "cost_tracking": "ignore_errors", "model_kwargs": {
        "reasoning_effort": "high", "extra_body": {"thinking": {"type": "enabled"}}}}
    LitellmModel(**kwargs).query(history)
    Model(ExtensibleLitellmModel(runtime=Runtime(), **kwargs), Runtime()).query(history)
    assert captured[0] == captured[1]
    assert captured[0]["messages"][0]["reasoning_content"] == "retain this reasoning"
    assert "extra" not in captured[0]["messages"][0]


@pytest.mark.parametrize("source", ["import os", "open('file')", "x.__class__", "getattr(x, 'secret')",
                                   "from transharness.runtime.api import Runtime"])
def test_candidate_gate_rejects_access_outside_contract(source):
    assert static_gate(source)


def test_public_plugin_import_and_factory(tmp_path):
    patch = tmp_path / "patch.py"
    patch.write_text('from transharness.runtime.api import Plugin\n'
                     'def create():\n    return Plugin("no-effects", "agent_loop", "Check evidence.")\n')
    assert load_plugin(patch).name == "no-effects"


def test_atif_multiaction_parser_does_not_count_format_feedback_as_tool_result():
    trajectory = {"steps": [{"source": "agent", "step_id": 3, "tool_calls": [{"tool_call_id": "a", "function_name": "bash",
        "arguments": {"command": "true"}}, {"tool_call_id": "b", "function_name": "bash", "arguments": {"command": "false"}}],
        "observation": {"results": [{"content": '{"output":"a","returncode":0}'},
                                    {"content": '{"output":"b","returncode":1}'}, {"content": "format feedback"}]}}]}
    parsed = steps(trajectory)
    assert len(parsed) == 2 and [x["index"] for x in parsed] == [0, 1]
    assert parsed[0]["model_step"] == parsed[1]["model_step"] == 0
