import json
import re

from transharness.runtime.api import Effect, Event, Plugin

INTERVENTION = "When code you have just read already contains a function doing part of the requested job, call it for that part instead of writing a new equivalent. Where the requirement's wording leaves a step ambiguous, the behavior this codebase already implements is your strongest evidence: match it, unless the requirement clearly asks for something else."

# A line that introduces something the code already implements, in any language.
DEFINITION = re.compile(
    r"^[ \t]*(?:(?:public|private|protected|static|final|export|default|async|declare|local|"
    r"pub|abstract|virtual|open|internal|module|friend|override)[ \t]+)*"
    r"(?:def|function|func|fn|sub|class|interface|struct|trait|enum|proc|macro|template)"
    r"[ \t]+[A-Za-z_@(<]",
    re.M,
)
# Commands whose result is a look at existing code, not at a new file the agent made.
LOOKING = re.compile(r"(?:^|[;&|$( ])(?:cat|head|tail|nl|sed|awk|less|more|view|bat|grep|rg|find)\b")
SCRATCH = ("/tmp/", "/proc/", "/sys/", "node_modules")


def shown(observation):
    """The text of a result as the model saw it, including the elided-long-output form."""
    try:
        data = json.loads(observation)
    except (ValueError, TypeError):
        return observation
    if isinstance(data, dict):
        output = data.get("output")
        if isinstance(output, str) and output:
            return output
        parts = [data.get(key) for key in ("output_head", "output_tail")]
        kept = [part for part in parts if isinstance(part, str)]
        if kept:
            return "\n".join(kept)
    return observation


def already_implemented(record):
    if not record.ok:
        return False
    command = str(record.args.get("command", ""))
    if not LOOKING.search(command):
        return False
    if any(marker in command for marker in SCRATCH):
        return False
    return len(DEFINITION.findall(shown(record.observation))) >= 3


def situation(history):
    return any(already_implemented(record) for record in history[-3:])


class Candidate(Plugin):
    def __init__(self):
        super().__init__("reuse-existing-behaviour-before-implementing", "agent_loop", INTERVENTION)
        self.sent = False

    def on_event(self, event: Event):
        if event.phase == "before_query" and not self.sent and situation(event.history):
            self.sent = True
            return Effect("message", self.intervention)
        return None


def create():
    return Candidate()
