import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {pathToFileURL, fileURLToPath} from 'node:url';
import crypto from 'node:crypto';

export const runtimeRoot = process.env.QWENCODE_RUNTIME || path.join(os.homedir(), 'projects/qwencode-runtime/0.26.5');
const bundledParser = new URL('./vendor/acorn.mjs', import.meta.url);
const parserPath = fs.existsSync(bundledParser) ? fileURLToPath(bundledParser) : path.join(runtimeRoot, 'acorn/package/dist/acorn.mjs');
const manifest = JSON.parse(fs.readFileSync(path.join(runtimeRoot, 'manifest.json'), 'utf8'));
const expected = manifest.files['acorn/package/dist/acorn.mjs'];
if (!expected || crypto.createHash('sha256').update(fs.readFileSync(parserPath)).digest('hex') !== expected)
  throw Error('Vendored acorn integrity mismatch');
const {parse} = await import(pathToFileURL(parserPath));
const forbidden = new Set(['require', 'eval', 'Function', 'globalThis', 'process', 'Reflect', 'Proxy',
  'Date', 'setTimeout', 'setInterval', 'setImmediate', 'queueMicrotask', 'fetch', 'WebAssembly',
  'Buffer', 'Atomics', 'SharedArrayBuffer', 'Promise', 'WeakRef', 'FinalizationRegistry', 'stack',
  'constructor', 'prototype', '__proto__', '__defineGetter__', '__defineSetter__',
  '__lookupGetter__', '__lookupSetter__', 'random', 'getOwnPropertyNames', 'getOwnPropertySymbols',
  'getOwnPropertyDescriptor', 'getOwnPropertyDescriptors', 'getPrototypeOf', 'setPrototypeOf']);
const nodes = new Set(('Program ImportDeclaration ImportSpecifier Identifier Literal VariableDeclaration VariableDeclarator ' +
  'ClassDeclaration ClassBody MethodDefinition FunctionExpression FunctionDeclaration BlockStatement ExpressionStatement ' +
  'ReturnStatement EmptyStatement IfStatement ForStatement ForOfStatement WhileStatement DoWhileStatement BreakStatement ' +
  'ContinueStatement SwitchStatement SwitchCase ThrowStatement TryStatement CatchClause ' +
  'ThisExpression Super MemberExpression CallExpression NewExpression AssignmentExpression UpdateExpression ' +
  'BinaryExpression LogicalExpression UnaryExpression ConditionalExpression ArrayExpression ObjectExpression Property ' +
  'TemplateLiteral TemplateElement SequenceExpression ArrowFunctionExpression ExportNamedDeclaration ' +
  'SpreadElement RestElement AssignmentPattern ObjectPattern ArrayPattern ChainExpression').split(' '));

export function gate(source) {
  const ast = parse(source, {ecmaVersion: 2022, sourceType: 'module'});
  const edits = [];
  let imports = 0, exports = 0;
  function walk(n, parent) {
    if (!n || typeof n !== 'object') return;
    if (n.type) {
      if (!nodes.has(n.type)) throw Error(`AST node forbidden: ${n.type}`);
      if (n.async || n.generator) throw Error('Async/generator code forbidden');
      if (n.type === 'Identifier' && (forbidden.has(n.name) || n.name.startsWith('__')) &&
          !(n.name === 'constructor' && parent?.type === 'MethodDefinition' && parent.kind === 'constructor'))
        throw Error(`Identifier forbidden: ${n.name}`);
      if (n.type === 'ImportDeclaration') {
        imports++;
        if (n.source.value !== 'qwen-evo/api' || !n.specifiers.length || n.specifiers.some(s =>
          s.type !== 'ImportSpecifier' || !['Plugin', 'Effect'].includes(s.imported.name) || s.local.name !== s.imported.name))
          throw Error('Only named Plugin/Effect imports from qwen-evo/api permitted');
      }
      if (n.type === 'ExportNamedDeclaration') {
        exports++;
        if (n.source || n.specifiers.length || n.declaration?.type !== 'FunctionDeclaration' ||
            n.declaration.id.name !== 'create' || n.declaration.params.length)
          throw Error('Only export function create() permitted');
      }
      if (n.type === 'MemberExpression' || n.type === 'Property' || n.type === 'MethodDefinition') {
        const key = n.property || n.key;
        if ((key.type === 'Literal' && forbidden.has(String(key.value))) ||
            (!n.computed && key.type === 'Identifier' && forbidden.has(key.name) && n.kind !== 'constructor'))
          throw Error('Forbidden property');
        if (n.kind === 'get' || n.kind === 'set') throw Error('Accessors forbidden');
        // Dynamic keys could synthesize forbidden names. Computed access is
        // restricted to literal keys and numeric iteration indices; i+1 etc.
        // must first be assigned to a for-loop index. No string-key heuristic.
        if (n.computed && key.type !== 'Literal' &&
            !(key.type === 'Identifier' && numericIndices.has(key.name)))
          throw Error('Computed keys must be literal or numeric loop indices');
        if (n.computed && key.type !== 'Literal') {
          edits.push({start: key.start, end: key.end, text: `__index(${source.slice(key.start,key.end)})`});
        }
      }
    }
    for (const [k, value] of Object.entries(n)) {
      if (['start', 'end', 'type'].includes(k)) continue;
      if (Array.isArray(value)) value.forEach(x => walk(x, n));
      else if (value && typeof value === 'object') walk(value, n);
    }
  }
  const numericIndices = new Set();
  function indices(n) {
    if (!n || typeof n !== 'object') return;
    if (n.type === 'ForStatement' && n.init?.type === 'VariableDeclaration') {
      for (const d of n.init.declarations) if (d.id.type === 'Identifier' && d.init?.type === 'Literal' &&
        typeof d.init.value === 'number' && n.update?.type === 'UpdateExpression' && n.update.argument.name === d.id.name)
        numericIndices.add(d.id.name);
    }
    for (const v of Object.values(n)) if (Array.isArray(v)) v.forEach(indices); else if (v && typeof v === 'object') indices(v);
  }
  indices(ast);
  walk(ast, null);
  if (imports !== 1 || exports !== 1) throw Error('Exactly one API import and one create export required');
  // This is syntax transformation, using parser ranges, never textual substitution of candidate code.
  let transformed = source;
  for (const n of ast.body) {
    if (n.type === 'ImportDeclaration') edits.push({start:n.start,end:n.end,text:''});
    else if (n.type === 'ExportNamedDeclaration') edits.push({start:n.start,end:n.declaration.start,text:''});
  }
  for (const e of edits.sort((a,b) => b.start-a.start)) transformed = transformed.slice(0,e.start)+e.text+transformed.slice(e.end);
  return transformed;
}
