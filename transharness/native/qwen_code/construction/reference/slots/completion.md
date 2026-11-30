Slot completion: the moment the agent is about to stop. The trigger recognizes, from what the run did (`event.history`), a situation in which the obligation the defect names may still be unmet, or its earlier wrong action can be re-checked. Act only on `event.phase === 'before_stop'` (the agent has ended a model step without a tool call; `event.tool` and `event.args` are absent), by returning the message, which makes the run continue instead of ending: the agent gets the message as a new user message. The harness lets each plugin do this at most once per run, so the agent can still stop.

```javascript
onEvent(event) {
  if (event.phase === 'before_stop' && situation(event.history)) {
    return new Effect('message', this.intervention);
  }
  return null;
}
```
