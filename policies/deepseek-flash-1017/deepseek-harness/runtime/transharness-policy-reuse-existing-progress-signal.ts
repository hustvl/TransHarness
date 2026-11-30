import type { Context } from '@deepseek-ai/cordis'
import type {} from '@deepseek-ai/dsh-agent'
import type { PreStepDecision } from '@deepseek-ai/dsh-agent'
import type { PostToolDecision, ToolExecution, ToolExecutionResult } from '@deepseek-ai/dsh-tools'
import { createUserMessage } from '@deepseek-ai/dsh-llm'

const INTERVENTION = "Before adding a guard, check whether the code already tracks whether this operation is in progress in state that other code consumes. If so, also drive that existing state: set it before the guarded work, clear it on every exit path, and make it reflect the guard. Keep any local guard you still need."

export function apply(ctx: Context): void {
    let hasEdited = false
    let hasInjected = false

    // Recorder only: note the first successful source modification in this run.
    ctx.on(
        'tools/post-execute',
        async (
            exec: ToolExecution,
            result: Readonly<ToolExecutionResult>,
            next: () => Promise<PostToolDecision>,
        ): Promise<PostToolDecision> => {
            const decision = await next()
            if (!result.isError && (exec.name === 'edit' || exec.name === 'write')) {
                hasEdited = true
            }
            return decision
        },
    )

    // Once the run has begun modifying code, surface the working rule before the
    // next model step.
    ctx.on('agent/pre-step', async (_payload, next): Promise<PreStepDecision> => {
        const decision = await next()
        if (decision.kind === 'reject' || hasInjected || !hasEdited) return decision
        hasInjected = true
        const message = createUserMessage({
            content: [{ type: 'text', text: INTERVENTION }],
            source: { kind: 'plugin', plugin: 'reuse-existing-progress-signal' },
        })
        return { ...decision, messages: [...decision.messages, message] }
    })
}
