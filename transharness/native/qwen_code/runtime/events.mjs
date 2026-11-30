// The single live/replay event constructor and scheduler coverage rule.
// Pinned coreToolScheduler.ts: 3341-3574 (pre gates), 5793-5825 (hook deny),
// 6690/7232 (PostToolUse/Failure), 7824-7834 (budget then PostToolBatch).
export const TRUNCATION_EDIT_REJECTION =
  'Your previous response was truncated due to max_tokens limit, ' +
  'which produced incomplete file content. ' +
  'The tool call has been rejected to prevent writing ' +
  'truncated content to the file. ' +
  'You MUST split the content into smaller parts: ' +
  'first write_file with a skeleton/partial content, ' +
  'then use edit to add the remaining sections incrementally. ' +
  'Do NOT retry with the same large content.';
export const INCOMPLETE_ARGS_EDIT_REJECTION =
  "This tool call's arguments arrived incomplete, so the file content would " +
  'have been partial. The response did not come close to the max_tokens limit, ' +
  'so this was malformed generation rather than truncation. The tool call has ' +
  'been rejected to prevent writing incomplete content to the file. Re-issue ' +
  'it as the only tool call this turn with the full content, or write a ' +
  'skeleton first and add the rest with incremental edits. ' +
  'Do NOT retry unchanged.';
export function coverage(native, observation) {
  if (!native || typeof observation !== 'string') throw Error('Native result required for coverage');
  if (!['success','error','cancelled'].includes(native.status) || typeof native.executionStatus !== 'string')
    throw Error('Native status/executionStatus required');
  const type = native.errorType;
  const preRejected = type === 'tool_not_registered' ||
    (type === 'execution_denied' && (
      /^(?:\[tool_call bridge refused\]\s*)?Qwen Code requires permission to use /.test(observation) ||
      /^"[^"]+" is not listed in the active core tools allowlist/.test(observation))) ||
    (['invalid_tool_params','execution_denied'].includes(type) && observation.startsWith('[tool_call bridge refused]')) ||
    (['output_truncated', 'invalid_tool_params'].includes(type) && (
      observation.startsWith(TRUNCATION_EDIT_REJECTION) || observation.startsWith(INCOMPLETE_ARGS_EDIT_REJECTION)));
  return {before: !preRejected, after: native.executionStatus !== 'not_started'};
}

export function textResponse(parts) {
  return (parts || []).map(p => {
    if (p.functionResponse) {
      const response = p.functionResponse.response;
      const value = response?.output ?? response?.error;
      if (typeof value !== 'string') throw Error('Non-text functionResponse requires explicit native representation');
      return value;
    }
    if (typeof p.text === 'string') return p.text;
    throw Error('Non-text observation');
  }).join('\n');
}

export function assistantCalls(records) {
  const calls = [], replies = [];
  for (const r of records) {
    if (r.type !== 'assistant' || r.provenance !== 'assistant_output') continue;
    const reply = {modelStep: replies.length, calls: []};
    for (const p of r.message.parts) if (p.functionCall) {
      const f = p.functionCall;
      const call = {id: f.id, index: calls.length, modelStep: reply.modelStep, tool: f.name, args: f.args};
      if (calls.some(c => c.id === call.id)) throw Error('Duplicate main call ID');
      calls.push(call); reply.calls.push(call.id);
    }
    replies.push(reply);
  }
  return {calls, replies};
}

export class Events {
  constructor() { this.history = []; this.results = new Map(); this.queried = new Set(); this.started = false; }
  make(phase, modelStep, toolStep, fields = {}) {
    // Records/args are never mutated by this reducer; snapshot array membership.
    // Host serializes to JSON and deep-freezes the candidate's separate copy.
    return {phase, modelStep, toolStep, history: this.history.slice(), ...fields};
  }
  consume(input, catalog) {
    const {calls, replies} = catalog;
    const name = input.hook_event_name;
    const current = calls.find(c => c.id === input.tool_call_id);
    const emitted = [];
    const emit = (phase, call, fields) => emitted.push(this.make(phase, call.modelStep, call.index, fields));
    const finish = (call, observation, ok, executed) => {
      if (this.results.has(call.id)) return;
      const record = {index: call.index, modelStep: call.modelStep, tool: call.tool, args: call.args, observation, ok, executed};
      // after_action observes the history including the current result.
      this.results.set(call.id, record); this.history.push(record);
      if (executed) emit('after_action', call, {tool: call.tool, args: call.args, observation, ok, executed});
    };
    if (name === 'SessionStart' && !this.started) {
      this.started = true; emitted.push(this.make('session_start', 0, 0));
    } else if (name === 'PreToolUse' && current) {
      emit('before_action', current, {tool: current.tool, args: current.args});
    } else if (name === 'PostToolUse' && current) {
      const content = input.tool_response.llmContent;
      finish(current, typeof content === 'string' ? content : textResponse(content), true, true);
    } else if (name === 'PostToolUseFailure' && current) {
      finish(current, input.error, false, true);
    } else if (name === 'PostToolBatch') {
      for (const c of input.tool_calls) {
        const call = calls.find(v => v.id === c.tool_call_id);
        if (!call || this.results.has(call.id)) continue;
        const native = {status: c.status, executionStatus: c.tool_response.execution_status, errorType: c.tool_response.error_type};
        const observation = textResponse(c.tool_response.response_parts);
        if (coverage(native, observation).after) throw Error(`Missing PostToolUse/Failure: ${call.id}`);
        finish(call, observation, c.status === 'success', false);
      }
    } else if (name === 'Stop') {
      const last = replies.at(-1);
      if (last && !last.calls.length) emitted.push(this.make('before_stop', last.modelStep, calls.length));
    }
    if (['PostToolUse', 'PostToolUseFailure', 'PostToolBatch'].includes(name)) {
      for (const reply of replies) if (reply.calls.length && !this.queried.has(reply.modelStep) &&
        reply.calls.every(id => this.results.has(id))) {
        this.queried.add(reply.modelStep);
        emitted.push(this.make('before_query', reply.modelStep, Math.max(...calls.filter(c => c.modelStep === reply.modelStep).map(c => c.index))));
      }
    }
    return emitted;
  }
}
