from transharness.runtime.api import Effect, Plugin


class Candidate(Plugin):
    def __init__(self):
        super().__init__(
            "confirmed-verification-before-completion",
            "completion",
            "Before completing, reconcile each verification result you cite with the terminal evidence actually observed. Identify the command, what output it was designed to produce, and whether the observed output shows that its checks ran. If the expected confirmation is absent, investigate why and rerun in a working harness; a shell-printed exit status alone does not establish that the check executed. Retain correct work when explicit evidence confirms execution.",
        )

    def on_event(self, event):
        if event.phase != "before_submit":
            return None
        has_terminal_record = any(
            record.tool in ("terminal_batch", "bash")
            for record in event.history
        )
        if not has_terminal_record:
            return None
        return Effect("message", self.intervention)


def create():
    return Candidate()
