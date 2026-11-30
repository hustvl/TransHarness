# ZCode source event contract

The construction and review agents use Mini-SWE. The source traces follow the ZCode 0.17.1 protocol.

One provider reply may contain several native tool calls, joined to results by call ID. For example, `Bash` has `command` and `description` arguments. A known shell exit code comes from the native command result; handler status does not supply a missing exit code. Missing or unsent results are not successful actions. The last no-tool reply proposes completion only if it matches the recorded native result. `traj task` returns the captured instruction and the evidence indices are zero-based.

The Python policy contract supports source-event replay. For native execution, the released ZCode adapter loads TypeScript reducers. Use the native reducer contract when integrating a selected policy into that runtime.
