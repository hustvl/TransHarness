import {Plugin, Effect} from 'qwen-evo/api';

const INTERVENTION = "When you name something new, derive the name from that item's own role and from the vocabulary and patterns you can already read in the code. A name you just coined for a different item is not evidence here; don't build a family by repeating it. Use verbatim any name the task states literally.";

class Candidate extends Plugin {
  constructor() {
    super('name-new-identifiers-from-their-own-role', 'agent_loop', INTERVENTION);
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
