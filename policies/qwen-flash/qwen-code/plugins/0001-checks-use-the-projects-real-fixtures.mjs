import { Plugin, Effect } from 'qwen-evo/api';

const INTERVENTION = "A passing check only proves the inputs it was given. For each object, member, or return value this file supplies instead of reading from the project, check the real source now, or drive it from the project's own fixtures: a stand-in placed over an unknown makes the pass evidence for the guess.";

const SOURCE_EXTS = ['ts', 'tsx', 'js', 'jsx', 'mjs', 'cjs', 'py', 'pyi', 'rb', 'go', 'rs', 'java',
  'kt', 'kts', 'scala', 'c', 'h', 'cpp', 'hpp', 'cc', 'cs', 'php', 'swift', 'm', 'mm', 'pl', 'sh',
  'lua', 'ipynb'];

const WRITE_TOOLS = ['write_file', 'edit', 'notebook_edit'];

const CHECK_MARK = /(^|[^a-z0-9])(test|tests|spec|specs|repro|scratch|verif|fixture|smoke|e2e|integration)([^a-z0-9]|$)/;

class Candidate extends Plugin {
  constructor() {
    super('checks-use-the-projects-real-fixtures', 'observation', INTERVENTION);
    this.paths = new Set();
    this.count = 0;
  }

  isSourceScript(name) {
    const dot = name.lastIndexOf('.');
    if (dot < 0) return false;
    return SOURCE_EXTS.indexOf(name.slice(dot + 1).toLowerCase()) >= 0;
  }

  checkFilePath(args) {
    const path = String(args.file_path || args.notebook_path || '');
    if (!path) return '';
    const lowered = path.toLowerCase();
    const slash = lowered.lastIndexOf('/');
    const name = slash < 0 ? lowered : lowered.slice(slash + 1);
    if (!this.isSourceScript(name)) return '';
    if (!CHECK_MARK.test(lowered)) return '';
    return path;
  }

  newBody(args) {
    return String(args.content || args.new_string || args.new_source || '');
  }

  onEvent(event) {
    if (event.phase !== 'after_action' || !event.ok) return null;
    if (WRITE_TOOLS.indexOf(event.tool) < 0) return null;
    const args = event.args;
    if (!args) return null;
    const path = this.checkFilePath(args);
    if (!path) return null;
    if (this.newBody(args).length < 1) return null;
    if (this.paths.has(path)) return null;
    if (this.count >= 2) return null;
    this.paths.add(path);
    this.count = this.count + 1;
    return new Effect('message', this.intervention);
  }
}

export function create() {
  return new Candidate();
}
