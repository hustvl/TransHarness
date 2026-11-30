Slot observation: a message right after a tool result. The trigger recognizes, by process, a result the defect concerns: one the agent must now interpret or act on, or the result of an action it has just taken in the defect's situation; the intervention addresses that reading or action.
Act only on `event.phase === 'after_action'`, and only when `event.ok` (the harness reports the call as successful): the harness rejects a message after a failed or refused call, including a shell command with a non-zero exit status. The result is shown unchanged and your message is added after it.

```javascript
onEvent(event) {
  if (event.phase === 'after_action' && event.ok && concerns(event)) {
    return new Effect('message', this.intervention);
  }
  return null;
}
```
