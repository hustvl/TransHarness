from transharness.runtime.api import Plugin, Effect


class Candidate(Plugin):
    def __init__(self):
        super().__init__(
            "pre-submit-transform-verification",
            "completion",
            "Before finalizing, if the requirement calls for transformed content to be returned in a specified encoded representation, exercise a representative well-formed input through the actual public response. Use an input that triggers the relevant transformation, not one that bypasses it. Inspect the result: correct the implementation only if required content is deleted or omitted instead of returned as specified; otherwise retain the current work. A generalization from a bypassing case is not sufficient.",
        )
        self.check_scheduled = False

    def on_event(self, event):
        if event.phase != "before_submit" or self.check_scheduled:
            return None
        self.check_scheduled = True
        return Effect("message", self.intervention)


def create():
    return Candidate()
