"""Native ZCode authoring, independent review, one optional rework and host replay."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from transharness.native.zcode.construction.agent_session import run_session
from transharness.native.zcode.construction.backend import HERE, sha, write_json
from transharness.native.zcode.construction.candidate_check import CANDIDATE_FILES, check
from transharness.native.zcode.construction.atif import pack_native as pack_run
from transharness.native.zcode.construction.batch import run_batch
from transharness.native.zcode.construction.atif import pack_atif

VARIANT = 'evidence-grounded'
SESSION_SECONDS = 3 * 3600
MAX_CHECKS = 5
REPO = HERE.parents[3]
NATIVE = Path('apps/zcode-cli/packages/core/src')
REFERENCE_FILES = ('evolution/contract.ts', 'evolution/session.ts', 'runtime/methods/turn-loop.ts', 'runtime/methods/tool-result-settlement.ts', 'runtime/methods/turn-stop.ts')


def code_hashes():
    files = [p for p in HERE.rglob('*') if p.is_file() and '__pycache__' not in p.parts]
    files += [REPO/'transharness/native/deepseek/construction/bundle.py',
              REPO/'transharness/runtime/support.py']
    return {str(p.relative_to(REPO)): sha(p) for p in sorted(files)}


def verify(root: Path):
    manifest = json.loads((root/'manifest.json').read_text())
    if manifest['code_sha256'] != code_hashes():
        raise ValueError('code differs from the frozen manifest')
    if json.loads((Path(manifest['h0'])/'manifest.json').read_text())['digest'] != manifest['h0Digest']:
        raise ValueError('H0 differs from the frozen manifest')
    for path, expected in manifest['input_sha256'].items():
        if sha(root/path) != expected:
            raise ValueError(f'frozen input changed: {path}')
    return manifest


def snapshot(source: Path, destination: Path, names=CANDIDATE_FILES):
    destination.mkdir(parents=True, exist_ok=False)
    for name in names:
        path = source/name
        if path.is_symlink():
            raise ValueError(f'symlink candidate file: {path}')
        if path.is_file():
            shutil.copyfile(path, destination/name)


def read_trace(path: Path):
    run = json.loads(path.read_text())
    if run.get('schema_version', '').startswith('ATIF-'):
        run = pack_atif(run)
    events = run['events']
    if events and 'type' in events[0]:
        run = pack_run(run)
    elif not all('kind' in event for event in events):
        raise ValueError(f'not a native run or packed trace: {path}')
    if ('nativeEvents' not in run and 'atif' not in run) or 'messages' not in run:
        raise ValueError('diagnosis needs original ATIF or nativeEvents, together with messages')
    ids = [e['id'] for e in run['events']]
    if len(ids) != len(set((e['kind'], e['id']) for e in run['events'])) or 'startup' in ids:
        raise ValueError('duplicate native event identity or reserved startup ID')
    return run


def prepare(root: Path, spec_path: Path, zcode: Path, model_selection: dict, h0: Path, node='node'):
    if root.exists():
        raise FileExistsError(root)
    spec = json.loads(spec_path.read_text())
    if not spec['pairs']:
        raise ValueError('no win/lose pairs')
    h0_manifest = json.loads((h0/'manifest.json').read_text())
    if any(h0_manifest['bundle']['modules'].values()):
        raise ValueError('author/reviewer/selector must run with H0')
    if not model_selection.get('providerId') or not model_selection.get('modelId'):
        raise ValueError('freeze an explicit providerId and modelId')
    root.mkdir(parents=True)
    shutil.copyfile(spec_path, root/'source-spec.json')
    for relative in code_hashes():
        target = root/'code'/relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO/relative, target)
    (root/'corpus').mkdir()
    trace_paths = {}
    def freeze(value):
        path = Path(value)
        path = path if path.is_absolute() else spec_path.parent/path
        key = sha(path)
        if key not in trace_paths:
            destination = root/'corpus'/f'{key}.json'
            write_json(destination, read_trace(path))
            trace_paths[key] = str(destination)
        return trace_paths[key]
    pairs, tasks, generated, labels = [], set(), [], {}
    for record in spec['pairs']:
        pair_id, task = record['pair_id'], record['task']
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]*', pair_id) or any(p['pair_id'] == pair_id for p in pairs):
            raise ValueError('pair IDs must be unique directory names')
        pair = dict(record, winner=freeze(record['winner']), loser=freeze(record['loser']))
        for side in ('winner', 'loser'):
            path = pair[side]
            if path in labels and labels[path] != (task, side):
                raise ValueError('a native run has conflicting task or win/lose labels')
            labels[path] = task, side
        pairs.append(pair)
        if task not in tasks:
            generated.append(pair_id)
            tasks.add(task)
    unsolved = list(dict.fromkeys(freeze(item['run']) for item in spec.get('unsolved', [])))
    if any(item['task'] in tasks for item in spec.get('unsolved', [])) or any(p in labels for p in unsolved):
        raise ValueError('unsolved runs must belong to tasks with no winning run')
    for pair in pairs:
        if pair['pair_id'] not in generated:
            continue
        directory = root/pair['pair_id']
        directory.mkdir()
        write_json(directory/'pair.json', {'schemaVersion': 1,
                   'winner': json.loads(Path(pair['winner']).read_text()),
                   'loser': json.loads(Path(pair['loser']).read_text())})
        write_json(directory/'checker-corpus.json', {'own': {'win': pair['winner'], 'lose': pair['loser']},
                   'other_pairs': [p for p in pairs if p['task'] != pair['task']], 'unsolved': unsolved,
                   'forbidden': spec.get('forbidden', [])})
        write_json(directory/'pair-record.json', pair)
    reference = root/'reference'
    (reference/'native').mkdir(parents=True)
    for relative in REFERENCE_FILES:
        source = zcode/NATIVE/relative
        target = reference/'native'/relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    shutil.copyfile(zcode/NATIVE/'evolution/contract.ts', reference/'contract.ts')
    shutil.copyfile(HERE/'harness.md', reference/'harness.md')
    context = zcode/NATIVE/'context'
    if context.is_dir():
        shutil.copytree(context, reference/'native/context', ignore=shutil.ignore_patterns('*.test.ts'))
    version = json.loads((zcode/'apps/zcode-cli/package.json').read_text())['version']
    with (reference/'harness.md').open('a') as stream:
        stream.write(f'\nTarget ZCode CLI version: {version}. Read native/context for the target prompt-building source. '
                     'The archived ATIF does not supply every system prompt or dynamic attachment; source mechanisms '
                     'are not proof of the exact archived prompt. Missing recording is not evidence that the harness '
                     'omitted information. Read replayCoverage before making an absence claim.\n')
    (reference/'plugin.md').write_text('Use contract.ts and native/evolution/session.ts. See harness.md.\n')
    (reference/'slots').mkdir()
    for slot in ('agent_loop', 'observation', 'tools', 'context_mgmt', 'completion'):
        (reference/'slots'/f'{slot}.md').write_text(f'Read contract.ts and native/evolution/session.ts for {slot}.\n')
    shutil.copyfile(HERE/'prompts/author.md', reference/'author.md')
    write_json(root/'model-selection.json', model_selection)
    hashes = {str(p.relative_to(root)): sha(p) for p in root.rglob('*') if p.is_file()}
    manifest = {'flow': 'zcode-simple-review', 'variant': VARIANT, 'pairs': generated,
                'runtimeVersion': version,
                'pair_order': 'first listed pair per task; all other-task pairs remain in replay',
                'modelSelection': model_selection, 'zcode': str(zcode), 'h0': str(h0),
                'h0Digest': h0_manifest['digest'], 'node': node, 'max_checks_per_session': MAX_CHECKS,
                'session_seconds': SESSION_SECONDS, 'code_sha256': code_hashes(), 'input_sha256': hashes,
                'effectivenessEvaluated': False}
    write_json(root/'manifest.json', manifest)
    return manifest


def prepare_phase(root: Path, pair_id: str, role: str, previous: Path | None = None):
    manifest = verify(root)
    directory, phase = root/pair_id, root/pair_id/role
    phase.mkdir(exist_ok=False)
    if previous:
        snapshot(previous/'out', phase/'out')
    else:
        (phase/'out').mkdir()
    shutil.copyfile(directory/'pair.json', phase/'pair.json')
    pair = json.loads((directory/'pair.json').read_text())
    (phase/'pair').mkdir()
    for side, key in (('win', 'winner'), ('lose', 'loser')):
        write_json(phase/'pair'/f'{side}.json', pair[key])
    shutil.copytree(root/'reference', phase/'reference')
    tools = phase/'tools'
    tools.mkdir()
    shutil.copyfile(HERE/'traj.py', tools/'traj.py')
    # This check contains only the assigned pair; cross-task statistics are host-only.
    own = {side: str(phase/'pair'/f'{side}.json') for side in ('win', 'lose')}
    write_json(tools/'checker.json', {'own': own, 'other_pairs': [], 'unsolved': [],
                                    'forbidden': json.loads((directory/'checker-corpus.json').read_text())['forbidden']})
    write_json(tools/'config.json', {'zcode': manifest['zcode'], 'node': manifest['node'], 'max_checks': MAX_CHECKS})
    (tools/'patchcheck.py').write_text(
        'import sys\nfrom pathlib import Path\n' + f'sys.path.insert(0, {str(REPO)!r})\n' +
        'from transharness.native.zcode.construction.patchcheck import main\nmain(Path(__file__).resolve().parents[1])\n')
    if previous:
        for older in ('author', 'reviewer'):
            if (directory/older/'checks').is_dir():
                shutil.copytree(directory/older/'checks', phase/'out'/f'{older}-checks')
    prompt = (HERE/'prompts'/('author.md' if role == 'rework' else f'{role}.md')).read_text()
    if role == 'rework':
        prompt += (HERE/'prompts/rework.md').read_text()
    prompt = f'Session role: {role}.\n\n' + prompt.replace('/work/', str(phase)+'/')
    (phase/'TASK.md').write_text(prompt)
    write_json(phase/'session.json', {'role': role, 'prompt': prompt, 'cwd': str(phase),
               'tools': ['Read', 'Write', 'Edit', 'Bash'], 'mode': 'yolo', 'timeoutMs': SESSION_SECONDS*1000})
    (phase/'checks').mkdir()
    (phase/'exchange').mkdir()
    return phase


def run_phase(root, pair_id, role, provider_env, previous=None):
    from transharness.native.zcode.construction.patchcheck import Checks
    manifest = verify(root)
    phase = prepare_phase(root, pair_id, role, previous)
    checker = Checks(phase, root/pair_id/'host-checks'/role, Path(manifest['zcode']), manifest['node'], MAX_CHECKS)
    checker.thread.start()
    try:
        native = run_session(phase, Path(manifest['h0']), Path(manifest['zcode']), provider_env,
                             manifest['modelSelection'], manifest['node'])
    finally:
        checker.stop.set()
        checker.thread.join()
    if checker.error:
        raise RuntimeError(checker.error)
    verify(root)
    write_json(phase/'summary.json', {'role': role, 'modelSelection': manifest['modelSelection'],
               'modelCalls': sum(e['type'] == 'model_request' for e in native['events']),
               'usage': native['result'].get('usage'), 'checks_counted': checker.used,
               'effectivenessEvaluated': False})
    return phase


def review_outcome(previous: Path, reviewer: Path, zcode: Path, node: str):
    answer = json.loads((reviewer/'out/review.json').read_text())
    outcome = answer.get('outcome')
    if outcome not in ('pass', 'text_fixed', 'return') or not (reviewer/'out/review.md').is_file():
        raise ValueError('review requires review.md and pass/text_fixed/return in review.json')
    allowed = {'review.md', 'review.json'}
    if outcome == 'text_fixed':
        allowed |= {'candidate.ts', 'intervention.txt'}
        subprocess.run([node, str(HERE/'review-diff.mjs'), str(zcode),
                        str(previous/'out/candidate.ts'), str(reviewer/'out/candidate.ts'),
                        str(previous/'out/intervention.txt'), str(reviewer/'out/intervention.txt')],
                       check=True, capture_output=True, text=True)
    for name in CANDIDATE_FILES:
        if name in allowed:
            continue
        a, b = previous/'out'/name, reviewer/'out'/name
        if a.exists() != b.exists() or (a.exists() and a.read_bytes() != b.read_bytes()):
            raise ValueError(f'reviewer changed {name}; substantive changes require return')
    return outcome


def run_pair(root: Path, pair_id: str, provider_env: dict):
    manifest = verify(root)
    if pair_id not in manifest['pairs']:
        raise ValueError('pair is not in this frozen batch')
    directory = root/pair_id
    summary = {'pair': pair_id, 'materialized': False, 'effectivenessEvaluated': False}
    author = run_phase(root, pair_id, 'author', provider_env)
    defect = json.loads((author/'out/defect.json').read_text())
    if defect.get('transferable') is False:
        summary['final'] = {'stage': 'no_transferable_defect', 'problems': []}
        write_json(directory/'summary.json', summary)
        return summary
    reviewer = run_phase(root, pair_id, 'reviewer', provider_env, author)
    outcome = review_outcome(author, reviewer, Path(manifest['zcode']), manifest['node'])
    summary['review_outcome'] = outcome
    last = run_phase(root, pair_id, 'rework', provider_env, reviewer) if outcome == 'return' else reviewer
    if last.name == 'rework':
        for name in ('review.md', 'review.json'):
            if (last/'out'/name).read_bytes() != (reviewer/'out'/name).read_bytes():
                raise ValueError('rework must preserve the independent review')
    snapshot(last/'out', directory/'final/candidate')
    result = check(directory/'final/candidate', json.loads((directory/'checker-corpus.json').read_text()),
                   Path(manifest['zcode']), directory/'final/checked', manifest['node'])
    summary.update({'final': {k: v for k, v in result.items() if k != 'lose_activations'},
                    'last_session': last.name, 'materialized': result['stage'] == 'replayed'})
    write_json(directory/'summary.json', summary)
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument('--prepare', type=Path, metavar='CORPUS_SPEC')
    action.add_argument('--pair')
    action.add_argument('--batch', action='store_true')
    p.add_argument('--zcode', type=Path)
    p.add_argument('--h0', type=Path)
    p.add_argument('--model-selection', type=Path)
    p.add_argument('--provider-env', type=Path)
    p.add_argument('--node', default='node')
    p.add_argument('--workers', type=int, default=1)
    a = p.parse_args()
    root = a.root.resolve()
    if a.prepare:
        if not all((a.zcode, a.h0, a.model_selection)):
            p.error('--prepare requires --zcode, --h0 and --model-selection')
        result = prepare(root, a.prepare.resolve(), a.zcode.resolve(), json.loads(a.model_selection.read_text()), a.h0.resolve(), a.node)
    else:
        if a.provider_env is None:
            p.error('running sessions requires --provider-env')
        env = json.loads(a.provider_env.read_text())
        if a.pair:
            result = run_pair(root, a.pair, env)
        else:
            result = run_batch(root, verify(root)['pairs'], lambda pair: run_pair(root, pair, env), a.workers)
            write_json(root/'summary.json', result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
