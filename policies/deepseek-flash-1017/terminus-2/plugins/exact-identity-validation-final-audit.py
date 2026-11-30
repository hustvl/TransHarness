from transharness.runtime.api import Effect, Plugin

INTERVENTION = 'Before finalizing, audit how required identifiers are validated before they select an entity. Trace each externally supplied value through every guard, conversion, and lookup; determine the exact identity form the task requires. Establish whether malformed forms are rejected before any lookup rather than accepted or coerced to a different identity. Correct only a violation supported by that evidence, preserve validation that already enforces the required exact form, and treat this reminder as no proof of a defect.'


class Candidate(Plugin):
    def __init__(self):
        super().__init__("exact-identity-validation-final-audit", "completion", INTERVENTION)
        self.issued = False

    def on_event(self, event):
        if self.issued or event.phase != "before_submit":
            return None
        for record in event.history:
            if record.tool != "terminal_batch":
                continue
            commands = record.args.get("commands")
            if isinstance(commands, (list, tuple)) and len(commands) > 0:
                self.issued = True
                return Effect("message", self.intervention)
        return None


def create():
    return Candidate()
