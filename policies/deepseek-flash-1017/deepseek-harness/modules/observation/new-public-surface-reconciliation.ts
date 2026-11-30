import type { Context } from '@deepseek-ai/cordis'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import type { PostToolDecision, ToolExecution, ToolExecutionResult } from '@deepseek-ai/dsh-tools'

const PLUGIN = 'new-public-surface-reconciliation'

const INTERVENTION =
    "If this new module is part of the task's public API, compare it with how sibling modules expose symbols and how existing code imports them. If the task names the symbol but leaves its exposure form open, do not let the wording alone decide it: apply the local import style and keep the symbol reachable under the task's name."

const AUXILIARY_DIRECTORIES = new Set([
    'test',
    'tests',
    '__tests__',
    'spec',
    'specs',
    '__mocks__',
    '__snapshots__',
    'fixtures',
    'testdata',
    'e2e',
    'cypress',
    'node_modules',
    'vendor',
    'third_party',
    'third-party',
    'dist',
    'build',
    'coverage',
    'generated',
    '__generated__',
])

const TEMP_PREFIXES = ['/tmp/', '/var/tmp/', '/private/tmp/', '/dev/shm/']

const SOURCE_EXTENSIONS = new Set([
    'ts',
    'tsx',
    'mts',
    'cts',
    'js',
    'jsx',
    'mjs',
    'cjs',
    'py',
    'pyi',
    'go',
    'rs',
    'rb',
    'java',
    'kt',
    'kts',
    'scala',
    'cs',
    'fs',
    'vb',
    'c',
    'h',
    'cc',
    'cpp',
    'cxx',
    'hpp',
    'hh',
    'm',
    'mm',
    'swift',
    'php',
    'pl',
    'pm',
    'lua',
    'r',
    'jl',
    'dart',
    'ex',
    'exs',
    'erl',
    'hrl',
    'hs',
    'lhs',
    'clj',
    'cljs',
    'cljc',
    'zig',
    'nim',
    'cr',
    'd',
    'groovy',
])

const SCRATCH_BASENAME = /(^|[._-])(tmp|temp|scratch|draft|playground|sandbox|spike|experiment)([._-]|$)/i

const CONFIG_BASENAME = /(^|[._-])config\.[a-z0-9]+$/i

function filePathOf(exec: ToolExecution): string | undefined {
    const args = exec.arguments
    if (typeof args !== 'object' || args === null) return undefined
    if (!('file_path' in args)) return undefined

    const filePath = args.file_path
    return typeof filePath === 'string' && filePath.length > 0 ? filePath : undefined
}

function contentOf(exec: ToolExecution): string | undefined {
    const args = exec.arguments
    if (typeof args !== 'object' || args === null) return undefined
    if (!('content' in args)) return undefined

    const content = args.content
    return typeof content === 'string' && content.length > 0 ? content : undefined
}

function textOf(result: Readonly<ToolExecutionResult>): string {
    return result.content.map((block) => (block.type === 'text' ? block.text : '')).join('\n')
}

function isAuxiliaryPath(filePath: string): boolean {
    if (TEMP_PREFIXES.some((prefix) => filePath.startsWith(prefix))) return true

    const normalized = filePath.replace(/\\/g, '/')
    const segments = normalized.toLowerCase().split('/')
    if (segments.some((segment) => AUXILIARY_DIRECTORIES.has(segment))) return true

    const base = segments[segments.length - 1] ?? ''
    if (base.length === 0 || base.startsWith('.')) return true
    if (SCRATCH_BASENAME.test(base) || CONFIG_BASENAME.test(base)) return true

    const dot = base.lastIndexOf('.')
    if (dot <= 0) return true
    return !SOURCE_EXTENSIONS.has(base.slice(dot + 1))
}

function declaresModuleSurface(content: string): boolean {
    return (
        /(^|\n)\s*(export\s+|module\.exports\b|exports\.)/.test(content) ||
        /(^|\n)\s*(pub\s+)?(def|class|struct|interface|enum|trait|func|fn|type)\s+[A-Za-z_$]/.test(content)
    )
}

function wasCreated(result: Readonly<ToolExecutionResult>): boolean {
    return textOf(result).includes('Created file')
}

export function apply(ctx: Context): void {
    ctx.on(
        'tools/post-execute',
        async (
            exec: ToolExecution,
            result: Readonly<ToolExecutionResult>,
            next: () => Promise<PostToolDecision>
        ): Promise<PostToolDecision> => {
            const decision = await next()
            if (result.isError) return decision
            if (exec.name !== 'write' || !wasCreated(result)) return decision

            const filePath = filePathOf(exec)
            const content = contentOf(exec)
            if (filePath === undefined || content === undefined) return decision
            if (isAuxiliaryPath(filePath) || !declaresModuleSurface(content)) return decision

            const message = createUserMessage({
                content: [{ type: 'text', text: INTERVENTION }],
                source: { kind: 'plugin', plugin: PLUGIN },
            })

            if (decision.kind === 'block') {
                return {
                    kind: 'block',
                    feedback: decision.feedback,
                    additionalContexts: [...(decision.additionalContexts ?? []), message],
                }
            }

            return { ...decision, additionalContexts: [...(decision.additionalContexts ?? []), message] }
        }
    )
}
