import type { Context } from '@deepseek-ai/cordis'
import type { PostToolDecision, ToolExecution, ToolExecutionResult } from '@deepseek-ai/dsh-tools'
import { createUserMessage } from '@deepseek-ai/dsh-llm'

const INTERVENTION = "A passing test you wrote only confirms the assumptions you encoded. Before trusting it, compare the new interface with the task's exact wording, the shapes of similar existing interfaces, and the code that actually reads them; a guess baked into both code and test can still be wrong."

const AUTHORED_TEST = /(^|[\/\\])(tests?|specs?|__tests__)([\/\\]|$)|(^|[\/\\])(test|spec|repro|reproduction|check)[^\/\\]*$|[._\-](test|spec)([._\-]|$)/i
const SUCCESS_MARK = /\bpassing\b|\bpassed\b|\bpass\b|\bok\b/i
const FAILURE_MARK = /\bfailing\b|\bfailed\b|\bfailure\b|assertionerror|error:|not ok|✕/i

function readString(value: unknown, key: string): string {
	if (typeof value !== 'object' || value === null) {
		return ''
	}
	for (const [name, field] of Object.entries(value)) {
		if (name === key && typeof field === 'string') {
			return field
		}
	}
	return ''
}

function resultText(result: Readonly<ToolExecutionResult>): string {
	return result.content.map(block => (block.type === 'text' ? block.text : '')).join('\n')
}

function reportsSuccess(text: string): boolean {
	return !FAILURE_MARK.test(text) && SUCCESS_MARK.test(text)
}

function baseName(file: string): string {
	const parts = file.split(/[\\/]/)
	return parts[parts.length - 1] ?? file
}

export function apply(ctx: Context): void {
	const authored = new Set<string>()
	const reminded = new Set<string>()
	let injected = 0

	ctx.on('tools/post-execute', async (exec: ToolExecution, result: Readonly<ToolExecutionResult>, next: () => Promise<PostToolDecision>): Promise<PostToolDecision> => {
		const decision = await next()

		if ((exec.name === 'write' || exec.name === 'edit') && !result.isError) {
			const filePath = readString(exec.arguments, 'file_path')
			if (filePath !== '' && AUTHORED_TEST.test(filePath)) {
				authored.add(filePath)
			}
		}

		let remind = false
		if (exec.name === 'bash' && !result.isError && authored.size > 0 && injected < 2) {
			const command = readString(exec.arguments, 'command')
			if (command !== '' && reportsSuccess(resultText(result))) {
				for (const file of authored) {
					if (reminded.has(file)) {
						continue
					}
					const base = baseName(file)
					if (base !== '' && command.includes(base)) {
						reminded.add(file)
						injected += 1
						remind = true
						break
					}
				}
			}
		}

		if (!remind) {
			return decision
		}

		const message = createUserMessage({
			content: [{ type: 'text', text: INTERVENTION }],
			source: { kind: 'plugin', plugin: 'contract-shape-check' },
		})

		if (decision.kind === 'block') {
			return { kind: 'block', feedback: decision.feedback, additionalContexts: [...(decision.additionalContexts ?? []), message] }
		}
		return { ...decision, additionalContexts: [...(decision.additionalContexts ?? []), message] }
	})
}
