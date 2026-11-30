import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import vm from 'node:vm';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../policies');
let checked = 0;
function visit(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) visit(file);
    else if (file.endsWith('.ts')) {
      new vm.SourceTextModule(stripTypeScriptTypes(readFileSync(file, 'utf8')), { identifier: file });
      checked++;
    }
  }
}
visit(root);
async function load(name) {
  const file = path.join(root, 'glm-flash/zcode/library/observation', name + '.ts');
  const code = stripTypeScriptTypes(readFileSync(file, 'utf8'));
  return (await import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'))).default;
}
const requirements = await load('requirements-derived-checks');
const event = { kind: 'observation', tool: { name: 'Write', success: true, input: { content: 'assert actual == expected' } } };
assert.equal(requirements.reduce({ state: false, event }).effect.kind, 'message');
assert.equal(requirements.reduce({ state: true, event }).effect, undefined);
assert.equal(requirements.reduce({ state: false, event: { ...event, tool: { ...event.tool, success: false } } }).effect, undefined);
const triage = await load('scope-triage-on-failing-tests');
const edit = triage.reduce({ state: triage.initialState, event: { kind: 'observation', tool: { name: 'Edit', success: true } } });
assert.equal(edit.effect, undefined);
const failed = { kind: 'observation', tool: { name: 'Bash', success: true, returncode: 0, view: '10 passed, 2 failed' } };
const next = triage.reduce({ state: edit.state, event: failed });
assert.equal(next.effect?.kind, 'message');
assert.equal(triage.reduce({ state: next.state, event: failed }).effect, undefined);
console.log(JSON.stringify({ typescriptFilesParsed: checked, zcodeBehaviorChecks: 6, passed: true }));
