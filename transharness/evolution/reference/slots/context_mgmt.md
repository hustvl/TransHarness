Slot context_mgmt: what a successful tool result shows the model. On `event.phase == "after_action"` with `event.ok`, return `Effect("rewrite", text)` where `text` is the same result reordered (for example, the lines that matter first, then the rest), when the trigger recognizes a result whose presentation let the agent miss or misread what mattered. Keep the information: the harness requires `text` to have exactly the lines of `event.observation` (the same lines, any order); never drop, add or edit a line, and never rewrite a failed call. The intervention is the rewriting rule in one or two sentences; the rewritten text, not the intervention, is what the agent sees.

```python
def on_event(self, event):
    if event.phase == "after_action" and event.ok and applies(event):
        lines = event.observation.splitlines()
        return Effect("rewrite", "\n".join(reorder(lines)))
    return None
```
