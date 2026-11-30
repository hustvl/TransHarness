import type { Context } from '@deepseek-ai/cordis'
import type {} from '@deepseek-ai/dsh-agent'
import { createUserMessage } from '@deepseek-ai/dsh-llm'

export function apply(ctx: Context): void {
  const message = createUserMessage({
    content: [
      {
        type: 'text',
        text: 'The task statement is the specification. Its explicit required behaviors and exact messages override existing tests and the observed behavior of other implementations; never reinterpret a stated failure case as a success. Before finalizing, check each requirement against the change and note any stale expectation.',
      },
    ],
    source: { kind: 'plugin', plugin: 'spec-authority' },
  })

  ctx.on('agent/session-start', ({ agent, source }) => {
    if (source !== 'startup') return
    agent.inject(message)
  })
}
