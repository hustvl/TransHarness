from transharness.runtime.api import Plugin, Effect

class Candidate(Plugin):
    def __init__(self):
        super().__init__(
            "pre-submit-verification-audit",
            "completion",
            "Before submitting, audit the original task for an explicitly ordered reproduction workflow. If it required a pre-change reproduction against the unmodified state and a rerun of that reproduction afterward, inspect the history for that before/after evidence, allowing legitimate equivalent reproductions. If required evidence is missing or only post-change checks exist, correct only a supported workflow gap without regressing correct work, or disclose an unrecoverable verification gap; otherwise retain the current work and make no unsupported claim.",
        )
        self.checked = False

    def on_event(self, event):
        if event.phase != "before_submit" or self.checked:
            return None
        if not any(record.tool == "terminal_batch" for record in event.history):
            return None
        self.checked = True
        return Effect("message", self.intervention)


def create():
    return Candidate()
