// A text_fixed reviewer may change only the intervention string literal.
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
const [zcode, before, after, oldText, newText] = process.argv.slice(2);
const require = createRequire(resolve(zcode, 'package.json'));
const ts = require('typescript');
async function skeleton(path, textPath) {
  const source = await readFile(path, 'utf8');
  const text = (await readFile(textPath, 'utf8')).trim();
  const ast = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
  const spans = [];
  function visit(node) {
    if ((ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) && node.text === text) {
      spans.push([node.getStart(ast), node.end]);
    }
    ts.forEachChild(node, visit);
  }
  visit(ast);
  let result = source;
  for (const [from, to] of spans.reverse()) result = result.slice(0, from) + '__INTERVENTION__' + result.slice(to);
  return { source: result, n: spans.length };
}
const a = await skeleton(before, oldText), b = await skeleton(after, newText);
if (!a.n || a.n !== b.n || a.source !== b.source) throw Error('text_fixed changed more than the intervention literal');
