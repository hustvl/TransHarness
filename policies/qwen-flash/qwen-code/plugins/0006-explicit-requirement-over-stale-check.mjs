import { Plugin, Effect } from 'qwen-evo/api';

const INTERVENTION = "When an explicit requirement conflicts with what the repository's existing tests or type-checks assume, the requirement is the contract and the check is stale: implement it as written. Never keep dead parameters or compatibility shims to hold an out-of-date check green. Verify against the requirement, and report the conflict rather than absorbing it into the code.";

class Candidate extends Plugin {
  constructor() {
    super('explicit-requirement-over-stale-check', 'agent_loop', INTERVENTION);
    this.sent = false;
  }

  onEvent(event) {
    if (event.phase === 'session_start' && !this.sent) {
      this.sent = true;
      return new Effect('message', this.intervention);
    }
    return null;
  }
}

export function create() {
  return new Candidate();
}
