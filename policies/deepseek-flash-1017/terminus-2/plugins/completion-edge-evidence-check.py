from transharness.runtime.api import Plugin, Effect


class CompletionEdgeEvidenceCheck(Plugin):
    """Schedule one evidence review at the native completion boundary."""

    def __init__(self):
        super().__init__(
            "completion-edge-evidence-check",
            "completion",
            (
                "Before completion, revisit any explicitly named edge-case transformations "
                "and the results already recorded. If a recorded result conflicted with the "
                "requested change, or checks established only markers, absence of exceptions, "
                "or unrelated passes, inspect the actual behavior against the required "
                "transformation and supporting task/code evidence. Correct only a supported "
                "mismatch, or report the case unresolved; otherwise retain correct work and "
                "complete."
            ),
        )
        self.scheduled = False

    def on_event(self, event):
        if self.scheduled:
            return None
        if event.phase != "before_submit":
            return None
        self.scheduled = True
        return Effect("message", self.intervention)


def create():
    return CompletionEdgeEvidenceCheck()
