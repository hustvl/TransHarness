# Qwen Code event contract

The construction and review agents use Mini-SWE. The policy being written runs in Qwen Code 0.26.5.

One provider reply is one model step. Native tool names and arguments are retained and results are joined by call ID. A reply can issue a batch of calls. Do not infer a sequential causal order from their appearance in the record. Tool-handler success is not an exit code. A shell exit code is available only when explicitly recorded. The `traj` reader uses zero-based evidence indices and returns the captured instruction for `traj task`.

The released hook adapter exposes the `agent_loop` and `observation` slots. Construct policies for these two slots. Additional tool schemas are unavailable in this adapter. Do not use transcript strings as proof of repository semantics.
