import {Plugin, Effect} from 'qwen-evo/api';

const INTERVENTION = "When the task says its tests are already handled, or asks you to change only non-test files, keep your own checks disposable: delete them before you finish, so the delivered change holds only what the task asked for. Green checks you wrote yourself are not proof. Re-read each stated requirement and confirm the code does it literally.";

class Candidate extends Plugin {
  constructor() {
    super('disposable-checks-literal-requirements', 'agent_loop', INTERVENTION);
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
