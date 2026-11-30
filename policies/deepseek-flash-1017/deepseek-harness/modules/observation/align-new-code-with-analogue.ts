import type { Context } from '@deepseek-ai/cordis'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import type { PostToolDecision, ToolExecution, ToolExecutionResult } from '@deepseek-ai/dsh-tools'

const CANDIDATE = 'align-new-code-with-analogue'
const INTERVENTION =
    'Before building on this new code, check it against the closest existing function in this file. If that function already does something similar, reuse its mechanism and helpers instead of a remembered implementation.'

const SOURCE_EXTENSIONS = new Set([
    'ts',
    'tsx',
    'js',
    'jsx',
    'mjs',
    'cjs',
    'py',
    'go',
    'rs',
    'java',
    'kt',
    'kts',
    'rb',
    'php',
    'cs',
    'c',
    'cc',
    'cpp',
    'cxx',
    'h',
    'hpp',
    'swift',
    'scala',
    'sh',
    'bash',
    'lua',
    'pl',
    'r',
    'ex',
    'exs',
    'clj',
    'cljs',
    'hs',
    'ml',
    'mli',
    'fs',
    'fsx',
    'vb',
    'dart',
    'vue',
    'svelte',
    'sql',
])
const NON_SOURCE_SEGMENTS = ['/node_modules/', '/vendor/', '/dist/', '/build/', '/target/', '/.git/']

function stringField(args: unknown, key: string): string | undefined {
    if (typeof args !== 'object' || args === null || !(key in args)) return undefined
    const value: unknown = Reflect.get(args, key)
    return typeof value === 'string' ? value : undefined
}

function isSourceFile(filePath: string): boolean {
    const lower = filePath.toLowerCase()
    if (NON_SOURCE_SEGMENTS.some((segment) => lower.includes(segment))) return false
    if (
        lower.includes('/test/') ||
        lower.includes('/tests/') ||
        lower.includes('/__tests__/') ||
        lower.includes('/spec/') ||
        lower.includes('/specs/')
    ) {
        return false
    }

    const base = lower.slice(lower.lastIndexOf('/') + 1)
    if (/[._-](test|spec)\.[a-z0-9]+$/.test(base)) return false

    const dot = base.lastIndexOf('.')
    if (dot < 0) return false
    return SOURCE_EXTENSIONS.has(base.slice(dot + 1))
}

function addsSubstantialEdit(exec: ToolExecution): boolean {
    if (exec.name !== 'edit') return false
    const filePath = stringField(exec.arguments, 'file_path')
    const oldText = stringField(exec.arguments, 'old_string')
    const newText = stringField(exec.arguments, 'new_string')
    if (filePath === undefined || oldText === undefined || newText === undefined) return false
    return isSourceFile(filePath) && newText.length - oldText.length >= 300
}

export function apply(ctx: Context): void {
    let reminded = false

    ctx.on(
        'tools/post-execute',
        async (
            exec: ToolExecution,
            result: Readonly<ToolExecutionResult>,
            next: () => Promise<PostToolDecision>,
        ): Promise<PostToolDecision> => {
            const decision = await next()
            if (reminded || result.isError || !addsSubstantialEdit(exec)) return decision

            reminded = true
            const message = createUserMessage({
                content: [{ type: 'text', text: INTERVENTION }],
                source: { kind: 'plugin', plugin: CANDIDATE },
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
        },
    )
}
