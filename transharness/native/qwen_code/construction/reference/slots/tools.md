Slot tools: the agent's tool calls. On `event.phase === 'before_action'`, stop a kind of call at which the defect's decision should be checked before it runs, with the intervention as the reason; each denial of a call that was right costs the agent a repeat. The agent gets the reason as the call's result and the call does not run. If the agent then repeats the identical call (same tool, same arguments) it has decided the call is right: this plugin lets an identical call through and never denies it again. Calls refused before tool validation (permission exclusions, an unregistered tool name, a failed tool_call bridge, or truncated or incomplete edit arguments) have no before_action event; parameter validation failures can have before_action.

```javascript
onEvent(event) {
  if (event.phase === 'before_action' && wrongAction(event.tool, event.args, event.history)) {
    return new Effect('deny', this.intervention);
  }
  return null;
}
```
The harness offers no way to add a tool or to change a tool's result.
