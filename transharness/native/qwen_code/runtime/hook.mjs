import fs from 'node:fs';
import path from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {loadHosts} from './host.mjs';
import {Events} from './events.mjs';
import {identity, readCatalog, synchronize} from './identity.mjs';

let raw = ''; for await (const chunk of process.stdin) raw += chunk;
let directory, locked = false, output = {};
try {
  const input = JSON.parse(raw);
  if (process.argv[2] !== input.hook_event_name) throw Error('Hook event argument mismatch');
  if (!process.env.QWEN_HOME) throw Error('QWEN_HOME required');
  directory = path.join(process.env.QWEN_HOME, 'qwen-evo', input.session_id);
  fs.mkdirSync(directory, {recursive: true, mode: 0o700});
  // Serialize concurrent hook processes. No stale-lock recovery or guessed ordering.
  const deadline = performance.now() + 35000;
  while (!locked) {
    try { fs.mkdirSync(path.join(directory, 'lock')); locked = true; }
    catch (error) {
      if (error.code !== 'EEXIST' || performance.now() > deadline) throw error;
      await delay(10);
    }
  }
  const journalPath = path.join(directory, 'native-hooks.jsonl');
  const previous = fs.existsSync(journalPath) ? fs.readFileSync(journalPath, 'utf8').trim().split('\n').filter(Boolean).map(JSON.parse) : [];
  fs.appendFileSync(path.join(directory, 'inputs.jsonl'), JSON.stringify(input) + '\n');
  if (fs.existsSync(path.join(directory, 'errors.jsonl'))) throw Error('Prior runner error; session cannot be replayed faithfully');
  const owner = identity(input, previous);
  const mainPath = previous.find(r => r.identity === 'main' && r.input.hook_event_name === 'SessionStart')?.input.transcript_path ||
    (owner === 'main' && input.hook_event_name === 'SessionStart' ? input.transcript_path : null);
  if (owner === 'main' && !mainPath) throw Error('Main SessionStart transcript path required');
  const synced = owner === 'main' ? await synchronize(mainPath, input, previous) :
    {catalog: mainPath ? await readCatalog(mainPath) : {calls: [], replies: []}, synchronization: null};
  const {catalog} = synced;
  const record = {input, identity: owner, assistantCount: catalog.replies.length, synchronization: synced.synchronization};
  const timeout = Number(process.argv[4]);
  if (!Number.isSafeInteger(timeout) || timeout <= 0) throw Error('Expected plugin timeout in ms');
  const hosts = loadHosts(path.resolve(process.argv[3]), timeout);
  const reducer = new Events();
  for (const old of previous.filter(r => r.identity === 'main')) for (const event of reducer.consume(old.input, {
    replies: catalog.replies.slice(0, old.assistantCount), calls: catalog.calls.filter(c => c.modelStep < old.assistantCount),
  })) for (const host of hosts) host.accept(event);
  const previousHistoryLength = reducer.history.length;
  const events = owner === 'main' ? reducer.consume(input, catalog) : [], activations = [];
  fs.appendFileSync(path.join(directory, 'records.jsonl'),
    reducer.history.slice(previousHistoryLength).map(r => JSON.stringify(r) + '\n').join(''));
  for (const event of events) {
    const {history, ...fields} = event;
    fs.appendFileSync(path.join(directory, 'events.jsonl'), JSON.stringify({...fields, historyLength: history.length}) + '\n');
    for (const host of hosts) {
      const activation = host.accept(event);
      if (activation) activations.push(activation);
    }
  }
  for (const activation of activations) fs.appendFileSync(path.join(directory, 'activations.jsonl'), JSON.stringify(activation) + '\n');
  const text = activations.map(a => a.text).join('\n\n');
  if (text) {
    if (input.hook_event_name === 'PreToolUse') output = {hookSpecificOutput: {
      hookEventName: 'PreToolUse', permissionDecision: 'deny', permissionDecisionReason: text}};
    else if (input.hook_event_name === 'Stop') output = {decision: 'block', reason: text};
    else output = {hookSpecificOutput: {hookEventName: input.hook_event_name, additionalContext: text}};
  }
  record.output = output;
  fs.appendFileSync(journalPath, JSON.stringify(record) + '\n');
  fs.appendFileSync(path.join(directory, 'outputs.jsonl'), JSON.stringify({output, identity: owner, ignored: owner !== 'main'}) + '\n');
} catch (error) {
  output = {};
  if (directory) fs.appendFileSync(path.join(directory, 'errors.jsonl'), JSON.stringify({error: String(error), raw}) + '\n');
  else process.stderr.write(String(error) + '\n');
} finally {
  if (locked) fs.rmdirSync(path.join(directory, 'lock'));
}
process.stdout.write(JSON.stringify(output));
