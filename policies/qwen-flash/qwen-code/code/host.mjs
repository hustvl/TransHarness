import vm from 'node:vm';
import fs from 'node:fs';
import {gate} from './gate.mjs';

const api = fs.readFileSync(new URL('./api.mjs', import.meta.url), 'utf8').replaceAll('export class ', 'class ');
export const SLOTS = ['agent_loop', 'observation', 'tools', 'completion'];
const phases = {agent_loop: ['session_start', 'before_query'], observation: ['after_action'],
  tools: ['before_action'], completion: ['before_stop']};
const stable = value => value && typeof value === 'object'
  ? (Array.isArray(value) ? value.map(stable) : Object.fromEntries(Object.keys(value).sort().map(k => [k, stable(value[k])]))) : value;

export class Host {
  constructor(source, expected = null, timeout = 100) {
    this.timeout = timeout;
    this.context = vm.createContext(Object.create(null), {
      codeGeneration: {strings: false, wasm: false}, microtaskMode: 'afterEvaluate',
    });
    const transformed = gate(source);
    this.run(`"use strict";
      const __allowed = new Set(['Object','Array','String','Number','Boolean','RegExp','JSON','Math',
        'Set','Map','Error','TypeError','RangeError','SyntaxError','Infinity','NaN','undefined','parseInt','parseFloat',
        'isFinite','isNaN','encodeURI','decodeURI','encodeURIComponent','decodeURIComponent']);
      const __global = globalThis;
      const __Object = Object, __JSON = JSON, __Number = Number, __Error = Error;
      for (const key of Reflect.ownKeys(__global)) if (!String(key).startsWith('__') && !__allowed.has(key) &&
        Object.getOwnPropertyDescriptor(__global,key).configurable) delete __global[key];
      delete Math.random;
      const __seen = new Set();
      function __lock(x) {
        if (!x || (typeof x !== 'object' && typeof x !== 'function') || __seen.has(x)) return;
        __seen.add(x);
        for (const descriptor of __Object.values(__Object.getOwnPropertyDescriptors(x))) if ('value' in descriptor) __lock(descriptor.value);
        __Object.freeze(x);
      }
      [Object,Array,String,Number,Boolean,RegExp,JSON,Math,Set,Map,Error,TypeError,RangeError,SyntaxError].forEach(__lock);
      for (const key of __allowed) {
        const descriptor = __Object.getOwnPropertyDescriptor(__global, key);
        if (descriptor?.configurable) __Object.defineProperty(__global, key, {...descriptor, writable:false, configurable:false});
      }
      function __index(i) { if (!__Number.isSafeInteger(i) || i < 0) throw new __Error('Non-numeric computed index'); return i; }
    `);
    this.run(`"use strict";
      const [Plugin, Effect] = (() => { const Object = __Object; ${api}; return [Plugin, Effect]; })();
      __lock(Plugin); __lock(Effect);
      // Preserve ES module scope: top-level this is undefined, and candidate
      // declarations never become properties of the VM global object.
      const __candidate = (function() { ${transformed}; return create(); })();
      if (!(__candidate instanceof Plugin)) throw new __Error('create must return Plugin');
      const __identity = [__candidate.name, __candidate.slot, __candidate.intervention];
      function __freeze(x) { if (x && typeof x === 'object' && !__Object.isFrozen(x)) { __Object.values(x).forEach(__freeze); __Object.freeze(x); } return x; }
      let __event, __history = [];
      function __prepare(raw) {
        const packet = __JSON.parse(raw);
        __history.length = packet.prefix;
        for (const record of packet.records) __history.push(__freeze(record));
        packet.event.history = __Object.freeze(__history.slice());
        __event = __freeze(packet.event);
      }
      function __call() {
        const effect = __candidate.onEvent(__event);
        if (__JSON.stringify([__candidate.name,__candidate.slot,__candidate.intervention]) !== __JSON.stringify(__identity))
          throw new __Error('Plugin identity changed');
        if (effect !== null && effect !== undefined && !(effect instanceof Effect)) throw new __Error('Expected Effect or null');
        return __JSON.stringify(effect ?? null);
      }
      __JSON.stringify(__identity);`);
    this.identity = JSON.parse(this.run('__JSON.stringify(__identity)'));
    const [name, slot, intervention] = this.identity;
    if (typeof name !== 'string' || !/^[a-z0-9][a-z0-9-]{0,62}$/.test(name) || !SLOTS.includes(slot) ||
        typeof intervention !== 'string' || !intervention.trim() || intervention.trim().split(/\s+/u).length > 90)
      throw Error('Invalid plugin identity');
    if (expected && JSON.stringify(this.identity) !== JSON.stringify(expected)) throw Error('Declared identity mismatch');
    this.prepareInput = new vm.Script('__prepare(__input)');
    this.callPlugin = new vm.Script('__call()');
    this.history = [];
    this.denied = new Set(); this.stopped = false;
  }
  run(code) { return vm.runInContext(code, this.context, {timeout: this.timeout}); }
  accept(event) {
    // JSON.parse/deep-freeze use captured, frozen VM intrinsics only; no candidate
    // code runs here. Keep trusted input framing outside the untrusted-call
    // deadline so the same 100ms algorithm budget applies at every history size.
    const history = event.history;
    let prefix = 0;
    const limit = Math.min(history.length, this.history.length);
    while (prefix < limit &&
      (history[prefix] === this.history[prefix] ||
       JSON.stringify(history[prefix]) === JSON.stringify(this.history[prefix]))) prefix++;
    this.context.__input = JSON.stringify({event: {...event, history: null}, prefix, records: history.slice(prefix)});
    this.prepareInput.runInContext(this.context);
    this.context.__input = '';
    this.history = history.slice();
    const effect = JSON.parse(this.callPlugin.runInContext(this.context, {timeout: this.timeout}));
    if (effect === null) return null;
    const [plugin, slot, text] = this.identity;
    if (effect.text !== text || effect.kind !== (slot === 'tools' ? 'deny' : 'message') ||
        !phases[slot].includes(event.phase) || (slot === 'observation' && !event.ok))
      throw Error('Effect violates slot/text contract');
    if (slot === 'completion') { if (this.stopped) return null; this.stopped = true; }
    if (slot === 'tools') {
      const key = JSON.stringify(stable([event.tool, event.args]));
      if (this.denied.has(key)) return null;
      this.denied.add(key);
    }
    return {plugin, slot, phase: event.phase, modelStep: event.modelStep, toolStep: event.toolStep, text};
  }
}

// Manifest: {plugins:[{path,name,slot,intervention}], evolution?:true}.
// Paths resolve relative to the manifest; bundle construction belongs to phase three/four.
export function loadHosts(manifestPath, timeout = 100) {
  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  const slots = new Set(), names = new Set();
  return manifest.plugins.map(p => {
    if (names.has(p.name) || (manifest.evolution && slots.has(p.slot))) throw Error('Duplicate plugin/slot');
    names.add(p.name); slots.add(p.slot);
    return new Host(fs.readFileSync(new URL(p.path, `file://${manifestPath}`), 'utf8'), [p.name,p.slot,p.intervention], timeout);
  });
}
