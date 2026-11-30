import type { Context } from '@deepseek-ai/cordis'
import type { PostToolDecision, ToolExecution, ToolExecutionResult } from '@deepseek-ai/dsh-tools'
import { createUserMessage } from '@deepseek-ai/dsh-llm'

const CANDIDATE = 'rewrite-new-interface-shape'
const TEXT = 'You replaced a whole file. When the request introduces a new interface or stored value, derive its shape from the request and the code that will read it, not from the layout of older code it replaces. Keep behavior the request does not mention, and re-check what the rewrite removed.'

function filePathOf(args: unknown): string | undefined {
	if (typeof args !== 'object' || args === null) return undefined
	const entry = Object.entries(args).find(([key]) => key === 'file_path')
	return entry && typeof entry[1] === 'string' ? entry[1] : undefined
}

function message() {
	return createUserMessage({
		content: [{ type: 'text', text: TEXT }],
		source: { kind: 'plugin', plugin: CANDIDATE },
	})
}

export function apply(ctx: Context): void {
	const readPaths = new Set<string>()
	let reminded = false

	ctx.on('tools/post-execute', async (exec: ToolExecution, result: Readonly<ToolExecutionResult>, next: () => Promise<PostToolDecision>): Promise<PostToolDecision> => {
		const decision = await next()
		if (result.isError || decision.kind === 'block') return decision

		const path = filePathOf(exec.arguments)
		if (!path) return decision

		if (exec.name === 'read') {
			readPaths.add(path)
			return decision
		}

		if (exec.name === 'write' && !reminded && readPaths.has(path)) {
			reminded = true
			return {
				...decision,
				additionalContexts: [...(decision.additionalContexts ?? []), message()],
			}
		}

		return decision
	})
}
