import type { Context } from '@deepseek-ai/cordis'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import type { PostToolDecision, ToolExecution, ToolExecutionResult } from '@deepseek-ai/dsh-tools'

const VARIANT = 'test-failure-recheck'
const INTERVENTION =
    'A failing test asserted a value. Do not accept the observed value just because you can explain how the code produced it. Re-read the requirement\'s expected result: if it supports the asserted value, fix the implementation; otherwise change the test.'

function resultText(result: Readonly<ToolExecutionResult>): string {
    return result.content.map((block) => (block.type === 'text' ? block.text : '')).join('\n')
}

function basename(path: string): string {
    const parts = path.replace(/\\/g, '/').split('/')
    return parts[parts.length - 1] ?? ''
}

function isTestPath(path: string): boolean {
    const parts = path.replace(/\\/g, '/').split('/')
    const base = parts[parts.length - 1] ?? ''
    if (
        parts.some(
            (part) => part === 'test' || part === 'tests' || part === '__tests__' || part === 'spec' || part === 'specs',
        )
    ) {
        return true
    }
    return (
        /\.(test|spec)\.[^/]+$/i.test(base) ||
        /(^|[._-])test[._-][^/]+$/i.test(base) ||
        /(^|[._-])spec[._-][^/]+$/i.test(base) ||
        /^test[._-][^/]+$/i.test(base) ||
        /(Test|Tests|Spec|Specs)\.[^/]+$/.test(base)
    )
}

function isTestCommand(command: string): boolean {
    if (
        /\b(jest|vitest|mocha|jasmine|karma|pytest|py\.test|unittest|tox|nox|nosetests|ctest|rspec|phpunit|pest|npm\s+(run\s+)?test|yarn\s+(run\s+)?test|pnpm\s+(run\s+)?test|bun\s+test|npx\s+(jest|vitest|mocha)|yarn\s+jest|make\s+test)\b/i.test(
            command,
        )
    ) {
        return true
    }
    if (
        /\b(go\s+test|cargo\s+(test|nextest)|dotnet\s+test|swift\s+test|mix\s+test|flutter\s+test|node\s+--test|deno\s+test|mvn\b|gradlew?\b|rake\s+test)\b/i.test(
            command,
        )
    ) {
        return true
    }
    return isTestPath(command)
}

function looksLikeTestFailure(text: string): boolean {
    return (
        /(^|\n)\s*(FAIL|FAILED)\b/.test(text) ||
        /✕/.test(text) ||
        /\b\d+\s+(failed|failing)\b/i.test(text) ||
        /\bTests?:\s*\d+\s+failed/i.test(text) ||
        /\bAssertionError\b/.test(text) ||
        /\bpanic:\s/.test(text)
    )
}

function mentionsFailingEditedTest(text: string, edited: string[]): boolean {
    const lines = text.split('\n')
    for (const name of edited) {
        if (name.length === 0) continue
        for (const line of lines) {
            if (!line.includes(name)) continue
            if (
                /\b(FAIL|FAILED|failed|failing|Error|AssertionError|panic)\b/.test(line) ||
                /✕|×/.test(line) ||
                /:\d+(:\d+)?\b/.test(line) ||
                /\bat\s/.test(line)
            ) {
                return true
            }
        }
    }
    return false
}

export function apply(ctx: Context): void {
    const editedTestFiles: string[] = []
    let messageSent = false

    ctx.on(
        'tools/post-execute',
        async (
            exec: ToolExecution,
            result: Readonly<ToolExecutionResult>,
            next: () => Promise<PostToolDecision>,
        ): Promise<PostToolDecision> => {
            const decision = await next()

            if (result.isError) {
                return decision
            }

            const args = exec.arguments
            if (typeof args !== 'object' || args === null) {
                return decision
            }

            if (
                (exec.name === 'write' || exec.name === 'edit') &&
                'file_path' in args &&
                typeof args.file_path === 'string' &&
                isTestPath(args.file_path)
            ) {
                const name = basename(args.file_path)
                if (!editedTestFiles.includes(name)) editedTestFiles.push(name)
                messageSent = false
                return decision
            }

            if (exec.name === 'bash' && 'command' in args && typeof args.command === 'string') {
                const text = resultText(result)
                if (
                    !messageSent &&
                    isTestCommand(args.command) &&
                    looksLikeTestFailure(text) &&
                    mentionsFailingEditedTest(text, editedTestFiles)
                ) {
                    messageSent = true
                    const message = createUserMessage({
                        content: [{ type: 'text', text: INTERVENTION }],
                        source: { kind: 'plugin', plugin: VARIANT },
                    })
                    if (decision.kind === 'block') {
                        return {
                            kind: 'block',
                            feedback: decision.feedback,
                            additionalContexts: [...(decision.additionalContexts ?? []), message],
                        }
                    }
                    return {
                        ...decision,
                        additionalContexts: [...(decision.additionalContexts ?? []), message],
                    }
                }
            }

            return decision
        },
    )
}
