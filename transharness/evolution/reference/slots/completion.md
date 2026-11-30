Slot completion: the moment the agent is about to stop. The trigger recognizes, from what the run did (`event.history`), a situation in which the obligation the defect names may still be unmet, or its earlier wrong action can be re-checked. Act only on `event.phase == "before_submit"` (the agent has run the submit command; `event.tool` and `event.args` are empty), by returning the message, which makes the run continue instead of ending. The harness lets each plugin do this at most once per run, so the agent can still stop.

```python
def on_event(self, event):
    if event.phase == "before_submit" and situation(event.history):
        return Effect("message", self.intervention)
    return None
```
