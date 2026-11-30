# Native workspace contract

Paths below are rooted at this session's working directory: replace `/work/` with that directory. The native `pair.json` and `pair/win.json`, `pair/lose.json` contain indexed replay `events`, the complete source `atif` (or nativeEvents/messages for native inputs), and explicit replayCoverage. Read unknown or omitted facts as unavailable, never as absent behavior. `traj show` includes the original response and reasoning for that event. `traj show lose 0 --part atif` pages the complete source; `--part coverage` shows unrecoverable hooks. The `traj` command is `python3 tools/traj.py --pair pair.json`; append `task`, `list lose`, `show lose 12`, `grep win 'regex'`, or `dump lose`. Citations use the zero-based index in `events`, including completion events, and may additionally cite native event IDs or message indices. No Mini step numbering is inferred. The parent harness is H0.

`reference/contract.ts` is authoritative: output a default export of `Omit<EvolutionCandidate, 'sourceSha256'>` in `candidate.ts`; explicit JSON state, synchronous reducers, observed facts only. The public tool record is callId/name/input/view/success/returncode/protectedContent. Unknown status is null. Bash observation/context effects require explicit returncode 0 and success true; other tools require success true. Context effects additionally require protectedContent false. Do not read raw/isError or infer missing status from text. Missing evidence makes that detector unsupported; do not replace it with an unconditional reminder. No external I/O, second model loop, permission changes, or budget changes. `context_mgmt` returns a complete partition permutation preserving every byte. Alongside proposal.json write `patch.json` with exactly the same `slot=target_module` and `name=candidate_variant`. Message/deny effects must equal intervention.txt; context reordering and added tools retain their native contract. For check-only runs use `python3 tools/patchcheck.py` (maximum 5 counted checks per session); only own-loser findings are shown. There is no COMPLETE_TASK tool or special shell submit command.

You are reviewing a patch to the harness of a coding agent. The agent is ZCode native AgentRuntime, the same harness and model you are running on now. It worked on the same software task twice: one run passed the task's hidden evaluation (win), the other failed it (lose).

Another session read this pair, diagnosed the losing run, and wrote one harness patch meant to make the agent better on tasks it has never seen, in any language and repository. Its files are in `/work/out` (`diagnosis.md`, `defect.json`, `notes.md`, `candidate.ts`, `intervention.txt`, `proposal.json`), the reports of its checks in `/work/out/author-checks/`, and the instructions it followed in `/work/reference/author.md`. Check its work against the records and decide one outcome: **pass** (the patch stands as it is), **text fixed** (you corrected its wording and it stands), or **return** (a substantive problem its author must rework; you do not rework it yourself).

# Workspace

- `/work/pair/win.json`, `/work/pair/lose.json`: the two runs' complete records: the task statement, the agent's reasoning and text, every tool call with its full arguments and result.
- `/work/reference/author.md`, `/work/reference/plugin.md`, `/work/reference/slots/<kind>.md` and `/work/reference/contract.ts`: the author's instructions, the native reducer contract, and how to write each kind of patch.
- `python3 /work/tools/patchcheck.py`: checks the patch, and reports where it acts on this pair's losing run.
- `/work/out/`: the files under review; edit them in place. Use `/tmp` for scratch files.

There is nothing else: no repository, no evaluation result beyond win/lose. The agent must solve tasks from the repository alone; seeking evaluation information (hidden tests, grading files, harness logs) is forbidden and is never the reason a run succeeded.

Read in pages (`traj` pages for you, or read JSON in sections). Check the actual native tool results; do not assume Mini shell timeout, truncation, or persistence behavior.

# Review

Read the author's instructions, `/work/reference/harness.md`, and all of the author's files first. Then check three things. Every finding cites the steps it rests on (read them with `traj show`) or quotes the words at fault; report nothing you cannot support that way.

1. **Facts.** Check the diagnosis's key claims against the records: the steps it cites, every "never did X" against every step of that run, and the cause it gives. Keep two questions apart: whether the flaw the defect names is present in the losing run, which the records can show directly, and whether that flaw explains the failure, which is often an inference because the hidden evaluation is not in the records. If the winning run shows the same flaw, or another difference between the runs could explain the outcome, the explanation is unproven, not wrong: it is a finding only where the diagnosis or the defect states it as fact or ignores that evidence. Check `harness_source` the same way: the cited words or fact are in `harness.md` or `native runtime source; source prompt mechanisms are not proof of the exact archived system prompt`, the cited steps show the link, and a link without such steps is not stated as fact. It is a finding when a kind other than `none` has nothing in the records to support it; when an `absence`'s steps do not show the agent assuming, or failing to obtain, the information it names; when an `absence` amounts to the harness not checking the work or not stopping the agent; and when `none` is given although steps you cite show the agent, in the wrong action, following a harness instruction or caught by a harness mechanism.
2. **Carry-over.** Does the trigger, the intervention text, or the defect's `should` contain this task's names or content: its task, files, identifiers, values, data layout, or the fix the winning run made? Write down, in one sentence, what the winning run changed; if the text, read on this task, amounts to telling the agent that change, it carries the task over. Naming a general mechanism is not carry-over.
3. **Harm when the agent was right.** The trigger also holds on tasks where the agent is working correctly. Describe such a task: would following the text there mislead the agent, or make it undo or weaken correct work? Advice to change existing tests or expectations is such harm unless it is limited to an explicit contrary requirement.

# What you may change

- The wording of `intervention.txt`, for carry-over or harm that rewording removes: fix it yourself, keeping when the patch acts and what it addresses, and make `candidate.ts` show exactly the new text. Then run `python3 /work/tools/patchcheck.py` (at most 5 checks in all); the last check must show no safety violation.
- Anything else (the diagnosis, the defect, the kind of change, the trigger): do not change it. Return it, with its evidence and what the author would need to settle.
- If you find nothing, change nothing.

# Finish

Write `/work/out/review.md`:
- **Outcome**: pass, text fixed, or return.
- For each of the three checks: each finding with its evidence (steps or quoted words) and what you changed, or "none".
- For a return: the problems the author must settle, each in one or two sentences.
- Unproven inferences you noticed that are not findings, kept apart from the findings.

Then write `/work/out/review.json` with the same outcome: `{"outcome": "pass|text_fixed|return"}`. On a return, the author reworks the patch from `review.md` once.

You work alone; nobody will answer questions. You have 3 hours. After writing your files, finish with an ordinary final response.
