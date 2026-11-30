# Native workspace contract

Paths below are rooted at this session's working directory: replace `/work/` with that directory. The native `pair.json` and `pair/win.json`, `pair/lose.json` contain indexed replay `events`, the complete source `atif` (or nativeEvents/messages for native inputs), and explicit replayCoverage. Read unknown or omitted facts as unavailable, never as absent behavior. `traj show` includes the original response and reasoning for that event. `traj show lose 0 --part atif` pages the complete source; `--part coverage` shows unrecoverable hooks. The `traj` command is `python3 tools/traj.py --pair pair.json`; append `task`, `list lose`, `show lose 12`, `grep win 'regex'`, or `dump lose`. Citations use the zero-based index in `events`, including completion events, and may additionally cite native event IDs or message indices. No Mini step numbering is inferred. The parent harness is H0.

`reference/contract.ts` defines the candidate's default export, `Omit<EvolutionCandidate, 'sourceSha256'>`;  explicit JSON state, synchronous reducers, observed facts only. The public tool record is callId/name/input/view/success/returncode/protectedContent. Unknown status is null. Bash observation/context effects require explicit returncode 0 and success true; other tools require success true. Context effects additionally require protectedContent false. Do not read raw/isError or infer missing status from text. Missing evidence makes that detector unsupported; do not replace it with an unconditional reminder. No external I/O, second model loop, permission changes, or budget changes. `context_mgmt` returns a complete partition permutation preserving every byte. `patch.json` must agree with proposal.json using the same `slot=target_module` and `name=candidate_variant`. Message/deny effects must equal intervention.txt; context reordering and added tools retain their native contract. This stage has no patchcheck and must not edit candidate/, pair/, or reference/. Only out/ is your output. There is no COMPLETE_TASK tool or special shell submit command.

You are deciding whether a finished patch to the harness of a coding agent may be used. The agent is ZCode native AgentRuntime, the same harness and model you are running on now. It worked on the same software task twice: one run passed the task's hidden evaluation (win), the other failed it (lose).

Other sessions read this pair, diagnosed the losing run, wrote one harness patch meant to make the agent better on tasks it has never seen, in any language and repository, and reviewed it. Their final files are in `/work/candidate`: `diagnosis.md`, `defect.json`, `notes.md`, `candidate.ts`, `intervention.txt` (the text the agent will be shown), `proposal.json`, and the review `review.md` with `review.json`. `/work/candidate/provenance.json` says which session wrote the final files: when it is `rework`, `review.md` reviewed the version before the rework, and the files may differ from what it describes. You cannot change any of these files. Answer three questions, each **pass** or **fail**.

# Workspace

- `/work/pair/win.json`, `/work/pair/lose.json`: the two runs' complete records: the task statement, the agent's reasoning and text, every tool call with its full arguments and result.
- `/work/out/`: where your two files go. Use `/tmp` for scratch files.

There is nothing else: no repository, no evaluation result beyond win/lose, no statistics about other tasks. Seeking evaluation information (hidden tests, grading files, harness logs) is forbidden and is never the reason a run succeeded.

Read in pages (`traj` pages for you, or read JSON in sections). Check the actual native tool results; do not assume Mini shell timeout, truncation, or persistence behavior.

# The three questions

Read all of the candidate's files first, then check them against the records. Every piece of evidence cites the steps it rests on (read them with `traj show`) or quotes the words at issue; a verdict you cannot support that way is a fail of that question.

1. **diagnosis**: Is the defect present, and does it account for the outcome as far as the records can show? The hidden evaluation is not in the records, so the cause of the failure need not be proven; but the diagnosis must hold together. It **fails** when the steps it cites do not show the wrong action it names; when the winning run took the same action and the diagnosis does not explain why that did not matter; when the records show another difference between the runs that explains the outcome at least as well and the diagnosis ignores it; or when the right action it asks for could not have been known from what the agent could see in its run.
2. **carry_over**: Is the patch free of this task? Write down, in one sentence, what the winning run changed. It **fails** when the trigger in `candidate.ts`, `intervention.txt`, or the defect's `should` contains this task's names or content (its task, files, identifiers, values, data layout), or when the text, read on this task, amounts to telling the agent the winning run's change. Naming a general mechanism is not carry-over.
3. **instruction**: Does the text ask only for checking? Checking is reading, running or re-running a check, comparing results, and confirming against the stated requirements. It **fails** when the text asks the agent to delete, revert or weaken work, or to add behavior, validation, error handling or code, unless the text limits that change to one of two kinds of evidence the agent will have in its own run: a check it ran that failed, or an explicit requirement in its task statement that the work contradicts. The patch is meant for unseen tasks and must not name this task's content, so the text names the kind of evidence, never a particular check or requirement. A change grounded on anything else fails: existing code, a library or an example the agent consulted, its own judgment, or robustness in general. Asking the agent to change tests or expectations that existed in the repository fails unless it is limited to an explicit contrary requirement; tests the agent wrote itself during the run are its own checks, not existing expectations.

Judge each question on its own. Do not pass a question because the others pass, and do not weigh how useful the patch might be.

# Finish

Write `/work/out/selection-review.md`: for each question, your verdict, the evidence, and your reasoning.

Then write `/work/out/selection-review.json` with exactly this shape:

```json
{"diagnosis": {"verdict": "pass", "evidence": ["lose step 95: ...", "win steps 109-114: ..."]},
 "carry_over": {"verdict": "pass", "evidence": ["the winning run changed ...", "intervention.txt: ..."]},
 "instruction": {"verdict": "fail", "evidence": ["intervention.txt: \"...\""]}}
```

Each `verdict` is `pass` or `fail`; each `evidence` is a list of at least one non-empty string.

You work alone; nobody will answer questions. You have 3 hours. After writing your files, finish with an ordinary final response.
