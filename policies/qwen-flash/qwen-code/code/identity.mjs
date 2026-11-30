// §12: positive native lifecycle identity and exact transcript synchronization.
import fs from 'node:fs/promises';
import {setTimeout as delay} from 'node:timers/promises';
import {assistantCalls} from './events.mjs';

export function identity(input, previous) {
  if (input.agent_id) return 'agent';
  // Pinned nonInteractiveCli supplies no stopPolicies; skipNextSpeakerCheck
  // defaults true. Only this runner is registered in fresh QWEN_HOME.
  // client.ts:6009-6100 then schedules Extract/Dream, with no main continuation.
  if (previous.some(r => r.identity === 'main' && r.input.hook_event_name === 'Stop' &&
      r.output && r.output.decision !== 'block')) return 'post_main';
  return 'main';
}

export async function readCatalog(file) {
  let text;
  try { text = await fs.readFile(file, 'utf8'); }
  catch (error) { if (error.code === 'ENOENT') return assistantCalls([]); throw error; }
  // A native JSONL record becomes visible when its terminating newline is
  // present. Never parse a still-being-appended final fragment as a record.
  const complete = text.slice(0, text.lastIndexOf('\n') + 1);
  return assistantCalls(complete.split('\n').filter(Boolean).map(JSON.parse));
}

export async function synchronize(file, input, previous, timeoutMs = 30000) {
  const ids = input.tool_call_id ? [input.tool_call_id] :
    (input.tool_calls || []).map(c => c.tool_call_id);
  if (ids.some(id => typeof id !== 'string' || !id)) throw Error('Missing native call ID');
  const previousCount = Math.max(0, ...previous.filter(r => r.identity === 'main').map(r => r.assistantCount));
  let catalog = await readCatalog(file), reads = 1;
  const missing = ids.filter(id => !catalog.calls.some(c => c.id === id));
  const initialAssistantCount = catalog.replies.length;
  const ready = () => ids.every(id => catalog.calls.some(c => c.id === id)) &&
    // Stop has no call ID; it requires the new, tool-free assistant record
    // that this native Stop concludes, beyond previously processed replies.
    (input.hook_event_name !== 'Stop' ||
      (catalog.replies.length > previousCount && catalog.replies.at(-1).calls.length === 0));
  const started = performance.now();
  while (!ready()) {
    if (performance.now() - started >= timeoutMs) throw Error(
      `Transcript synchronization timeout (${timeoutMs}ms): ${JSON.stringify({ids, previousCount, event: input.hook_event_name})}`);
    await delay(10);
    catalog = await readCatalog(file); reads++;
  }
  return {catalog, synchronization: {initialAssistantCount, missingIds: missing, reads, waitMs: performance.now() - started}};
}
