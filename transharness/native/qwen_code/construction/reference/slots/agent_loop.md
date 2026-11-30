Slot agent_loop: what the model is told before it acts. Two forms; use one or both, with the same intervention text:
- session start: on `event.phase === 'session_start'`, return the message once, on a fresh run. The trigger is the start itself, so the intervention is a working rule for any task. The harness adds it to the end of the system message.
- before a model step: on `event.phase === 'before_query'`, return the message once what the run has done so far (`event.history`) shows the situation, before the model step that makes the decision. This event comes once after all results of a model step that made tool calls are in, before the next model step; the message is added after those results and never replaces or removes anything. It does not come before the first model step (use the session-start form) or after a completion message.

```javascript
onEvent(event) {
  if (event.phase === 'before_query' && !this.sent && situation(event.history)) {
    this.sent = true;
    return new Effect('message', this.intervention);
  }
  return null;
}
```
`event.history` holds every earlier call and its result. Use the before-step form when a kind of tool step marks the situation; otherwise use the session-start form alone.
