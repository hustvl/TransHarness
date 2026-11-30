// Use exactly the native CLI's package aliases, externals and Zod identity gate.
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { resolve, join } from 'node:path';
import { writeFile, readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
const [zcode, output] = process.argv.slice(2);
const require = createRequire(join(zcode, 'apps/zcode-cli/package.json'));
const { build } = require('esbuild');
const { resolveBuildAliases, resolveBuildExternal, createZodDedupePlugin, readZodBuildVersion } = await import(pathToFileURL(join(zcode, 'apps/zcode-cli/packages/cli/scripts/build.mjs')));
const result = await build({
  stdin: { contents: `export * as core from ${JSON.stringify(join(zcode, 'apps/zcode-cli/packages/core/dist/evolution/index.js'))};\nexport { createZCodeApp, startProcessProviderRegistryRuntime } from ${JSON.stringify(join(zcode, 'apps/zcode-cli/packages/bootstrap/dist/index.js'))};\nexport { createSqliteSessionStore } from ${JSON.stringify(join(zcode, 'apps/zcode-cli/packages/adapters/dist/storage/index.js'))};`, resolveDir: zcode, sourcefile: 'evolution-host-entry.js' },
  absWorkingDir: zcode, bundle: true, format: 'cjs', platform: 'node', target: 'node22',
  outfile: join(output, 'native-host.cjs'), metafile: true, logLevel: 'warning',
  external: resolveBuildExternal(), alias: resolveBuildAliases(),
  plugins: [createZodDedupePlugin({ expectedV4Version: await readZodBuildVersion() })],
});
const inputs = { 'pnpm-lock.yaml': createHash('sha256').update(await readFile(join(zcode, 'pnpm-lock.yaml'))).digest('hex') };
for (const path of Object.keys(result.metafile.inputs)) {
  if (path.includes('node_modules/') || path === 'evolution-host-entry.js') continue;
  inputs[path] = createHash('sha256').update(await readFile(resolve(zcode, path))).digest('hex');
}
await writeFile(join(output, 'runtime-inputs.json'), JSON.stringify(inputs, null, 2) + '\n');
