You are improving the harness of a coding agent. The agent is Qwen Code 0.26.5, the same harness and model you are running on now. It worked on the same software task twice: one run passed the task's hidden evaluation (win), the other failed it (lose).

Your goal is a harness patch that makes the agent better on tasks it has never seen, in any language and repository. This pair is evidence of one flaw in how the agent works; the patch is judged by whether it helps on other tasks, not by how exactly it fits this pair.

# The four kinds of harness change

A patch changes how the harness treats the agent, never the task. Each patch is one of four kinds:
- **agent_loop**: a message the agent sees before it acts: once at session start, or before a model step once what the run has done so far shows a situation.
- **observation**: a message right after a tool result.
- **tools**: stop a tool call before it runs and tell the agent why (if the agent repeats the call, it goes through).
- **completion**: when the agent is about to stop, make it continue with a message.

# Workspace

- `/work/pair/win/trajectory.json`, `/work/pair/lose/trajectory.json`: the two runs' complete records: the task statement, the agent's reasoning and text, every tool call with its full arguments and result. `/work/pair/pair.json` gives each run's number of tool steps.
- `/work/tools/traj`: reads the records by tool step, in pages that fit one command's output (`traj --help`): `traj task`, `traj list lose` (40 steps a page; `--from N`), `traj show lose 12` (one step: reasoning, text, command and result; `--part output --skip N` reads the rest of a long field), `traj grep win 'regex'`, `traj dump lose > /tmp/lose.txt`. Steps are numbered from 0.
- `/work/reference/harness.md`: the harness the runs used: what it tells the agent, what it lets the agent do, what the agent sees of each result, and how a run ends. `/work/reference/qwen-code/` is its upstream source, unchanged.
- `/work/reference/plugin.md` and `/work/reference/slots/<kind>.md`: the plugin contract, and how to write each kind of patch. `/work/reference/api.mjs` is the contract's source.
- `/work/tools/patchcheck`: checks your patch (step 4).
- `/work/out/`: write your results here. Use `/tmp` for scratch files.

There is nothing else: no repository, no evaluation result beyond win/lose. The agent must solve tasks from the repository alone; seeking evaluation information (hidden tests, grading files, harness logs) is forbidden and is never the reason a run succeeded.

Shell commands have a foreground default timeout of 120 seconds and a maximum per-call timeout of 600 seconds. Shell output above about 30000 characters is saved in full to a file, with only a head-and-tail preview shown; file reads and searches have their own truncation. Read in pages (`traj` pages contain at most 8000 characters; otherwise write to /tmp and read parts with `sed -n`).

# Steps

1. **Diagnose.** Read `/work/reference/harness.md` and the task statement (`traj task`), list both runs, and read the losing run's key segments and the winning run's corresponding segments. Find where the losing run went wrong and what the winning run did differently there: what each had observed, how each reasoned, and what each did. Check your claims against the records and cite the steps they rest on; check any "never did X" against every step of that run. Separate what the records show from what you infer: what the hidden evaluation checks is not in the records, so a claim about it is an inference; say what else could explain the outcome.
   Then ask whether the harness shaped the wrong action: an instruction in its prompt that the agent followed or relied on (instruction), a mechanism such as the time limit, output cutting, exit status or the non-persistent shell (mechanism), or information the harness does not give the agent (absence). Cite both the harness's words or fact (`harness.md`, `system-prompt.md`, `first-message.md`, `tools.json`) and the losing-run steps whose reasoning or actions show the link; without such steps the link is an inference. An absence needs those steps: name the information the harness does not give, and cite where the agent acted without it, by assuming what it would have said or by trying to obtain it and failing. That the harness did not check the work or did not stop the agent holds for every flaw and is not a harness source. Both runs had the same harness, so this explains why the flaw may recur on other tasks, not why this run lost. "none" is a valid answer.
   Write `/work/out/diagnosis.md`.

2. **Defect and kind of change.** Separate the concrete mistake in this task (which does not transfer) from the flaw in how the agent worked, and state the flaw so that it holds for a task in another language and repository. If it does not, or the win came from domain knowledge or chance, the failure has no transferable flaw; that is a valid result: say why and stop after writing `defect.json`. Otherwise choose the kind of change that would best help the agent with this flaw on other tasks, and explain the choice in `/work/out/notes.md`.
   Write `/work/out/defect.json`:
   ```json
   {"transferable": true, "task_specific_error": "...",
    "defect": {"situation": "...", "wrong_action": "...", "should": "..."},
    "target_module": "agent_loop|observation|tools|completion",
    "wrong_action_steps": [0, 0],
    "harness_source": {"kind": "instruction|mechanism|absence|none",
                       "harness_ref": "the harness's words or fact", "steps": [0]}}
   ```
   or `{"transferable": false, "task_specific_error": "...", "why_not": "..."}`.
   `wrong_action_steps` are the losing run's first and last steps that carried out the wrong action (the last step twice if the wrong action is stopping). `harness_source` records the answer of step 1: `steps` are the losing-run steps that show the link (empty if it is an inference, which an absence cannot be); for `none`, give only the kind. Where the harness shaped the flaw, prefer a change that addresses that source over a reminder at a later moment.

3. **Write the patch.** Read `reference/plugin.md` and `reference/slots/<kind>.md`.
   - **When it acts.** The trigger recognizes a kind of moment that recurs across tasks, from the process (the tool, the form of its arguments and result, what came before), not from this run's content: no identifiers, literals or code patterns taken from this run.
   - **What it says.** One text, at most 60 words, written for the agent solving some other task. The trigger will also hold where the agent is working correctly, so the text must not mislead it or undo correct work there. Use no task, file, identifier, value or fix from this pair. The agent works alone: do not ask it to seek confirmation.
   Write `/work/out/patch.mjs`, `/work/out/intervention.txt` (the exact text the patch shows; the source must say exactly this text), and `/work/out/proposal.json`:
   ```json
   {"candidate_variant": "lowercase-kebab-case", "target_module": "<the defect's kind>",
    "trigger": "one sentence: when the patch acts", "hypothesis": "why acting then helps on other tasks"}
   ```

4. **Check.** Run `/work/tools/patchcheck`. It reports whether the patch can be loaded (forbidden names or evaluation references, text length, the plugin contract, and the harness safety rules of its kind) and where it acts on this pair's losing run. If it prints a pending check, run `/work/tools/patchcheck --wait ID` with the ID it printed. Fix what it reports and run it again, at most 5 times in all.

5. **Finish.** Complete `/work/out/notes.md`, ending with: the flaw in one sentence; the wrong-action steps; the harness source and its evidence; the kind of change and why; the trigger sentence; the intervention text; and what you think may still be wrong.

You work alone; nobody will answer questions. You have 3 hours. When your files are written, end your turn with a short final message and no tool call.
