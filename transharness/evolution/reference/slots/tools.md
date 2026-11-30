Slot tools: the agent's tool calls. Two forms; use one or both:
- deny: on `event.phase == "before_action"`, stop a kind of call at which the defect's decision should be checked before it runs, with the intervention as the reason; each denial of a call that was right costs the agent a repeat. The agent sees returncode -1 and `Action denied: <reason>` as the call's result. If the agent then repeats the identical call it has decided the call is right: the harness lets an identical call through and never denies it again.
- new tool: return one `Tool` from `tools(self)`, named exactly <candidate_variant>, that gives the agent the capability the defect shows it lacked; its description says when to use it and is the intervention. It runs commands only through the `shell` function it is given, which runs a command like bash and returns `{"output": str, "returncode": int, ...}`; return a dict with `output` (str) and `returncode` (int).

```python
def on_event(self, event):
    if event.phase == "before_action" and wrong_action(event.tool, event.args, event.history):
        return Effect("deny", self.intervention)
    return None

def tools(self):
    def run(args, shell):
        result = shell("... " + json.dumps(args["path"]))
        return {"output": result["output"], "returncode": result["returncode"]}
    return (Tool(self.name, self.intervention,
                 {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}, run),)
```
The recorded runs contain only bash calls, so a check cannot show how often a new tool would be used.
