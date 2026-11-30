import { appendFile, readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { pathToFileURL } from 'node:url';
import { resolve, join } from 'node:path';
const [command, zcode, directory, inputPath, outputPath] = process.argv.slice(2);
const json = async path => JSON.parse(await readFile(path, 'utf8'));
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value && typeof value === 'object') return `{${Object.keys(value).sort().map(k => `${JSON.stringify(k)}:${canonical(value[k])}`).join(',')}}`;
  return JSON.stringify(value);
}

const manifest = await json(join(directory, 'manifest.json'));
const { digest, ...body } = manifest;
if (digest !== hash(canonical(body))) throw Error('Manifest digest mismatch');
for (const [relative, expected] of Object.entries(manifest.runtime)) if (hash(await readFile(resolve(zcode, relative))) !== expected) throw Error(`Runtime drift: ${relative}`);
if (hash(await readFile(resolve(directory, manifest.host.file))) !== manifest.host.sha256) throw Error('Native host hash mismatch');
const host = await import(pathToFileURL(resolve(directory, manifest.host.file)));
const { core } = host.default;
const bundle = core.emptyBundle(manifest.bundle.bundle_id, digest);
bundle.parent = manifest.bundle.parent_bundle;
bundle.changed = manifest.bundle.changed_module ? { slot: manifest.bundle.changed_module, name: manifest.bundle.changed_variant } : null;
for (const row of manifest.sources) {
  for (const [file, expected] of [[row.source, row.sourceSha256], [row.compiled, row.compiledSha256]]) if (hash(await readFile(resolve(directory, file))) !== expected) throw Error(`Candidate hash mismatch: ${file}`);
  const module = await import(pathToFileURL(resolve(directory, row.compiled)));
  const candidate = { ...module.default, sourceSha256: row.sourceSha256 };
  if (candidate.name !== row.name || candidate.slot !== row.slot) throw Error('Candidate identity mismatch');
  bundle.modules[row.slot].push(candidate);
}
core.validateBundle(bundle);
const input = await json(inputPath);
let output;
if (command === 'replay') {
  if (core.EVOLUTION_OBSERVATION_CONTRACT && input.observationContract !== core.EVOLUTION_OBSERVATION_CONTRACT) throw Error('Observation contract differs from native runtime');
  let snapshot; let id = 0;
  const session = new core.EvolutionSession(bundle, { load: async () => snapshot, save: async s => { snapshot = structuredClone(s); }, noticeId: () => `replay-${++id}` });
  const projected = [];
  await session.flush();
  try { for (const event of input.events) {
    if (event.kind === 'step') await session.beforeStep(event.id, event.step);
    else if (event.kind === 'tool_allowed') projected.push({ id: event.id, deny: await session.allowTool(event.id, event.name, event.input) });
    else if (event.kind === 'observation') {
      if (!core.EVOLUTION_OBSERVATION_CONTRACT && bundle.modules.context_mgmt.length && typeof event.protected !== 'boolean') throw Error(`Missing native content-protection evidence: ${event.id}`);
      projected.push({ id: event.id, view: session.observe(event.tool, core.EVOLUTION_OBSERVATION_CONTRACT ? event.protected ?? null : event.protected === true) }); await session.flush();
    }
    else if (event.kind === 'completion') await session.complete(event.id, event.text);
    else throw Error(`Unsupported replay event: ${event.kind}`);
  }
  output = { bundleDigest: digest, projected, evolution: session.inspect(), effectivenessEvaluated: false };
  } catch (error) {
    output = {error:{code:error.code ?? 'REPLAY_ERROR',message:error.message},effectivenessEvaluated:false};
    process.exitCode = 1;
  }
} else if (command === 'run') {
  const { createZCodeApp, startProcessProviderRegistryRuntime } = host.default;
  const env = { ...process.env, ...(input.env ?? {}) };
  const providers = await startProcessProviderRegistryRuntime(env);
  let app; let unsubscribe; let result; let failure;
  const events = [];
  let eventLogTail = Promise.resolve();
  if (input.eventLog) await writeFile(input.eventLog, '', { flag: 'wx' });
  const { createSqliteSessionStore } = host.default;
  const store = await createSqliteSessionStore({ dbPath: input.database ?? join(resolve(outputPath, ".."), "sessions.sqlite") });
  try {
    app = await createZCodeApp({ env, skipUserConfig: true, sessionStore: store, providerRegistry: providers.runtime.registryService, configuredDefaultModelSelection: providers.configuredDefaultModelSelection, evolutionBundle: bundle, ...(input.sessionId ? { sessionId: input.sessionId } : {}), runtimeConfig: { workingDirectory: input.cwd, mode: input.mode ?? 'build', modelStreaming: input.modelStreaming ?? 'on', toolAllowlist: input.tools, ...(input.modelSelection ? { modelSelection: input.modelSelection } : {}) } });
    if (input.resume) await app.resume();
    unsubscribe = app.runtime.subscribeEvents({ onSessionEvent: async event => {
      events.push(event);
      if (input.eventLog) {
        eventLogTail = eventLogTail.then(() => appendFile(input.eventLog, JSON.stringify(event) + '\n'));
        await eventLogTail;
      }
    } });
    result = await app.runtime.executeTurn(input.prompt, undefined, input.timeoutMs ? { abortSignal: AbortSignal.timeout(input.timeoutMs) } : undefined);
  } catch (error) {
    failure = { name: error.name, message: error.message, ...(error.type ? { type: error.type } : {}) };
    process.exitCode = 1;
  } finally {
    unsubscribe?.();
    await eventLogTail;
    const sessionId = app?.sessionId;
    const evolution = sessionId ? (await store.sessionEntries({ sessionID: sessionId, type: 'evolution/runtime' }))[0]?.data : undefined;
    output = { bundleDigest: digest, observationContract: core.EVOLUTION_OBSERVATION_CONTRACT, sessionId, result, failure, events, messages: sessionId ? await store.messages({ sessionID: sessionId }) : [], evolution, effectivenessEvaluated: false };
    await app?.close?.(); store.close(); providers.dispose();
  }
} else throw Error(`Unknown command: ${command}`);
await writeFile(outputPath, JSON.stringify(output, null, 2) + '\n');
console.log(JSON.stringify({ outputPath, bundleDigest: digest, effectivenessEvaluated: false }));
