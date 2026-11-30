Slot agent_loop: what the model is told before it acts. Two forms; use one or both, with the same intervention text:
- session start: on `event.phase == "session_start"`, return the message once, on a fresh run. The trigger is the start itself, so the intervention is a working rule for any task.
- before a model step: on `event.phase == "before_query"`, return the message once what the run has done so far (`event.history`) shows the situation, before the model step that makes the decision. The message is added after the latest tool results; it never replaces or removes anything.

```python
def on_event(self, event):
    if event.phase == "before_query" and not self.sent and situation(event.history):
        self.sent = True
        return Effect("message", self.intervention)
    return None
```
`event.history` holds every earlier call and its result. Use the before-step form when a kind of tool step marks the situation; otherwise use the session-start form alone.
