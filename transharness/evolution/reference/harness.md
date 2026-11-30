# The harness of the recorded runs

Both runs in `/work/pair` are mini-swe-agent 2.4.6 (Mini), run inside the task's container with Mini's own configuration `config/mini.yaml` (cost limit set to 0). A patch runs inside this same harness. This page states what the harness tells the agent, what it lets the agent do, what the agent sees of each result, and how a run ends; it does not say which of these matter for a given failure.

The upstream source, unchanged, is in `/work/reference/minisweagent/` (its license in `LICENSE.md`). The recorded runs used:
- `agents/interactive.py` (yolo mode, no confirmation) on top of `agents/default.py`: the loop;
- `models/litellm_model.py` and `models/utils/actions_toolcall.py`: the tool, the parsing of tool calls, the rendering of results;
- `environments/local.py`: how a command runs;
- `config/mini.yaml`: the prompts and templates (`cat` shows it whole).

Where this page and the source differ, the source holds. Your own session runs its commands through `environments/docker.py` (`docker exec`), so some details, such as what survives a timeout, differ there from the recorded runs.

## 1. What the agent is told

- The system message is `agent.system_template`: "You are a helpful assistant that can interact with a computer."
- The first user message is `agent.instance_template` with the task inserted at `{{task}}`. `traj task` prints only the inserted task; everything else in that message comes from the harness and is the same for every task: a six-step "Recommended Workflow", the "Command Execution Rules", an example response, the machine's `uname` (`{{system}} {{release}} {{version}} {{machine}}`), and command examples for creating a file, editing with `sed`, and viewing numbered lines. Read the template itself for its exact words.
- When a response has no tool call, or a tool call the harness cannot parse, the agent gets the message rendered from `model.format_error_template` instead of a result.

## 2. How a command runs

- The agent has one tool, `bash`, described as "Execute a bash command", with one argument, `command`. A response must contain at least one tool call; several calls in one response run one after another, and their results are shown together after the last one ran.
- Each command runs on its own as `/bin/sh -c <command>` (`subprocess.Popen(..., shell=True)`), in the task image's `/bin/sh`, which in some images is dash rather than bash: bash-only syntax and builtins (`[[`, `source`, `disown`, the `time` keyword) then fail with `sh: 1: ...: not found`. Every command starts in the same directory with the same environment: `cd` and `export` do not carry over to the next command. The harness adds `PAGER=cat`, `MANPAGER=cat`, `LESS=-R`, `PIP_PROGRESS_BAR=off` and `TQDM_DISABLE=1` to the environment. Mini was started with its input from `/dev/null`, so a command that waits for input reads end-of-file.
- stdout and stderr are captured together, as one output.
- **30-second limit.** The harness stops every command after 30 seconds (`timeout: 30` in the environment's configuration). The agent cannot change this: a command wrapped as `timeout 300 ...` is still stopped at 30 seconds. On expiry the harness kills the command's whole process group, and the result has returncode -1, `exception_info` `An error occurred while executing the command: Command '<command>' timed out after 30 seconds`, and whatever the command had printed by then.
- **Background processes.** The harness waits until the command's output is closed. `cmd &` whose output still goes to the command's output therefore keeps the command waiting until the 30 seconds expire, and is killed with it. `nohup cmd > file 2>&1 &` returns at once; the process keeps running after the command has returned, and later commands can read its output from the file.
- There is no limit on the number of model steps, on cost, or on time (`step_limit: 0`, `cost_limit: 0`, `wall_time_limit_seconds: 0`), and the agent is not told how many steps it has taken.

## 3. What the agent sees of a result

Each result is rendered with `model.observation_template`, as a JSON text:
- An output shorter than 10000 characters is shown whole, as `{"returncode": N, "output": "..."}`, with `exception_info` added when there is one. A longer output is shown as its first 5000 characters (`output_head`), its last 5000 (`output_tail`), the number of characters left out (`elided_chars`) and `"warning": "Output too long."`; the middle is not kept anywhere the agent can read later.
- A result is the command's own output: the harness adds no diff or list of changed files.
- `returncode` is the exit status of the shell command as a whole, which for a pipeline is that of its last stage: `pytest ... | tail -20` exits 0 when the tests fail.
- Every model step is sent the whole conversation so far: the system message, the first user message, and every earlier response and result. Nothing is summarized or removed. A conversation longer than the model's context window ends the run with an error.

## 4. How a run ends

- **Submission.** When a command's output, after leading whitespace, begins with the line `COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT` and its returncode is 0, the run ends. Calls after it in the same response are not run; their results read returncode -1 and `exception_info` `action was not executed`. The agent cannot continue after it.
- Three responses in a row that get the format-error message end the run.
- A model API error that the harness does not retry ends the run with an error.
