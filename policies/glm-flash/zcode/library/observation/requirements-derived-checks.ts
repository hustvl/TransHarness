import type { EvolutionCandidate } from '@zcode/core';

// Shown once per session, immediately after the agent authors its first
// self-check: a successful Write or Edit whose arguments assert expected
// results of behavior. The trigger reads only the tool name, its arguments
// and the recorded success — never the tool result text.
const TEXT =
  'A check you write yourself can only confirm your reading of the requirements; it cannot catch a misreading. Before trusting its result, re-derive each expected value directly from the requirement text, and confirm that one interpretation satisfies every stated requirement at the same time. Where requirements seem to conflict, prefer the reading under which all of them can hold.';

type JsonValue =
  | null
  | boolean
  | number
  | string
  | readonly JsonValue[]
  | { readonly [key: string]: JsonValue };

function isRecord(value: JsonValue): value is { readonly [key: string]: JsonValue } {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function checkContent(name: string, input: JsonValue): string | null {
  if (name !== 'Write' && name !== 'Edit') return null;
  if (!isRecord(input)) return null;
  const content = name === 'Write' ? input['content'] : input['new_string'];
  return typeof content === 'string' ? content : null;
}

// Assertion constructs across common languages: Python assert / pytest.raises,
// JavaScript expect(...) and chai-style .raises(...), Java assertThrows /
// assertTrue, Rust assert!. Plain language keywords, not task content.
const ASSERTION = /\bassert|\bpytest\s*\.\s*raises|\.\s*raises\s*\(|\bexpect\s*\(/i;

const candidate: Omit<EvolutionCandidate, 'sourceSha256'> = {
  slot: 'observation',
  name: 'requirements-derived-checks',
  initialState: false,
  reduce: ({ state, event }) => {
    if (state === true || event.kind !== 'observation') return { state };
    const tool = event.tool;
    if (tool.success !== true) return { state };
    const content = checkContent(tool.name, tool.input);
    if (content === null || !ASSERTION.test(content)) return { state };
    return { state: true, effect: { kind: 'message', text: TEXT } };
  },
};

export default candidate;
