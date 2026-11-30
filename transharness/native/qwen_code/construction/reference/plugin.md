# The plugin contract

A patch is one JavaScript module, `/work/out/patch.mjs`, whose `create()` returns one plugin. The harness calls the plugin's `onEvent(event)` at its slot's events (see `slots/<kind>.md`) and applies what it returns; the plugin never edits messages or history itself. Return `null` to do nothing.

```javascript
import {Plugin, Effect} from 'qwen-evo/api';

const INTERVENTION = '...';  // exactly the text of /work/out/intervention.txt

class Candidate extends Plugin {
  constructor() {
    super('<candidate_variant>', '<target_module>', INTERVENTION);
    // keep per-run state on this; a fresh plugin is created for every run
  }

  onEvent(event) {
    // ...
    return null;  // or new Effect(kind, this.intervention) as your slot's file says
  }
}

export function create() {
  return new Candidate();
}
```

The name must be `proposal.json`'s `candidate_variant`, the slot its `target_module`, and the third argument the intervention, word for word. Every message the harness shows for the plugin is exactly the intervention.

Allowed: one `import {Plugin, Effect} from 'qwen-evo/api'` (either name or both, without renaming), classes, functions, `const`/`let`, loops, conditionals, `try`, string and array methods, regular expressions, `JSON`, `Math` (without `random`), `Object`, `Array`, `String`, `Number`, `Boolean`, `Set`, `Map`, and errors. The module exports only `function create()`, without parameters. Not allowed: other imports or `require`, file, process, network or environment access, time (`Date`, timers), randomness, `async`, generators, `eval`, `Function`, `globalThis`, `Reflect`, `Proxy`, `Promise`, `WeakRef`, `FinalizationRegistry`, stack inspection, getters and setters, Object reflection methods (`getOwnPropertyNames`, `getOwnPropertySymbols`, `getOwnPropertyDescriptor`, `getOwnPropertyDescriptors`, `getPrototypeOf`, `setPrototypeOf`), the properties `constructor` (other than declaring a class constructor), `prototype` and `__proto__`, and names starting with `__`. A computed property may only be a literal (`event.args['command']`, `history[0]`) or the counter of a `for` loop that starts at a number and is incremented or decremented (`history[i]`); `history[history.length - 1]`, `history[i + 1]` and `object[key]` are rejected: use `history.at(-1)`, `history.slice(...)`, dot properties and array methods. Each call has a 100 ms limit.

What a plugin sees (`event`, read-only):
- `event.phase`: the event; `event.modelStep`: the model step, from 0; `event.toolStep`: the tool step, from 0.
- `event.history`: an array of records in result order, one per tool call whose result is available so far; after_action includes the current result. A record has `index, modelStep, tool, args, observation, ok, executed`.
- `event.tool`, `event.args`: the current call (before_action, after_action): the tool name and arguments exactly as the model wrote them. One model step can issue several calls; their results are all shown before the next model step.
- `event.observation`: the current tool result before intervention text is added (after_action), as a text (`harness.md` §3). The harness may truncate it further before the agent sees it.
- `event.ok`: true only when the harness reports the call as successful. `event.executed`: true when the call has an after_action event, false when it was refused without one.
  - A shell command with a non-zero exit status is not ok. A non-zero exit status is common in correct work (a `grep` that finds nothing, a probe).
  - The exit status is the last pipeline stage's: a test or build run piped through `tail` or `head`, or followed by `|| true` or `; echo ...`, exits 0 even when the check failed. Recognize a failing check from the runner's own summary in the output (for example FAIL, N failed, AssertionError, Error:, panic:), never from the exit status alone; the shell result's text shows it as `Exit Code: N`.
  - There is no separate exit-code or error field: what the result says is in `observation`.
- Qwen Code has separate tools for reading (`read_file`, `grep_search`, `glob`), editing (`edit`, `write_file`, `notebook_edit`) and running commands (`run_shell_command`), so the kind of step can be told from `event.tool`. A file can still be written by a shell command (a heredoc, `sed -i`, a script), and a shell command can run anything; `>` in a command may be a redirection to a scratch file.
- Calls refused before tool validation (permission exclusions, an unregistered tool name, a failed tool_call bridge, or truncated or incomplete edit arguments) have no before_action event. Other calls have before_action, including calls whose parameters then fail validation. Calls that never start have no after_action event; they still take a tool step and enter `history` with `executed` false.
- When the agent ends a model step without a tool call, the harness raises the before_stop event (completion slot) before the run ends.

You can try your plugin on events you build yourself: `/work/tools/tryplugin /work/out/patch.mjs /tmp/events.json` runs it on a JSON array of events of the form above, through the same loader and contract checks, and prints what it returns. `patchcheck` remains the check that counts.
