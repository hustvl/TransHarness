PLUGIN_CONTRACT = """The plugin may listen only to its slot's events below, plus tools/post-execute as a recorder of what happened; a recorder returns `next()` unchanged. Every waterfall listener calls `await next()` and keeps its decision, changing only what its slot may change.
The plugin reaches files, commands, and the environment only through DSH services: no `fs`, `child_process`, `process.env`, `require`, or dynamic `import()`.
Pinned contract (strict TypeScript; no `any`, no type assertions to evade it, no relative imports):
import type { Context } from '@deepseek-ai/cordis'
export function apply(ctx: Context): void { /* keep per-run state in variables declared here */ }
ctx.on('tools/post-execute', async (exec: ToolExecution, result: Readonly<ToolExecutionResult>, next: () => Promise<PostToolDecision>): Promise<PostToolDecision> => { ... })
  with `import type { PostToolDecision, ToolExecution, ToolExecutionResult } from '@deepseek-ai/dsh-tools'`.
  exec.name: string, the tool name: bash, read, edit, write, grep, glob, todo_write, job_output, ...
  exec.arguments: unknown, the parsed argument object; narrow it before use, e.g. bash {command}, read {file_path}, edit {file_path, old_string, new_string}, write {file_path, content}.
  result.content: blocks; text is `result.content.map(b => (b.type === 'text' ? b.text : '')).join('\\n')`.
  result.isError is true only when the tool itself failed or was rejected (an edit, write, or read the tool refused, an aborted call). A shell command that exits non-zero still has isError false; its text then ends with `[exit code: N]`.
  Agents almost always pipe test and build output through tail or head, so the exit code is the last pipe stage's and says nothing about the check: in archived runs every failing test run had isError false and nearly none showed a non-zero exit code. Recognize a failing check from the runner's own summary in the result text (for example FAIL, N failed, ✕, AssertionError, Error:, panic:, or `Command failed with exit code N`), never from isError or the exit code alone.
message = createUserMessage({ content: [{ type: 'text', text: '...' }], source: { kind: 'plugin', plugin: '<candidate_variant>' } })
  with `import { createUserMessage } from '@deepseek-ai/dsh-llm'`. Every message carries exactly that source, and its text is exactly the intervention."""


DEFECT_PATCH_SLOTS = {
    "agent_loop": """Slot agent_loop: what the model is told before it acts. Two forms; use one or both, with the same intervention text:
- session start: `agent.inject(message)` once, on a fresh session. The trigger is the start itself, so the intervention is a working rule for any task.
- before a model step: on agent/pre-step, append your message to the step's messages once what the run has done so far (recorded on tools/post-execute) shows the situation, before the model step that makes the decision. Never reject the step and never drop or change its messages.
import type {} from '@deepseek-ai/dsh-agent'  // declares the agent events; needed for either form
import type { PreStepDecision } from '@deepseek-ai/dsh-agent'  // only for the before-step form
ctx.on('agent/session-start', ({ agent, source }) => {
  if (source !== 'startup') return
  agent.inject(message)
})
ctx.on('agent/pre-step', async (_input, next): Promise<PreStepDecision> => {
  const decision = await next()
  if (decision.kind === 'reject' || !situation) return decision
  return { ...decision, messages: [...decision.messages, message] }
})
The first argument carries `step`, the model step number; destructure it only if you use it (unused names fail the strict build). The recorder sees each tool call and result of earlier steps.
Use the before-step form when a kind of tool step marks the situation; otherwise use the session-start form alone.""",
    "observation": """Slot observation: a message right after a tool result. The trigger recognizes, by process, a result the defect concerns: one the agent must now interpret or act on, or the result of an action it has just taken in the defect's situation; the intervention addresses that reading or action. It never holds on a failed call (isError true).
Register only tools/post-execute. Return next()'s decision with your message appended to additionalContexts; never replace content, value, or a block decision's feedback:
  const decision = await next()
  if (decision.kind === 'block') return { kind: 'block', feedback: decision.feedback, additionalContexts: [...(decision.additionalContexts ?? []), message] }
  return { ...decision, additionalContexts: [...(decision.additionalContexts ?? []), message] }""",
    "tools": """Slot tools: the agent's tool calls. Two forms; use one or both:
- deny: on tools/pre-execute, stop a kind of call at which the defect's decision should be checked before it runs, with the intervention as the reason; each denial of a call that was right costs the agent a repeat; the agent sees `Error: <reason>` as the call's result. If the agent then repeats the identical call it has decided the call is right: let it through, never deny it again, or a legitimate action could be blocked forever. Never return `ask`.
- new tool: register one tool, named exactly <candidate_variant>, that gives the agent the capability the defect shows it lacked; its description says when to use it. Run commands only through the shell service (declare `export const inject = ['tools', 'shell']` and `import type {} from '@deepseek-ai/dsh-shell'`). The tool's description plays the intervention's role; set `intervention` to it.
import { defineTool } from '@deepseek-ai/dsh-tools'
import type { PreToolDecision, ToolExecution } from '@deepseek-ai/dsh-tools'
let denied: string | undefined
ctx.on('tools/pre-execute', async (exec: ToolExecution, next: () => Promise<PreToolDecision>): Promise<PreToolDecision> => {
  const decision = await next()
  if (decision.kind !== 'allow' || !wrongAction(exec)) return decision
  const key = exec.name + JSON.stringify(exec.arguments)
  if (denied === key) { denied = undefined; return decision }
  denied = key
  return { kind: 'deny', reason: REASON }
})
ctx.tools.register(defineTool({
  name: '<candidate_variant>',
  description: '...',
  parameters: { path: { type: 'string', required: true, description: '...' } },
  output: {
    schema: { type: 'object', additionalProperties: false, properties: { text: { type: 'string', required: true } } },
    render: (_args, value) => [{ type: 'text', text: value.text }],
  },
  async execute(args, exec) {
    const result = await ctx.shell.run(ctx.shell.resolve({ command: `...${JSON.stringify(args.path)}`, signal: exec.signal }))
    return { text: result.stdout.text }
  },
}))""",
    "context_mgmt": """Slot context_mgmt: what a successful tool result shows the model. On tools/post-execute, replace the accepted decision's content with a rewritten view of the same output (for example, the lines that matter first, then the rest), when the trigger recognizes a result whose presentation let the agent miss or misread what mattered. Keep the information: rewrite or reorder, never empty it. Never rewrite a failed call (isError true) or a block decision, never set value, never add messages. The intervention is the rewriting rule in one or two sentences.
ctx.on('tools/post-execute', async (exec: ToolExecution, result: Readonly<ToolExecutionResult>, next: () => Promise<PostToolDecision>): Promise<PostToolDecision> => {
  const decision = await next()
  if (result.isError || decision.kind !== 'accept' || decision.value !== undefined || !applies(exec)) return decision
  const shown = (decision.content ?? result.content).map(b => (b.type === 'text' ? b.text : '')).join('\\n')
  return { ...decision, content: [{ type: 'text', text: rewrite(shown) }] }
})""",
    "completion": """Slot completion: the moment the agent is about to stop. The trigger recognizes, from what the run did (recorded on tools/post-execute), a situation in which the obligation the defect names may still be unmet, or its earlier wrong action can be re-checked. Act only on agent/turn-stopping, by `agent.steer(message)`, which makes the turn continue; steer at most once per occurrence so the agent can still stop.
import type {} from '@deepseek-ai/dsh-agent'
ctx.on('agent/turn-stopping', ({ agent }) => { ... agent.steer(message) })""",
}
