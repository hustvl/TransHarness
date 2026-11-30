import {Plugin, Effect} from 'qwen-evo/api';

const INTERVENTION = 'A check you wrote can supply the very data your new code reads, so its passing shows only that the wiring is exercised, not that a real path provides that data. Find the code that produces it and whether it runs before your read; if you cannot, say so as an assumption.';

// A file whose name says it exists to check behavior.
const CHECK_NAME = /(test|spec|repro|verif|smoke|scratch|demo|example|check)/i;
// Writing a stand-in for a collaborator, in any framework's vocabulary.
const STAND_IN = /(mock|stub|fake|spy|dummy|fixture|double|allowance|sinon|monkey|pretend|expect\()/i;
// Running a check: a runner's word, or the name of a check written earlier.
const RUNNER = /(jest|vitest|mocha|jasmine|karma|cypress|playwright|pytest|unittest|rspec|behat|phpunit|mspec|ctest|dotnet test|go test|cargo test|make test|\btest\b|\bspec\b|repro|verif|npm test|yarn test|pnpm test|bun test|node\b|python\b|ruby\b|php\b)/i;
const PASS = /(\b\d+ (?:tests? |assertions? |examples? |cases? |scenarios? |files? )?passed\b|\bPASS\b|^\s*OK\b|all tests? passed|passed successfully)/im;
const FAIL = /(\b\d+ (?:failed|failing|errors?)\b|\bFAIL(?:ED)?\b|Traceback|AssertionError|panic:|npm ERR|no tests? (?:ran|were found))/i;

class Candidate extends Plugin {
  constructor() {
    super('self-stubbed-check-confirmation', 'observation', INTERVENTION);
    this.stubbed = false;
    this.changedSource = false;
    this.checkNames = [];
    this.sent = false;
  }

  text(value) {
    if (typeof value === 'string') return value;
    return '';
  }

  noteFile(path, body) {
    if (path.indexOf('/tmp/') === 0) return;
    if (CHECK_NAME.test(path)) {
      if (STAND_IN.test(body)) {
        this.stubbed = true;
        this.checkNames.push(path.split('/').at(-1));
      }
      return;
    }
    if (path.endsWith('.md') || path.endsWith('.json') || path.endsWith('.txt')) return;
    this.changedSource = true;
  }

  noteCall(event) {
    const args = event.args;
    if (!args) return;
    const tool = event.tool;
    if (tool === 'write_file' || tool === 'edit' || tool === 'notebook_edit') {
      const path = this.text(args['file_path']);
      if (!path) return;
      this.noteFile(path, this.text(args['content']) + this.text(args['new_string']));
      return;
    }
    if (tool === 'run_shell_command') {
      const command = this.text(args['command']);
      if (command.indexOf('<<') >= 0 && CHECK_NAME.test(command) && STAND_IN.test(command)) {
        this.stubbed = true;
      }
    }
  }

  runsCheck(command) {
    if (RUNNER.test(command)) return true;
    for (let i = 0; i < this.checkNames.length; i++) {
      const stem = this.checkNames[i].split('.').at(0);
      if (stem && command.indexOf(stem) >= 0) return true;
    }
    return false;
  }

  onEvent(event) {
    if (event.phase !== 'after_action') return null;
    this.noteCall(event);
    if (this.sent || !event.ok) return null;
    if (!this.stubbed || !this.changedSource) return null;
    if (event.tool !== 'run_shell_command') return null;
    const args = event.args;
    if (!args) return null;
    const command = this.text(args['command']);
    if (!command || !this.runsCheck(command)) return null;
    const result = this.text(event.observation);
    if (!result || !PASS.test(result) || FAIL.test(result)) return null;
    this.sent = true;
    return new Effect('message', this.intervention);
  }
}

export function create() {
  return new Candidate();
}
