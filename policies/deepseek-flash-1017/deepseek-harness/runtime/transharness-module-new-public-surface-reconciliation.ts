// TransHarness measurement layer, fixed and not written by candidates.
//
// Materialization copies this file once per variant of a bundle as
// `transharness-module-<variant>.ts`, next to the candidate source
// `transharness-policy-<variant>.ts`, replacing the two placeholders below; the DSH overlay loads this file, and
// this file hands the candidate a context whose listeners, agent steering, and
// tool registrations are observed.  Every time the candidate's code changes
// what DSH would otherwise do (a waterfall decision that differs from what
// `next()` returned), calls `agent.inject` / `agent.steer`, or has its own tool
// executed, one JSON line is appended to the activation log.  The candidate
// cannot write that log itself (the gate bans file and process access in its
// source), so the count is evidence of its effect whatever form the effect
// takes.
import type { Context } from '@deepseek-ai/cordis'
import { appendFileSync } from 'node:fs'
import * as variant from './transharness-policy-new-public-surface-reconciliation.ts'

const SLOT = 'observation'
const VARIANT = 'new-public-surface-reconciliation'
const DEFAULT_LOG = '/logs/agent/transharness-module-activations.jsonl'

export const name = 'transharness-module-new-public-surface-reconciliation'
export const inject: unknown = (variant as { inject?: unknown }).inject ?? []

type Listener = (...args: unknown[]) => unknown

function record(hook: string, effect: string, at: unknown): void {
  const log = process.env['TRANSHARNESS_ACTIVATION_LOG'] ?? DEFAULT_LOG
  appendFileSync(log, JSON.stringify({ slot: SLOT, variant: VARIANT, hook, effect, at }) + '\n')
}

function same(a: unknown, b: unknown): boolean {
  return a === b || JSON.stringify(a) === JSON.stringify(b)
}

function bindAll<T extends object>(target: T, override: (key: PropertyKey) => unknown): T {
  return new Proxy(target, {
    get(object, key) {
      const replaced = override(key)
      if (replaced !== undefined) return replaced
      const value: unknown = Reflect.get(object, key, object)
      return typeof value === 'function' ? (value as Listener).bind(object) : value
    },
  })
}

function observedAgent(agent: object, hook: string, at: unknown): object {
  return bindAll(agent, key => {
    if (key !== 'inject' && key !== 'steer') return undefined
    const original = Reflect.get(agent, key, agent) as Listener
    return (message: unknown) => {
      record(hook, key, at)
      return original.call(agent, message)
    }
  })
}

function withAgent(payload: unknown, hook: string, at: unknown): unknown {
  if (typeof payload !== 'object' || payload === null) return payload
  const agent: unknown = Reflect.get(payload, 'agent')
  if (typeof agent !== 'object' || agent === null) return payload
  return { ...payload, agent: observedAgent(agent, hook, at) }
}

function field(value: unknown, key: string): unknown {
  return typeof value === 'object' && value !== null ? Reflect.get(value, key) : undefined
}

// Waterfall hooks: the last argument is `next`.  A decision that differs from
// what `next()` returned (or a listener that never called it) is an effect.
const WATERFALL_AT: Record<string, (args: unknown[]) => unknown> = {
  'agent/pre-step': args => field(args[0], 'step'),
  'tools/pre-execute': args => field(args[0], 'callId'),
  'tools/post-execute': args => field(args[0], 'callId'),
}
const EMIT_AT: Record<string, (args: unknown[]) => unknown> = {
  'agent/session-start': () => 'start',
  'agent/turn-stopping': args => field(args[0], 'turn'),
}

// Listeners keep DSH's `this` (the scoped runtime), so they are wrapped as
// ordinary functions rather than arrows.
function observedListener(hook: string, listener: Listener): Listener {
  const waterfallAt = WATERFALL_AT[hook]
  if (waterfallAt !== undefined) {
    return async function (this: unknown, ...args: unknown[]) {
      const at = waterfallAt(args)
      const next = args[args.length - 1] as () => Promise<unknown>
      let called = false
      let downstream: unknown
      const passed = [...args.slice(0, -1), async () => {
        called = true
        downstream = await next()
        return downstream
      }]
      if (hook === 'agent/pre-step') passed[0] = withAgent(passed[0], hook, at)
      const decision = await listener.apply(this, passed)
      if (!called || !same(decision, downstream)) record(hook, 'decision', at)
      return decision
    }
  }
  const emitAt = EMIT_AT[hook]
  if (emitAt !== undefined) {
    return function (this: unknown, ...args: unknown[]) {
      return listener.apply(this, [withAgent(args[0], hook, emitAt(args)), ...args.slice(1)])
    }
  }
  return listener
}

function observedTools(tools: object): object {
  return bindAll(tools, key => {
    if (key !== 'register') return undefined
    const register = Reflect.get(tools, 'register', tools) as Listener
    return (definition: unknown) => {
      const execute = field(definition, 'execute') as Listener
      return register.call(tools, {
        ...(definition as object),
        execute(this: unknown, ...args: unknown[]) {
          record('tool', 'execute', field(args[1], 'callId'))
          return execute.apply(this, args)
        },
      })
    }
  })
}

export function apply(ctx: Context): void {
  const observed = bindAll(ctx, key => {
    if (key === 'on') {
      return (hook: string, listener: Listener, ...rest: unknown[]) =>
        (Reflect.get(ctx, 'on', ctx) as Listener).call(ctx, hook, observedListener(hook, listener), ...rest)
    }
    if (key === 'tools') {
      const tools: unknown = Reflect.get(ctx, 'tools', ctx)
      return typeof tools === 'object' && tools !== null ? observedTools(tools) : undefined
    }
    return undefined
  })
  variant.apply(observed)
}
