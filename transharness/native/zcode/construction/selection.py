"""Independent replay and semantic selection; the source batch remains immutable."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from transharness.native.deepseek.construction.bundle import ModuleBundle
from transharness.native.zcode.construction.agent_session import run_session
from transharness.native.zcode.construction.backend import HERE, build, register, sha, write_json
from transharness.native.zcode.construction.protocol import threshold, read_review
from transharness.native.zcode.construction.batch import run_batch
from transharness.native.zcode.construction.session import SESSION_SECONDS, code_hashes, snapshot, verify as verify_source

RULES = HERE/'selection-rules.json'


def verify(root):
    manifest = json.loads((root/'manifest.json').read_text())
    if code_hashes() != manifest['code_sha256']:
        raise ValueError('selection code changed')
    for path, expected in manifest['input_sha256'].items():
        if sha(root/path) != expected:
            raise ValueError(f'selection input changed: {path}')
    return manifest


def prepare(root: Path, source: Path):
    if root.exists():
        raise FileExistsError(root)
    proposal = verify_source(source)
    rules = json.loads(RULES.read_text())
    root.mkdir(parents=True)
    shutil.copyfile(RULES, root/'selection-rules.json')
    shutil.copytree(source/'reference', root/'reference')
    shutil.copytree(source/'corpus', root/'corpus')
    pairs = {}
    for pair_id in proposal['pairs']:
        path = source/pair_id/'summary.json'
        if not path.is_file():
            pairs[pair_id] = {'threshold': {'passed': False, 'failed': ['proposal did not finish']}}
            continue
        summary = json.loads(path.read_text())
        if not summary.get('materialized'):
            pairs[pair_id] = {'threshold': {'passed': False, 'failed': ['no materialized patch']}}
            continue
        result = threshold(summary['final'], rules)
        pairs[pair_id] = {'threshold': result, 'last_session': summary['last_session'],
                          'review_outcome': summary['review_outcome']}
        if result['passed']:
            directory = root/pair_id
            snapshot(source/pair_id/'final/candidate', directory/'candidate')
            write_json(directory/'candidate/provenance.json', {'last_session': summary['last_session'],
                       'proposal_review_outcome': summary['review_outcome']})
            shutil.copyfile(source/pair_id/'pair.json', directory/'pair.json')
    write_json(root/'thresholds.json', pairs)
    # Freeze all decision inputs; the selector receives only its pair, candidate and references.
    hashes = {str(p.relative_to(root)): sha(p) for p in root.rglob('*') if p.is_file()}
    manifest = {'stage': 'selection', 'source': str(source), 'rules': rules, 'source_variant': proposal['variant'],
                'review': [p for p in proposal['pairs'] if pairs[p]['threshold']['passed']],
                'modelSelection': proposal['modelSelection'], 'zcode': proposal['zcode'],
                'h0': proposal['h0'], 'h0Digest': proposal['h0Digest'], 'node': proposal['node'],
                'input_sha256': hashes, 'code_sha256': code_hashes(), 'effectivenessEvaluated': False}
    write_json(root/'manifest.json', manifest)
    return manifest


def review_pair(root: Path, pair_id: str, provider_env: dict):
    manifest = verify(root)
    if pair_id not in manifest['review']:
        raise ValueError('pair failed thresholds or is absent')
    phase = root/pair_id/'selector'
    phase.mkdir(exist_ok=False)
    (phase/'out').mkdir()
    shutil.copytree(root/pair_id/'candidate', phase/'candidate')
    shutil.copytree(root/'reference', phase/'reference')
    shutil.copyfile(root/pair_id/'pair.json', phase/'pair.json')
    pair = json.loads((phase/'pair.json').read_text())
    (phase/'pair').mkdir()
    for side, key in (('win', 'winner'), ('lose', 'loser')):
        write_json(phase/'pair'/f'{side}.json', pair[key])
    (phase/'tools').mkdir()
    shutil.copyfile(HERE/'traj.py', phase/'tools/traj.py')
    prompt = 'Session role: selector.\n\n' + (HERE/'prompts/selector.md').read_text().replace('/work/', str(phase)+'/')
    (phase/'TASK.md').write_text(prompt)
    write_json(phase/'session.json', {'role': 'selector', 'prompt': prompt, 'cwd': str(phase),
               'tools': ['Read', 'Write', 'Edit', 'Bash'], 'mode': 'yolo', 'timeoutMs': SESSION_SECONDS*1000})
    run_session(phase, Path(manifest['h0']), Path(manifest['zcode']), provider_env,
                manifest['modelSelection'], manifest['node'])
    verify(root)
    summary = read_review(phase/'out', manifest['rules']['semantic_checks'])
    summary.update({'modelSelection': manifest['modelSelection']})
    write_json(root/pair_id/'summary.json', summary)
    return summary


def finish(root):
    manifest = verify(root)
    thresholds = json.loads((root/'thresholds.json').read_text())
    pairs = {}
    for pair_id, record in thresholds.items():
        entry = dict(record, selected=False)
        if record['threshold']['passed']:
            path = root/pair_id/'summary.json'
            semantic = json.loads(path.read_text()) if path.is_file() else {'protocol_error': 'review did not finish'}
            # Reread the strict verdicts, rather than accepting a hand-edited passed flag.
            if path.is_file():
                semantic = read_review(root/pair_id/'selector/out', manifest['rules']['semantic_checks'])
            entry.update({'semantic': semantic, 'selected': semantic.get('passed') is True})
        pairs[pair_id] = entry
    result = {'source': manifest['source'], 'rules': manifest['rules']['version'],
              'modelSelection': manifest['modelSelection'], 'selected': [p for p, e in pairs.items() if e['selected']],
              'pairs': pairs, 'effectivenessEvaluated': False}
    write_json(root/'selection.json', result)
    return result


def build_bundle(root: Path, output: Path, name: str):
    manifest = verify(root)
    selection = finish(root)
    if not selection['selected']:
        raise ValueError('nothing was selected')
    if output.exists():
        raise FileExistsError(output)
    output.mkdir(parents=True)
    parent, library, lineage = ModuleBundle.h0(), output/'library', []
    for index, pair_id in enumerate(selection['selected']):
        candidate = root/pair_id/'candidate'
        metadata = json.loads((candidate/'patch.json').read_text())
        register(library, metadata['slot'], metadata['name'], candidate/'candidate.ts')
        child = parent.add_one(bundle_id=name if index == len(selection['selected'])-1 else f'{name}-{index+1}',
                               slot=metadata['slot'], variant=metadata['name'])
        lineage.append(child.to_dict())
        previous, parent = parent, child
    result = build(parent, library, output/'bundle', Path(manifest['zcode']), manifest['node'], previous)
    # Replay the whole corpus with the combined candidates, including same-slot composition.
    replays = []
    for index, trace in enumerate(sorted((root/'corpus').glob('*.json'))):
        target = output/f'replay-{index:04d}.json'
        subprocess.run([manifest['node'], str(HERE/'runner.mjs'), 'replay', manifest['zcode'],
                        str(output/'bundle'), str(trace), str(target)], check=True, capture_output=True, text=True)
        replays.append({'input': trace.name, 'inputSha256': sha(trace), 'outputSha256': sha(target)})
    validation = {'bundleDigest': result['digest'], 'lineage': lineage,
                  'selected': selection['selected'], 'replays': replays,
                  'gateBuildReplayPassed': True, 'promoted': False, 'effectivenessEvaluated': False}
    write_json(output/'combined-validation.json', validation)
    return validation


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    actions = p.add_mutually_exclusive_group(required=True)
    actions.add_argument('--prepare', type=Path, metavar='SOURCE_RUN')
    actions.add_argument('--pair')
    actions.add_argument('--batch', action='store_true')
    actions.add_argument('--finish', action='store_true')
    actions.add_argument('--bundle', type=Path)
    p.add_argument('--bundle-name')
    p.add_argument('--provider-env', type=Path)
    p.add_argument('--workers', type=int, default=1)
    a = p.parse_args()
    root = a.root.resolve()
    if a.prepare:
        result = prepare(root, a.prepare.resolve())
    elif a.finish:
        result = finish(root)
    elif a.bundle:
        if not a.bundle_name:
            p.error('--bundle requires --bundle-name')
        result = build_bundle(root, a.bundle.resolve(), a.bundle_name)
    else:
        if a.provider_env is None:
            p.error('semantic review requires --provider-env')
        env = json.loads(a.provider_env.read_text())
        if a.pair:
            result = review_pair(root, a.pair, env)
        else:
            run_batch(root, verify(root)['review'], lambda pair: review_pair(root, pair, env), a.workers)
            result = finish(root)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
