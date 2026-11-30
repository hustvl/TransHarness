import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
const [zcode, ...sources] = process.argv.slice(2);
const require = createRequire(resolve(zcode, 'package.json'));
const ts = require('typescript');
const forbidden = new Set(['process', 'globalThis', 'global', 'fetch', 'require', 'eval', 'Function', 'WebSocket', 'XMLHttpRequest', 'setTimeout', 'setInterval']);
class PolicyViolation extends Error {}

for (const path of sources) {
  const source = ts.createSourceFile(path, readFileSync(path, 'utf8'), ts.ScriptTarget.Latest, true);
  function visit(node) {
    if (ts.isImportDeclaration(node) && (!node.importClause?.isTypeOnly || node.moduleSpecifier.text !== '@zcode/core')) throw new PolicyViolation('only type imports from @zcode/core are allowed');
    if (ts.isExportDeclaration(node) && node.moduleSpecifier) throw new PolicyViolation('reexports are prohibited');
    if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) throw new PolicyViolation('dynamic import is prohibited');
    if (ts.isIdentifier(node) && forbidden.has(node.text)) throw new PolicyViolation(`prohibited global ${node.text}`);
    if (ts.isPropertyAccessExpression(node) && ['constructor', '__proto__', 'prototype'].includes(node.name.text)) throw new PolicyViolation('reflective code access prohibited');
    ts.forEachChild(node, visit);
  }
  try {
    visit(source);
  } catch (error) {
    if (!(error instanceof PolicyViolation)) throw error;
    console.error(`${path}: ${error.message}`);
    process.exit(2);
  }
  console.log(JSON.stringify({ path, gate: 'passed' }));
}
