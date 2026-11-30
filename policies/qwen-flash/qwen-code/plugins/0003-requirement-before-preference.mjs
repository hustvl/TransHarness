import {Plugin, Effect} from 'qwen-evo/api';

const INTERVENTION =
  "When a request states an expected outcome, that is the requirement: implement it for every case it names. If its sentences conflict, resolve so the outcome holds rather than dropping the awkward case; leave it unmet only on evidence, not on taste. Reserve assumptions and caveats for what the request never states or cannot be determined.";

class RequirementBeforePreference extends Plugin {
  constructor() {
    super('requirement-before-preference', 'agent_loop', INTERVENTION);
    this.sent = false;
  }

  onEvent(event) {
    if (event.phase === 'session_start' && this.sent === false) {
      this.sent = true;
      return new Effect('message', this.intervention);
    }

    return null;
  }
}

export function create() {
  return new RequirementBeforePreference();
}
