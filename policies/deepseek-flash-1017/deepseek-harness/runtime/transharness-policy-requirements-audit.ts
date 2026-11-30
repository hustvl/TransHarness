import type { Context } from '@deepseek-ai/cordis'
import type {} from '@deepseek-ai/dsh-agent'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import type { PostToolDecision, ToolExecution, ToolExecutionResult } from '@deepseek-ai/dsh-tools'

const VARIANT = 'requirements-audit'
const TEXT = "Before stopping, re-check the task's required behaviors. For each, find the code that enforces it and test that behavior directly; passing existing tests does not prove a new requirement. Apply the requirement to every entry point it covers, and check the inputs it names, including invalid ones where the requirement applies. Fix only gaps against the stated requirements."

export function apply(ctx: Context): void {
	let edited = false
	let steered = false

	ctx.on('tools/post-execute', async (exec: ToolExecution, result: Readonly<ToolExecutionResult>, next: () => Promise<PostToolDecision>): Promise<PostToolDecision> => {
		if (!result.isError && (exec.name === 'edit' || exec.name === 'write')) {
			edited = true
		}
		return next()
	})

	ctx.on('agent/turn-stopping', ({ agent }) => {
		if (!edited || steered) {
			return
		}
		steered = true
		agent.steer(createUserMessage({
			content: [{ type: 'text', text: TEXT }],
			source: { kind: 'plugin', plugin: VARIANT },
		}))
	})
}
