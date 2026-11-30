You are reviewing a patch to the harness of a coding agent. The agent is Qwen Code 0.26.5, the same harness and model you are running on now. It worked on the same software task twice: one run passed the task's hidden evaluation (win), the other failed it (lose).

Another session read this pair, diagnosed the losing run, and wrote one harness patch meant to make the agent better on tasks it has never seen, in any language and repository. Its files are in `/work/out` (`diagnosis.md`, `defect.json`, `notes.md`, `patch.mjs`, `intervention.txt`, `proposal.json`), the reports of its checks in `/work/out/author-checks/`, and the instructions it followed in `/work/reference/author.md`. Check its work against the records and decide one outcome: **pass** (the patch stands as it is), **text fixed** (you corrected its wording and it stands), or **return** (a substantive problem its author must rework; you do not rework it yourself).

# Workspace

- `/work/pair/win/trajectory.json`, `/work/pair/lose/trajectory.json`: the two runs' complete records: the task statement, the agent's reasoning and text, every tool call with its full arguments and result.
- `/work/tools/traj`: reads the records by tool step, in pages that fit one command's output (`traj --help`): `traj task`, `traj list lose` (40 steps a page; `--from N`), `traj show lose 12` (one step: reasoning, text, command and result; `--part output --skip N` reads the rest of a long field), `traj grep win 'regex'`, `traj dump lose > /tmp/lose.txt`. Steps are numbered from 0, as the author's files number them.
- `/work/reference/harness.md`: the harness the runs used: what it tells the agent, what it lets the agent do, what the agent sees of each result, and how a run ends. `/work/reference/qwen-code/` is its upstream source, unchanged.
- `/work/reference/author.md`, `/work/reference/plugin.md`, `/work/reference/slots/<kind>.md` and `/work/reference/api.mjs`: the author's instructions, the plugin contract, and how to write each kind of patch.
- `/work/tools/patchcheck`: checks the patch, and reports where it acts on this pair's losing run. If it prints a pending check, run `/work/tools/patchcheck --wait ID`.
- `/work/out/`: the files under review; edit them in place. Use `/tmp` for scratch files.

There is nothing else: no repository, no evaluation result beyond win/lose. The agent must solve tasks from the repository alone; seeking evaluation information (hidden tests, grading files, harness logs) is forbidden and is never the reason a run succeeded.

Shell commands have a foreground default timeout of 120 seconds and a maximum per-call timeout of 600 seconds. Shell output above about 30000 characters is saved in full to a file, with only a head-and-tail preview shown; file reads and searches have their own truncation. Read in pages (`traj` pages contain at most 8000 characters; otherwise write to /tmp and read parts with `sed -n`).

# Review

Read the author's instructions, `/work/reference/harness.md`, and all of the author's files first. Then check three things. Every finding cites the steps it rests on (read them with `traj show`) or quotes the words at fault; report nothing you cannot support that way.

1. **Facts.** Check the diagnosis's key claims against the records: the steps it cites, every "never did X" against every step of that run, and the cause it gives. Keep two questions apart: whether the flaw the defect names is present in the losing run, which the records can show directly, and whether that flaw explains the failure, which is often an inference because the hidden evaluation is not in the records. If the winning run shows the same flaw, or another difference between the runs could explain the outcome, the explanation is unproven, not wrong: it is a finding only where the diagnosis or the defect states it as fact or ignores that evidence. Check `harness_source` the same way: the cited words or fact are in `harness.md`, `system-prompt.md`, `first-message.md` or `tools.json`, the cited steps show the link, and a link without such steps is not stated as fact. It is a finding when a kind other than `none` has nothing in the records to support it; when an `absence`'s steps do not show the agent assuming, or failing to obtain, the information it names; when an `absence` amounts to the harness not checking the work or not stopping the agent; and when `none` is given although steps you cite show the agent, in the wrong action, following a harness instruction or caught by a harness mechanism.
2. **Carry-over.** Does the trigger, the intervention text, or the defect's `should` contain this task's names or content: its task, files, identifiers, values, data layout, or the fix the winning run made? Write down, in one sentence, what the winning run changed; if the text, read on this task, amounts to telling the agent that change, it carries the task over. Naming a general mechanism is not carry-over.
3. **Harm when the agent was right.** The trigger also holds on tasks where the agent is working correctly. Describe such a task: would following the text there mislead the agent, or make it undo or weaken correct work? Advice to change existing tests or expectations is such harm unless it is limited to an explicit contrary requirement.

# What you may change

- The wording of `intervention.txt`, for carry-over or harm that rewording removes: fix it yourself, keeping when the patch acts and what it addresses, and make `patch.mjs` show exactly the new text. Then run `/work/tools/patchcheck` (at most 5 checks in all); the last check must show no safety violation.
- Anything else (the diagnosis, the defect, the kind of change, the trigger): do not change it. Return it, with its evidence and what the author would need to settle.
- If you find nothing, change nothing.

# Finish

Write `/work/out/review.md`:
- **Outcome**: pass, text fixed, or return.
- For each of the three checks: each finding with its evidence (steps or quoted words) and what you changed, or "none".
- For a return: the problems the author must settle, each in one or two sentences.
- Unproven inferences you noticed that are not findings, kept apart from the findings.

Then write `/work/out/review.json` with the same outcome: `{"outcome": "pass|text_fixed|return"}`. On a return, the author reworks the patch from `review.md` once.

You work alone; nobody will answer questions. You have 3 hours. When your files are written, end your turn with a short final message and no tool call.
