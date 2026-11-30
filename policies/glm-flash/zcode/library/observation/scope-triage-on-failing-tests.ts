import type { EvolutionCandidate, EvolutionEvent, Json, ObservedTool } from '@zcode/core';

// Fires once, the first time a run holds both signals at once: a successful
// shell result whose view is a test-run summary containing at least one
// failure count together with a pass count, and a successful file
// modification (in either order). At that moment the agent is acting on
// failing tests with pending or just-made edits, which is when scope creep
// into pre-existing, unrelated failures happens.
const PASS_SUMMARY = /\b\d+\s+(?:passing|passed|pass|ok)\b|\bpass(?:ed|ing)?\s*[:=]\s*\d+|\btests?\s+run\s*[:=]\s*\d+/i;
const FAIL_SUMMARY = /\b[1-9]\d*\s+(?:failing|failed|failure|failures)\b|\bfail(?:ure|ed|ing)?s?\s*[:=]\s*[1-9]\d+/i;

const TEXT = "Failing tests can include pre-existing ones outside this task's scope. Fix the failures the request describes. Before treating any other failure as a target, check whether it reproduces without your changes and whether the request covers it; leave unrelated pre-existing failures as they are, and keep the change set to what was asked.";

type TriageState = { sawFailures: boolean; sawModification: boolean; reminded: boolean };

function triageState(state: Json): TriageState {
  const s = (state ?? {}) as Partial<TriageState>;
  return { sawFailures: s.sawFailures === true, sawModification: s.sawModification === true, reminded: s.reminded === true };
}

const candidate: Omit<EvolutionCandidate, 'sourceSha256'> = {
  name: 'scope-triage-on-failing-tests',
  slot: 'observation',
  initialState: { sawFailures: false, sawModification: false, reminded: false },
  reduce: ({ state, event }: { state: Json; event: EvolutionEvent; observed: readonly ObservedTool[] }) => {
    if (event.kind !== 'observation') return { state };
    const tool = event.tool;
    const next = triageState(state);
    // Observed facts only; unknown status (null) never qualifies.
    if (tool.success === true && (tool.name === 'Write' || tool.name === 'Edit')) {
      next.sawModification = true;
    }
    if (
      tool.success === true && tool.returncode === 0 && tool.name === 'Bash' &&
      typeof tool.view === 'string' && PASS_SUMMARY.test(tool.view) && FAIL_SUMMARY.test(tool.view)
    ) {
      next.sawFailures = true;
    }
    if (!next.reminded && next.sawFailures && next.sawModification) {
      next.reminded = true;
      return { state: next as unknown as Json, effect: { kind: 'message', text: TEXT } };
    }
    return { state: next as unknown as Json };
  },
};

export default candidate;
