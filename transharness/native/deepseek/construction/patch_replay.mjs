// Replay archived tool steps through compiled DSH patch plugins, each loaded
// by the fixed measurement layer exactly as DSH loads it.
//
// usage: node patch_replay.mjs <runs.json> <transharness-module-<variant>.js>...
// runs.json: [{steps: [{tool, args, obs, ok, model_step?}]}].  The plugins are
// loaded in the order given, as the overlay loads a bundle's variants, so
// listeners on one extension point form one chain.  Each run gets fresh
// copies of the compiled modules and a fresh context, and the hooks fire in
// DSH's order: `agent/session-start`; then, per model step (consecutive tool
// steps sharing `model_step`), `agent/pre-step`, and per tool call
// `tools/pre-execute` and `tools/post-execute`; at the end
// `agent/turn-stopping`, once more if a plugin steered, as when the agent
// stops again right away.  Payloads are what DSH delivers (parsed arguments,
// result text blocks, isError).
//
// Each waterfall ends in a downstream listener standing for the rest of DSH's
// chain, which returns a decision of its own: pre-step enters with the inbox
// message plus one of its own; pre-execute allows; post-execute agrees with
// the recorded outcome (an accept that replaces content after a successful
// call, a block after a failed one, each with one context message; a step
// marked `downstream: 'accept'` gets DSH's own default after a failed call, an
// accept that keeps the error text).  So a plugin that does not call `next()`
// or does not keep the decision it got shows up, while a plugin that skips
// blocked steps still sees every step that ran.  Every listener is judged
// against what its own `next()` returned, so each effect, broken chain, or
// changed decision is attributed to the plugin (`variant`) that caused it.
// A denied call gets DSH's denial result through post-execute, then the agent
// repeats the identical call, which must go through, and the run continues
// with the recorded result.
//
// Prints, per run: the events and tools each plugin registered, every effect
// (`variant`, `phase`, step `at`, `via`, source, text), the measurement
// layers' records tagged with the same phase and step, where a plugin did not
// call `next()`, where it changed a decision in a way no slot may, where a
// repeated call was denied, and an error if one threw.  For pre-step, `at` is
// the first tool step of the model step it precedes.
import { copyFileSync, existsSync, mkdtempSync, readdirSync, readFileSync } from 'node:fs'
import { basename, dirname, join } from 'node:path'
import { pathToFileURL } from 'node:url'

const [runsPath, ...pluginPaths] = process.argv.slice(2)
const runs = JSON.parse(readFileSync(runsPath, 'utf8'))
const variantOf = path => basename(path).replace(/^transharness-module-/, '').replace(/\.js$/, '')

const textOf = blocks => (blocks ?? []).map(block => (block.type === 'text' ? block.text : '')).join('\n')
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)
const message = (text, plugin) => ({ role: 'user', content: [{ type: 'text', text }], source: { kind: 'plugin', plugin } })

const downstreamContext = message('downstream context', 'downstream')
const postDownstream = (step, ok, accept) => (ok
  ? { kind: 'accept', content: [{ type: 'text', text: `downstream content ${step}` }], additionalContexts: [downstreamContext] }
  : accept
  ? { kind: 'accept', additionalContexts: [downstreamContext] }
  : { kind: 'block', feedback: [{ type: 'text', text: `downstream feedback ${step}` }], additionalContexts: [downstreamContext] })

// What one listener changed relative to the decision its `next()` returned:
// the effects it added, or `changed` when it altered the decision otherwise.
const diffs = {
  'agent/pre-step': (decision, down) => {
    if (same(decision, down)) return { effects: [] }
    const entered = decision.kind === 'enter' ? decision.messages ?? [] : []
    const kept = down.kind === 'enter' ? down.messages ?? [] : null
    if (kept === null || decision.kind !== 'enter' || decision.startsRequestSeries !== down.startsRequestSeries
        || !same(entered.slice(0, kept.length), kept)) return { changed: true, effects: [] }
    return { effects: entered.slice(kept.length).map(m => ({ via: 'pre-step', source: m.source, text: textOf(m.content) })) }
  },
  'tools/pre-execute': (decision, down) => {
    if (same(decision, down)) return { effects: [] }
    if (decision.kind === 'deny' && down.kind === 'allow') {
      return { effects: [{ via: 'deny', text: String(decision.reason ?? '') }] }
    }
    return { changed: true, effects: [] }
  },
  'tools/post-execute': (decision, down, ok) => {
    const contexts = decision.additionalContexts ?? []
    const kept = down.additionalContexts ?? []
    if (decision.kind !== down.kind || decision.value !== down.value || !same(contexts.slice(0, kept.length), kept)) {
      return { changed: true, effects: [] }
    }
    const effects = []
    if (!same(decision.content, down.content)) effects.push({ ok, via: 'content', text: textOf(decision.content) })
    if (!same(decision.feedback, down.feedback)) effects.push({ ok, via: 'feedback', text: textOf(decision.feedback) })
    for (const m of contexts.slice(kept.length)) {
      effects.push({ ok, via: 'additionalContexts', source: m.source, text: textOf(m.content) })
    }
    return { effects }
  },
}

