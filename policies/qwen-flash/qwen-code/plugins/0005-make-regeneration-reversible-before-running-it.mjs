import {Plugin, Effect} from 'qwen-evo/api';

// Exact text of /work/out/intervention.txt
const INTERVENTION = 'Before a command that regenerates files in place (a build, codegen, migrate, formatter --write), see what it overwrites and make that state restorable: a VCS checkpoint, a copy of those paths outside the tree, or a scratch copy. Its result will not list what changed. When the command is needed, take that restore point first and run it.';

// Programs that only read, print or query: never a regeneration.
const READERS = ['ls', 'll', 'cat', 'head', 'tail', 'sed', 'grep', 'rg', 'ag', 'find', 'fd', 'awk',
	'echo', 'printf', 'wc', 'sort', 'uniq', 'diff', 'comm', 'stat', 'du', 'df', 'pwd', 'tree', 'file',
	'cut', 'tr', 'nl', 'jq', 'yq', 'ps', 'pgrep', 'which', 'whereis', 'curl', 'wget', 'ss', 'netstat',
	'lsof', 'id', 'whoami', 'date', 'printenv', 'base64', 'md5sum', 'sha1sum', 'shasum', 'redis-cli',
	'sqlite3', 'mysql', 'psql', 'mongo', 'docker', 'kubectl', 'systemctl', 'service', 'pkill', 'kill',
	'sleep', 'cd', 'export', 'source', 'alias', 'hostname', 'uptime', 'free', 'vmstat', 'less', 'more',
	'vi', 'vim', 'nano', 'openssl', 'column', 'history', 'true', 'false', 'git', 'gh', 'man', 'logger',
	'if', 'type', 'test'];

// Programs that only create, remove or relabel filesystem entries without rewriting
// their content: not the regeneration class this gate is about.
const STRUCTURAL = ['mkdir', 'mkdirp', 'rmdir', 'rm', 'unlink', 'shred', 'touch', 'ln', 'chmod',
	'chown', 'chgrp', 'dirname', 'realpath', 'basename', 'tee', 'yes', 'clear', 'set', 'eval', 'wait',
	'jobs', 'bg'];

// Wrappers that say nothing about what the segment does.
const WRAPPERS = ['timeout', 'time', 'sudo', 'nice', 'nohup', 'stdbuf'];

// Programs that run code: their arguments can be anything, so only a flag target, or a
// script argument followed by a target, shows that files in the tree will be rewritten.
const CODE_HOSTS = ['node', 'nodejs', 'python', 'python2', 'python3', 'ruby', 'php', 'perl', 'java',
	'bash', 'sh', 'zsh', 'deno', 'bun'];

// Programs whose arguments are targets of the project's own tooling.
const TASK_HOSTS = ['npm', 'npx', 'yarn', 'pnpm', 'make', 'gmake', 'cmake', 'ant', 'ninja', 'scons',
	'bazel', 'gradle', 'mvn', 'mvnw', 'gradlew', 'rake', 'bundle', 'composer', 'mix', 'artisan',
	'go', 'cargo', 'dotnet', 'msbuild', 'flutter', 'dart', 'swift', 'poetry', 'pip', 'pip3', 'conda',
	'terraform', 'protoc', 'babel', 'tsc', 'webpack', 'rollup', 'esbuild', 'vite', 'prettier',
	'black', 'gofmt', 'goimports', 'ruff', 'eslint'];

// A build driver rewrites the tree even when it is named with no target.
const ALWAYS = ['make', 'gmake', 'cmake', 'ant', 'ninja', 'scons', 'bazel', 'gradle', 'mvnw', 'gradlew'];

// Inline code follows these flags: a word inside it is not a build target.
const INLINE = ['e', 'c', 'eval', 'command', 'print', 'pi'];

// Target words that mean "rewrite files the tree already holds".
const REGEN = ['build', 'rebuild', 'compile', 'generate', 'codegen', 'gen', 'migrate', 'migration',
	'migrations', 'makemigrations', 'bundle', 'package', 'dist', 'assemble', 'assets', 'clean',
	'write', 'apply', 'upgrade', 'export-static', 'snapshot', 'webpack', 'rollup', 'esbuild', 'vite',
	'babel', 'tsc', 'protoc', 'grunt', 'gulp'];

// Words that show the segment runs tests or inspects instead of rebuilding.
const TESTY = ['test', 'tests', 'spec', 'mocha', 'jest', 'vitest', 'pytest', 'rspec', 'phpunit',
	'unittest', 'karma', 'lint', 'check', 'status', 'diff', 'show', 'info', 'version', 'help',
	'inspect', 'report', 'list', 'describe', 'get', 'query', 'repl', 'dry-run', 'noemit', 'no-emit'];

function nameOf(token) {
	let word = token.toLowerCase();
	while (word.startsWith('-')) {
		word = word.slice(1);
	}
	const eq = word.indexOf('=');
	if (eq > -1) {
		word = word.slice(0, eq);
	}
	const colon = word.indexOf(':');
	if (colon > -1) {
		word = word.slice(colon + 1);
	}
	return word;
}

function looksLikePath(token) {
	return token.includes('/') || token.includes('\\') ||
		(token.includes('.') && token.startsWith('.') === false && token.indexOf('.') > 1);
}

