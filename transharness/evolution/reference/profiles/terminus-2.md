# Terminus 2 event contract

The construction and review agents use Mini-SWE. The policy being written runs in Terminus 2.

Each episode groups a sequence of terminal keystroke commands into one reply. The before-action event names `bash_command` with `keystrokes` and `duration`. The shared screen observation appears once as `terminal_batch` with `commands`. Tools cannot identify an individual command's exit code from this screen. `returncode=None` remains unknown. A reply proposing `mark_task_complete` emits a completion event. Format feedback without a recorded action does not create a tool event.

The native parser accepts no extra tool schemas. Use the `traj` reader's zero-based episode indices for diagnosis evidence. `traj task` shows the captured task instruction. Base policies only on observable execution facts and current task requirements.
