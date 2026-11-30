# The harness of the recorded runs

Both runs in `/work/pair` are Qwen Code 0.26.5, run once per task inside the task's container, non-interactively: the task is passed as the prompt of `qwen` with the arguments in `/work/reference/cli_args.json` (`--yolo`, so no call waits for confirmation) and the settings in `/work/reference/settings.json` (a fresh settings and memory directory for every run). A patch runs inside this same harness. This page states what the harness tells the agent, what it lets the agent do, what the agent sees of each result, and how a run ends; it does not say which of these matter for a given failure.

The upstream source, unchanged, is in `/work/reference/qwen-code/` (its license in `LICENSE`). The parts the recorded runs used:
- `packages/core/src/core/prompts.ts`: the system prompt; `packages/core/src/core/client.ts`: the loop of model requests;
- `packages/core/src/core/coreToolScheduler.ts`: how tool calls are checked, run and returned;
- `packages/core/src/tools/`: the tools (`shell.ts`, `read-file.ts`, `edit.ts`, `write-file.ts`, `grep.ts`, `glob.ts`, `tool-search.ts`, `tool-call.ts`);
- `packages/core/src/services/chatCompressionService.ts`: how a long conversation is compressed.

The harness's own words, as rendered for a run in `/app`: `/work/reference/system-prompt.md` (the system message), `/work/reference/first-message.md` (the parts of the first user message the harness adds around the task) and `/work/reference/tools.json` (the tools offered on the first request, with their descriptions). Dates and directory listings in them are those of the rendering, not of the recorded runs. Where this page and the source differ, the source holds.

## 1. What the agent is told

- The system message is Qwen Code's system prompt (`system-prompt.md`): its rules for software engineering work, its workflow, and its rules for tools. It is the same for every task.
- The first user message holds the task as given, together with parts the harness adds and that are the same for every task apart from dates and paths: the list of available skills, the date and working directory, a git snapshot when the working directory is a git repository, the list of deferred tools, and the auto-memory catalog (empty at the start of a run). `traj task` prints only the task.
- The first request offers ten tools: `edit`, `glob`, `grep_search`, `notebook_edit`, `read_file`, `run_shell_command`, `skill`, `tool_call`, `tool_search`, `write_file` (`tools.json` has their descriptions; for example, `grep_search`'s description tells the agent to use it rather than `grep` or `rg` in the shell). Further tools are deferred: `tool_search` shows a deferred tool's parameters and `tool_call` runs it; `tool_call` is itself a registered tool.

## 2. How a tool call runs

- A response may contain several tool calls. The harness checks and runs them, some at the same time, and the next model request carries all their results.
- Some calls are refused before anything runs, and the agent gets an error result instead: a tool name that is not registered (`Tool "<name>" not found in registry...`, with suggested names); parameters that fail the tool's checks (for example a missing required parameter, a `timeout` above 600000, a path that does not exist, or a shell command the harness blocks, such as a foreground `sleep` followed by other commands, with the advice to run it in the background).
- `run_shell_command` runs its command as `bash -c <command>` in a new process. It starts in the call's `directory` argument or the project directory: `cd` and `export` do not carry over to the next call. A foreground command is stopped after 120 seconds by default; the call's `timeout` parameter sets another limit, in milliseconds, up to 600000. With `is_background` the command runs in the background, managed by the harness, and its output is read with the task tools.
- `edit` and `write_file` change files directly. `edit` replaces `old_string` with `new_string` and fails when the file was not read in this run, when it changed since it was read, when `old_string` is not found or is found a different number of times than expected, or when nothing would change. Overwriting an existing file with `write_file` also requires having read it.

## 3. What the agent sees of a result

- Each result is a text. A shell result reads `Command: ...`, `Directory: ...`, `Output: ...`, `Error: ...`, `Exit Code: N`, `Signal: ...`, `Process Group PGID: ...`. A non-zero exit status makes the result an error result; its text has the same form.
- `Exit Code` is that of the command as a whole, which for a pipeline is that of its last stage: `pytest ... | tail -20` exits 0 when the tests fail.
- A shell output of more than about 30000 characters is saved in full to a file, and the result shows its beginning and end with the file's path. The general result limit is 25000 characters or 1000 lines, with the note `Tool output was too large and has been truncated`; `read_file` manages its own pages (`offset`, `limit`), and `grep_search` limits the number of matching lines and characters and says when it did. The results of one response together are limited to 200000 characters.
- An `edit` result says the file was updated and shows the changed lines; other results add no diff or list of changed files.
- Every model request carries the conversation so far. When it nears the model's context window, the harness compresses it: older history is replaced by a summary of the state, followed by recent files and the latest turns.

## 4. How a run ends

- When a model response has no tool call, the run ends; that response is the agent's last message.
- After the run has ended, the harness may make a separate model request that updates its memory files; it is not part of the agent's work on the task.
- A model API error that the harness does not recover from ends the run with an error.
