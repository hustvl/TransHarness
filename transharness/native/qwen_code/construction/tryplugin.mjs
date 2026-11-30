// Session-side experiment tool. Use exactly the checker's gate, VM and contract.
import fs from 'node:fs';
import {Host} from './lib/qwen-evo/host.mjs';

try {
  if (process.argv.length !== 4) throw Error('usage: tryplugin <patch.mjs> <events.json>');
  const events = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
  if (!Array.isArray(events)) throw Error('events.json must contain an Event array');
  const host = new Host(fs.readFileSync(process.argv[2], 'utf8'));
  for (const [index, event] of events.entries()) {
    try {
      const activation = host.accept(event);
      const result = activation === null ? null : {
        kind: activation.slot === 'tools' ? 'deny' : 'message', text: activation.text,
      };
      console.log(JSON.stringify({event: index, result}));
    } catch (error) {
      console.log(JSON.stringify({event: index, error: error.message}));
    }
  }
} catch (error) {
  console.error(JSON.stringify({error: error.message}));
  process.exitCode = 1;
}
