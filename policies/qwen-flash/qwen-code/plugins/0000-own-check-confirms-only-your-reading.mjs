import {Plugin, Effect} from 'qwen-evo/api';

const INTERVENTION = "When the task's own statements imply different required behavior, a check whose expectations came from the code you already wrote cannot tell you which is right. Settle it on evidence you did not choose: the outcome the task describes, and what the rest of the system already does in that situation. Then make your check reproduce that outcome.";

function filePathOf(record) {
    const args = record.args;
    if (!args) return '';
    const path = args.file_path;
    if (typeof path !== 'string') return '';
    return path.toLowerCase();
}

function writesFile(tool) {
    return tool.includes('write') || tool.includes('edit');
}

function runsCommands(tool) {
    return tool.includes('shell') || tool.includes('exec') || tool.includes('command');
}

function isCheckFile(path) {
    const base = path.split('/').at(-1);
    if (base.startsWith('test') || base.startsWith('spec')) return true;
    if (base.includes('.test.') || base.includes('-test.') || base.includes('_test.')) return true;
    if (base.includes('.spec.') || base.includes('-spec.') || base.includes('_spec.')) return true;
    return path.includes('/test/') || path.includes('/tests/') || path.includes('/spec/');
}

function verifiedOwnCheckAfterChange(history) {
    let changedProduct = false;
    let ownCheckAt = -1;
    for (let i = 0; i < history.length; i++) {
        const record = history[i];
        if (!record || !record.args) continue;
        const tool = String(record.tool).toLowerCase();
        if (writesFile(tool)) {
            const path = filePathOf(record);
            if (path) {
                if (isCheckFile(path)) {
                    if (changedProduct) ownCheckAt = i;
                } else {
                    changedProduct = true;
                }
            }
        }
        if (ownCheckAt >= 0 && i > ownCheckAt && runsCommands(tool) && record.ok) return true;
    }
    return false;
}

class Candidate extends Plugin {
    constructor() {
        super('own-check-confirms-only-your-reading', 'agent_loop', INTERVENTION);
        this.done = false;
    }

    onEvent(event) {
        if (event.phase === 'before_query' && !this.done && verifiedOwnCheckAfterChange(event.history)) {
            this.done = true;
            return new Effect('message', this.intervention);
        }
        return null;
    }
}

export function create() {
    return new Candidate();
}
