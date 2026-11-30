# The plugin contract

A patch is one Python file, `/work/out/patch.py`, whose `create()` returns one plugin. The harness calls the plugin's `on_event(event)` at its slot's events (see `slots/<kind>.md`) and applies what it returns; the plugin never edits messages or history itself. Return `None` to do nothing.

```python
from transharness.runtime.api import Plugin, Event, Effect

INTERVENTION = "..."  # exactly the text of /work/out/intervention.txt


class Candidate(Plugin):
    def __init__(self):
        super().__init__("<candidate_variant>", "<target_module>", INTERVENTION)
        # keep per-run state on self; a fresh plugin is created for every run

    def on_event(self, event: Event):
        ...
        return None  # or Effect(kind, text) as your slot's file says


def create():
    return Candidate()
```

The name must be `proposal.json`'s `candidate_variant`, the slot its `target_module`, and the third argument the intervention, word for word. Every message the harness shows for the plugin carries the plugin's name, and its text is exactly the intervention.

Allowed: `import re`, `import json`, and `from transharness.runtime.api import ...` of `Plugin, Event, Effect, Tool, ToolRecord`. Builtins are limited to `len str int float bool list dict tuple set frozenset range enumerate zip sorted any all sum min max abs isinstance super ValueError TypeError Exception`. No file, process or environment access, no `open/eval/exec/getattr/setattr`, no `global`/`nonlocal`, no names or attributes starting with `_` other than `__init__`.

What a plugin sees (`Event`, read-only):
- `event.phase`: the event; `event.model_step`: the model step, from 0; `event.tool_step`: the tool step, from 0.
- `event.history`: a tuple of `ToolRecord`s, one per earlier tool call whose result the agent has already seen, in order. A `ToolRecord` has `index, model_step, tool, args, observation, returncode, exception_info, ok`.
- `event.tool`, `event.args`: the current call (before_action, after_action). The agent has one tool, `bash`, with `args["command"]`, the full shell command. One model step can issue several calls; their results are shown together after all of them ran.
- `event.observation`: the current result exactly as the agent sees it (after_action): a JSON text `{"returncode": N, "output": "..."}`; an output of 10000 characters or more is shown as `output_head` (first 5000), `output_tail` (last 5000) and `elided_chars` instead of `output`; an `exception_info` key is added when there is one. `json.loads(event.observation)` reads it.
- `event.returncode`, `event.exception_info`, `event.ok`: the call's exit status, the harness's error text, and `ok`, true only when the exit status is 0 and there is no error text.
  - A command still running after 30 seconds is killed: returncode -1, exception_info `An error occurred while executing the command: Command '...' timed out after 30 seconds`, with whatever output it had printed.
  - A denied call has returncode -1 and exception_info `Action denied: <reason>`; calls after the submit command in the same model step have exception_info `action was not executed`.
  - A non-zero exit status is common in correct work (a `grep` that finds nothing, a probe) and is not ok.
  - The exit status is the last pipeline stage's: a test or build run piped through `tail` or `head`, or followed by `|| true` or `; echo ...`, exits 0 even when the check failed. Recognize a failing check from the runner's own summary in the output (for example FAIL, N failed, AssertionError, Error:, panic:), never from the returncode alone.
- Mini has no separate read, edit or write tool: every action is a shell command, so what kind of step it was can be told only from the command and its result (`harness.md`).
  - A file can be written by a script (a `python3 - <<` heredoc calling `write_text` or `open(..., "w")`), a `cat > path <<` heredoc, `sed -i`, or any other program. The written path may be a source file, a test, or a scratch file under /tmp.
  - `>` also redirects output, to a scratch file or as `2>&1`. A `>` character or a file suffix appearing somewhere in a command does not show that a repository file was written.
- The agent finishes by running `echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT` on its own; the harness then raises the before_submit event (completion slot) before the run ends.

You can try your plugin on events you build yourself: `PYTHONPATH=/work/tools/lib python3 /tmp/try.py`, where the script imports `Runtime` from `transharness.runtime.api` and calls `runtime.event(...)`, `runtime.messages(...)`, `runtime.deny(...)`, `runtime.observe(...)` as `/work/reference/api.py` defines them. `patchcheck` remains the check that counts.