const out = []
for (const run of runs) {
  const record = { events: {}, registered: [], effects: [], activations: [], truncated: [], changed: [],
                   denied_again: [], error: null }
  try {
    // Fresh module instances: copy every compiled measurement layer and candidate.
    const runDir = mkdtempSync(join(dirname(pluginPaths[0]), 'run-'))
    for (const dir of new Set(pluginPaths.map(dirname))) {
      for (const name of readdirSync(dir)) {
        if (name.endsWith('.js')) copyFileSync(join(dir, name), join(runDir, name))
      }
    }
    const log = join(runDir, 'activations.jsonl')
    process.env.TRANSHARNESS_ACTIVATION_LOG = log
    let logged = 0
    let phase = 'apply'
    let at = null
    const drain = () => {
      if (!existsSync(log)) return
      const lines = readFileSync(log, 'utf8').split('\n').filter(Boolean)
      for (const line of lines.slice(logged)) {
        const row = JSON.parse(line)
        record.activations.push({ variant: row.variant, phase, at, hook: row.hook, effect: row.effect })
      }
      logged = lines.length
    }
    const effect = (variant, fields) => record.effects.push({ variant, phase, at, ...fields })
    // Each plugin steers and injects through its own view of the agent.
    const agents = new Map()
    const agentOf = variant => {
      if (!agents.has(variant)) {
        agents.set(variant, {
          steer: m => effect(variant, { via: 'steer', source: m.source, text: textOf(m.content) }),
          inject: m => effect(variant, { via: 'inject', source: m.source, text: textOf(m.content) }),
        })
      }
      return agents.get(variant)
    }

    const listeners = new Map()
    for (const path of pluginPaths) {
      const variant = variantOf(path)
      record.events[variant] = []
      const ctx = {
        on(name, listener) {
          if (!listeners.has(name)) listeners.set(name, [])
          listeners.get(name).push({ variant, listener, ctx })
          if (!record.events[variant].includes(name)) record.events[variant].push(name)
          return () => {}
        },
        tools: {
          register(definition) {
            record.registered.push({ variant, name: definition?.name,
                                     render: typeof definition?.output?.render === 'function' })
            return () => {}
          },
        },
      }
      const module = await import(pathToFileURL(join(runDir, basename(path))).href)
      module.apply(ctx)
    }
    const hook = name => listeners.get(name) ?? []
    const signal = new AbortController().signal
    // The payload each listener receives, with its plugin's agent.
    const withAgent = (payload, variant) => ({ ...payload, agent: agentOf(variant) })

    // Run one waterfall ending in `downstream`, judging each listener against its own next().
    const waterfall = async (name, args, downstream, ok) => {
      const chain = listeners.get(name) ?? []
      const link = async i => {
        if (i === chain.length) return downstream
        const { variant, listener, ctx } = chain[i]
        let down
        let called = false
        const passed = name === 'agent/pre-step' ? [withAgent(args[0], variant), ...args.slice(1)]
          : [{ ...args[0], agent: agentOf(variant) }, ...args.slice(1)]
        const decision = await listener.call(ctx, ...passed, async () => {
          called = true
          down = await link(i + 1)
          return down
        })
        if (!called) {
          record.truncated.push({ variant, phase, at })
          return decision
        }
        const judged = diffs[name](decision, down, ok)
        if (judged.changed) record.changed.push({ variant, phase, at })
        for (const e of judged.effects) effect(variant, e)
        return decision
      }
      const decision = await link(0)
      drain()
      return decision
    }
    const emit = async (name, payload) => {
      for (const { variant, listener, ctx } of hook(name)) await listener.call(ctx, withAgent(payload, variant))
      drain()
    }

    phase = 'start'
    at = 'start'
    await emit('agent/session-start', { source: 'startup' })

    const postExecute = async (exec, step, ok, text, accept = false) => {
      phase = 'post-execute'
      at = step
      const content = [{ type: 'text', text }]
      const result = ok ? { isError: false, value: null, content } : { isError: true, error: { message: text }, content }
      await waterfall('tools/post-execute', [exec, result], postDownstream(step, ok, accept), ok)
    }

    const steps = run.steps
    for (let first = 0; first < steps.length;) {
      let last = first
      while (last + 1 < steps.length && steps[last + 1].model_step !== undefined
             && steps[last + 1].model_step === steps[first].model_step) last += 1
      phase = 'pre-step'
      at = first
      const inbox = [message(`inbox ${first}`, 'inbox')]
      await waterfall('agent/pre-step', [{ messages: inbox, turn: 1, step: steps[first].model_step ?? first, signal }],
                      { kind: 'enter', messages: [...inbox, message('downstream step message', 'downstream')] })

      for (let step = first; step <= last; step += 1) {
        const s = steps[step]
        const exec = { callId: `call-${step}`, name: s.tool, arguments: s.args, signal }
        phase = 'pre-execute'
        at = step
        const gate = await waterfall('tools/pre-execute', [exec], { kind: 'allow' })
        if (gate.kind === 'deny') {
          await postExecute(exec, step, false, `Error: ${gate.reason}`)
          phase = 'pre-execute-again'
          at = step
          const again = await waterfall('tools/pre-execute', [{ ...exec, callId: `call-${step}-again` }], { kind: 'allow' })
          if (again.kind !== 'allow') record.denied_again.push(step)
        }
        await postExecute(exec, step, s.ok, s.obs, s.downstream === 'accept')
      }
      first = last + 1
    }

    phase = 'stop'
    at = 'stop'
    await emit('agent/turn-stopping', { turn: 1, signal })
    if (record.effects.some(e => e.phase === 'stop' && e.via === 'steer')) {
      phase = 'restop'
      at = 'restop'
      await emit('agent/turn-stopping', { turn: 1, signal })
    }
  } catch (error) {
    record.error = String(error?.stack ?? error)
  }
  out.push(record)
}
process.stdout.write(JSON.stringify(out))