// One segment of a shell command: does it rewrite files the working tree already holds?
function regenSegment(segment) {
	let program = '';
	const args = [];
	let skipNext = false;
	for (const word of segment.split(' ')) {
		if (word.length === 0) {
			continue;
		}
		if (skipNext) {
			skipNext = false;
			continue;
		}
		if (program === '') {
			const assign = word.indexOf('=');
			if (assign > 0 && word.startsWith('-') === false && word.startsWith('$') === false) {
				continue;
			}
			if (WRAPPERS.includes(word)) {
				skipNext = word === 'timeout' || word === 'nice';
				continue;
			}
			program = word;
			continue;
		}
		args.push(word);
	}
	if (program === '') {
		return false;
	}
	const tool = program.split('/').pop().toLowerCase();
	if (READERS.includes(tool) || STRUCTURAL.includes(tool)) {
		return false;
	}
	let inline = false;
	let testy = false;
	for (const word of args) {
		const name = nameOf(word);
		if (word.startsWith('-') && INLINE.includes(name)) {
			inline = true;
		}
		if (TESTY.includes(name)) {
			testy = true;
		}
	}
	if (inline || testy) {
		return false;
	}
	if (ALWAYS.includes(tool)) {
		return true;
	}
	const stem = tool.split('.')[0];
	const hostProgram = CODE_HOSTS.includes(tool) || TASK_HOSTS.includes(tool) ||
		ALWAYS.includes(tool) || program.includes('/') || program.startsWith('.');
	if (hostProgram && REGEN.includes(stem)) {
		return true;
	}
	const bareTargets = CODE_HOSTS.includes(tool) === false;
	let scriptArg = false;
	for (const word of args) {
		const name = nameOf(word);
		if (word.startsWith('-')) {
			if (REGEN.includes(name)) {
				return true;
			}
			continue;
		}
		if (looksLikePath(word)) {
			scriptArg = true;
			const argStem = word.split('/').pop().split('.')[0];
			if (hostProgram && REGEN.includes(argStem)) {
				return true;
			}
			continue;
		}
		if (REGEN.includes(name) && (bareTargets || scriptArg)) {
			return true;
		}
	}
	return false;
}

function regenCommand(command) {
	for (const segment of splitSegments(command)) {
		const trimmed = segment.trim();
		if (trimmed.length > 0 && regenSegment(trimmed)) {
			return true;
		}
	}
	return false;
}

// Split a shell command into segments at &&, ||, ;, | and newlines, keeping quoted
// text intact so a pattern inside quotes is never read as a command of its own.
function splitSegments(command) {
	const out = [];
	let current = '';
	let quote = '';
	let prev = '';
	for (const ch of command) {
		if (quote !== '') {
			current += ch;
			if (ch === quote) {
				quote = '';
			}
			prev = ch;
			continue;
		}
		if (ch === '"' || ch === "'") {
			quote = ch;
			current += ch;
			prev = ch;
			continue;
		}
		if ((ch === '&' || ch === '|') && ch === prev) {
			out.push(current.slice(0, -1));
			current = '';
			prev = '';
			continue;
		}
		if (ch === ';' || ch === '|' || ch === '\n') {
			out.push(current);
			current = '';
			prev = ch;
			continue;
		}
		current += ch;
		prev = ch;
	}
	out.push(current);
	return out;
}

function inScratch(token) {
	return token.includes('/tmp/') || token.includes('.qwen/tmp/') || token.includes('~/tmp/');
}

// The run has already put a copy of tree content outside the tree, or committed it.
function checkpointed(history) {
	for (const record of history) {
		if (record.tool !== 'run_shell_command' || record.ok === false) {
			continue;
		}
		if (!record.args || typeof record.args !== 'object') {
			continue;
		}
		const command = record.args.command;
		if (typeof command !== 'string') {
			continue;
		}
		if (command.includes('git stash') || command.includes('git commit')) {
			return true;
		}
		let copier = false;
		let escaped = false;
		for (const word of command.split(' ')) {
			if (word === 'cp' || word === 'tar' || word === 'rsync' || word === 'zip' || word === 'dd') {
				copier = true;
			}
			if (inScratch(word)) {
				escaped = true;
			}
		}
		if (copier && escaped) {
			return true;
		}
	}
	return false;
}

// The run is already changing the tree, so such a command is verification, not setup.
function editing(history) {
	for (const record of history) {
		if (record.ok === false) {
			continue;
		}
		if (record.tool !== 'edit' && record.tool !== 'write_file' && record.tool !== 'notebook_edit') {
			continue;
		}
		if (!record.args || typeof record.args !== 'object') {
			continue;
		}
		const target = record.args.file_path;
		if (typeof target === 'string' && target.length > 0 && inScratch(target) === false) {
			return true;
		}
	}
	return false;
}

class Candidate extends Plugin {
	constructor() {
		super('make-regeneration-reversible-before-running-it', 'tools', INTERVENTION);
		this.denials = 0;
		this.seen = [];
	}

	onEvent(event) {
		if (event.phase !== 'before_action' || event.tool !== 'run_shell_command') {
			return null;
		}
		if (this.denials >= 2) {
			return null;
		}
		if (!event.args || typeof event.args !== 'object') {
			return null;
		}
		const command = event.args.command;
		if (typeof command !== 'string' || !regenCommand(command)) {
			return null;
		}
		if (this.seen.includes(command)) {
			return null;
		}
		if (!editing(event.history) || checkpointed(event.history)) {
			return null;
		}
		this.denials += 1;
		this.seen.push(command);
		return new Effect('deny', this.intervention);
	}
}

export function create() {
	return new Candidate();
}
