import fs from 'node:fs';
import {pathToFileURL} from 'node:url';
import {Events, coverage} from './events.mjs';
import {loadHosts} from './host.mjs';
import {identity} from './identity.mjs';

function catalog(record) {
  const calls = [], replies = [], results = new Map();
  for (const step of record.steps) {
    if (step.source !== 'agent') continue;
    const reply = {modelStep: replies.length, calls: []};
    for (const c of step.tool_calls || []) {
      calls.push({id: c.tool_call_id, index: calls.length, modelStep: reply.modelStep, tool: c.function_name, args: c.arguments});
      reply.calls.push(c.tool_call_id);
    }
    replies.push(reply);
    for (const r of step.observation?.results || []) {
      const value = JSON.parse(r.content);
      const observation = r.extra?.native_pre_hook_observation ?? value.output ?? value.error;
      const native = r.extra?.native_tool_result;
      if (!native || typeof observation !== 'string') throw Error('Replay requires structured native result and text');
      results.set(r.source_call_id, {observation, native, rule: coverage(native, observation)});
    }
  }
  return {calls, replies, results};
}

function resultInput(call, result, name) {
  const base = {hook_event_name: name, tool_call_id: call.id};
  if (name === 'PostToolUse') return {...base, tool_response: {llmContent: result.observation}};
  if (name === 'PostToolUseFailure') return {...base, error: result.observation};
  return {hook_event_name: 'PostToolBatch', tool_calls: [{tool_call_id: call.id,
    status: result.native.status, tool_response: {execution_status: result.native.executionStatus,
      error_type: result.native.errorType,
      response_parts: [{functionResponse: {response: {[result.native.status === 'success' ? 'output' : 'error']: result.observation}}}]}}]};
}

export function replay(record, hosts = [], {collectEvents = true} = {}) {
  if (record.schema_version !== 'ATIF-v1.7') throw Error('Expected ATIF-v1.7');
  const cat = catalog(record), reducer = new Events(), events = [], activations = [];
  const consume = (input, count = cat.replies.length) => {
    const visible = {calls: cat.calls.filter(c => c.modelStep < count), replies: cat.replies.slice(0, count)};
    for (const event of reducer.consume(input, visible)) {
      if (collectEvents) events.push(event);
      for (const host of hosts) { const a = host.accept(event); if (a) activations.push(a); }
    }
  };
  const journal = record.extra?.native_hooks;
  if (journal) {
    if (!journal.some(r => r.identity === 'main' && r.input.hook_event_name === 'SessionStart'))
      throw Error('Native hook journal lacks main SessionStart');
    // Use raw native hook order/visibility, never stored plugin Events/effects.
    // Derive call identity, status, observation and coverage independently from ATIF.
    const seenPre = new Set(), seenPost = new Set();
    const processed = [];
    for (const entry of journal) {
      const raw = entry.input, name = raw.hook_event_name;
      const owner = identity(raw, processed);
      if (entry.identity !== owner) throw Error('Missing or inconsistent positive native identity');
      processed.push(entry);
      if (owner !== 'main') continue;
      const call = cat.calls.find(c => c.id === raw.tool_call_id);
      if (['PreToolUse', 'PostToolUse', 'PostToolUseFailure'].includes(name)) {
        if (!call || call.modelStep >= entry.assistantCount) throw Error('Unsynchronized main call');
        const result = cat.results.get(call.id);
        if (name === 'PreToolUse') {
          if (result && !result.rule.before) throw Error(`Coverage refuted: unexpected PreToolUse ${call.id}`);
          seenPre.add(call.id);
          consume({hook_event_name: name, tool_call_id: call.id}, entry.assistantCount);
        } else {
          if (!result?.rule.after || (name === 'PostToolUse') !== (result.native.status === 'success'))
            throw Error(`Coverage refuted: unexpected post hook ${call.id}`);
          seenPost.add(call.id);
          consume(resultInput(call, result, name), entry.assistantCount);
        }
      } else if (name === 'PostToolBatch') {
        const tool_calls = [];
        for (const c of raw.tool_calls) {
          const call = cat.calls.find(v => v.id === c.tool_call_id);
          if (!call || call.modelStep >= entry.assistantCount) throw Error('Unsynchronized main batch call');
          tool_calls.push(...resultInput(call, cat.results.get(call.id), name).tool_calls);
        }
        consume({hook_event_name: name, tool_calls}, entry.assistantCount);
      } else consume({hook_event_name: name}, entry.assistantCount);
    }
    for (const [id, result] of cat.results) {
      if (result.rule.before !== seenPre.has(id) || result.rule.after !== seenPost.has(id))
        throw Error(`Coverage refuted: missing native hook ${id}`);
      if (!reducer.results.has(id)) throw Error(`Missing main result in history: ${id}`);
    }
    for (const reply of cat.replies) if (reply.calls.length && reply.calls.every(id => cat.results.has(id)) &&
        !reducer.queried.has(reply.modelStep)) throw Error(`Missing before_query: ${reply.modelStep}`);
  } else {
    // Historical ATIF does not preserve concurrent hook interleaving. Use its
    // explicit call order and observation order, without claiming historical
    // live-order equivalence. Missing observations never become result events.
    consume({hook_event_name: 'SessionStart'}, 0);
    for (const reply of cat.replies) {
      const count = reply.modelStep + 1;
      for (const id of reply.calls) {
        const call = cat.calls.find(c => c.id === id), result = cat.results.get(id);
        if (result && result.rule.before) consume({hook_event_name: 'PreToolUse', tool_call_id: id}, count);
      }
      for (const [id, result] of cat.results) {
        const call = cat.calls.find(c => c.id === id);
        if (call.modelStep !== reply.modelStep) continue;
        consume(resultInput(call, result, result.rule.after
          ? (result.native.status === 'success' ? 'PostToolUse' : 'PostToolUseFailure') : 'PostToolBatch'), count);
      }
      if (!reply.calls.length) consume({hook_event_name: 'Stop'}, count);
    }
  }
  return {events, activations};
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    let text = ''; for await (const chunk of process.stdin) text += chunk;
    const input = JSON.parse(text);
    const output = replay(input.trajectory, input.manifest ? loadHosts(input.manifest) : []);
    process.stdout.write(JSON.stringify(output));
  } catch (error) { process.stderr.write(String(error) + '\n'); process.exitCode = 1; }
}
