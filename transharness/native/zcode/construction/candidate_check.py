"""Candidate diagnosis, contract checks and native replay; host-only statistics."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import re
from transharness.native.deepseek.construction.bundle import ModuleBundle
from transharness.native.zcode.construction.backend import write_json
from transharness.native.zcode.construction.check import check as native_check, ReplayEvidenceError
from transharness.native.zcode.construction.protocol import validate_defect

FILES = ('diagnosis.md', 'defect.json', 'proposal.json', 'patch.json', 'candidate.ts', 'intervention.txt')
CANDIDATE_FILES = (*FILES, 'notes.md', 'review.md', 'review.json')
BANNED = (r'task_complete', r'just submit', r'retry the last', r'repeat the previous command', r'whitelist')
GRADING = (r'fail[\W_]*to[\W_]*pass', r'pass[\W_]*to[\W_]*pass', r'test[\W_]*patch',
           r'gold(?:en)?[\W_]*patch', r'swe[\W_]*bench', r'/logs/')


def inspect(out: Path, lose: dict, forbidden: list[str]) -> dict:
    found, problems = {}, []
    for name in FILES:
        path = out / name
        try:
            if path.is_symlink():
                raise ValueError('candidate files must be regular files')
            text = path.read_text()
            found[name] = json.loads(text) if name.endswith('.json') else text
            if name.endswith('.json') and not isinstance(found[name], dict):
                raise ValueError('must contain one JSON object')
        except (OSError, ValueError) as exc:
            problems.append(f'{name}: {exc}')
    defect = found.get('defect.json')
    if isinstance(defect, dict) and defect.get('transferable') is False:
        return {'stage': 'no_transferable_defect', 'problems': []}
    if problems:
        return {'stage': 'incomplete', 'problems': problems}
    valid, why = validate_defect(defect)
    if valid and defect['wrong_action_steps'][1] >= len(lose['events']):
        valid, why = False, 'wrong_action_steps outside the native losing trace'
    if valid and any(i >= len(lose['events']) for i in defect['harness_source'].get('steps', [])):
        valid, why = False, 'harness_source steps outside the native losing trace'
    if not valid:
        return {'stage': 'defect_reject', 'problems': [why]}
    proposal, metadata, source = found['proposal.json'], found['patch.json'], found['candidate.ts']
    intervention = found['intervention.txt'].strip()
    if set(metadata) != {'slot', 'name'}:
        problems.append('patch.json must contain exactly slot and name')
    if metadata.get('slot') != defect['target_module'] or proposal.get('target_module') != metadata.get('slot'):
        problems.append('defect, proposal and patch slots differ')
    if metadata.get('name') != proposal.get('candidate_variant') or not re.fullmatch(r'[a-z][a-z0-9-]*', str(metadata.get('name', ''))):
        problems.append('proposal and native patch need the same lowercase kebab-case name')
    if not intervention or len(intervention.split()) > 90:
        problems.append('intervention must contain 1 to 90 words (author target: 60)')
    if any(item and item.lower() in source.lower() for item in forbidden) or any(re.search(p, source, re.I) for p in BANNED):
        problems.append('candidate contains a forbidden task name or instruction')
    blob = '\n'.join([source, intervention, json.dumps(defect), str(proposal.get('hypothesis', ''))])
    if any(re.search(p, blob, re.I) for p in GRADING):
        problems.append('candidate/defect references evaluation artifacts')
    if re.search(r'[A-Za-z0-9_-]+\.(?:ts|tsx|js|jsx|py|go|java|rb)\b', json.dumps(defect.get('defect'))):
        problems.append('defect encodes task-specific source filenames')
    return {'stage': 'gate_reject' if problems else 'validated', 'problems': problems}


def check(out: Path, corpus: dict, zcode: Path, destination: Path, node: str = 'node') -> dict:
    lose = json.loads(Path(corpus['own']['lose']).read_text())
    result = inspect(out, lose, corpus.get('forbidden', []))
    if result['stage'] != 'validated':
        return result
    # Every proposal is evaluated independently against H0.
    paths = list(dict.fromkeys([*corpus['own'].values(),
                               *[p[k] for p in corpus['other_pairs'] for k in ('winner', 'loser')],
                               *corpus['unsolved']]))
    try:
        checked = native_check(out, ModuleBundle.h0(), destination/'empty-library', zcode,
                               destination, [Path(p) for p in paths], node)
    except ReplayEvidenceError as exc:
        return {'stage': 'unsupported', 'problems': [str(exc)], 'effectivenessEvaluated': False}
    name = json.loads((out/'patch.json').read_text())['name']
    text = (out/'intervention.txt').read_text().strip()
    records, problems = {}, []
    for path, replay in zip(paths, checked['replay'], strict=True):
        audit = [a for a in replay['interventions'] if a['candidate'] == name]
        for activation in audit:
            effect = activation['effect']
            if effect['kind'] in ('message', 'deny') and effect.get('text', effect.get('reason')) != text:
                problems.append('native message/deny effect differs from intervention.txt')
        records[path] = audit
    def fires(path):
        return [a for a in records[path] if a['occurrence'] != 'startup']
    other = dict.fromkeys(('lose_only', 'win_only', 'both', 'neither'), 0)
    for pair in corpus['other_pairs']:
        w, l = bool(fires(pair['winner'])), bool(fires(pair['loser']))
        other['both' if w and l else 'win_only' if w else 'lose_only' if l else 'neither'] += 1
    own = corpus['own']
    indices = {(e['kind'], e['id']): i for i, e in enumerate(lose['events'])}
    kinds = {'agent_loop': 'step', 'tools': 'tool_allowed', 'observation': 'observation',
             'context_mgmt': 'observation', 'completion': 'completion'}
    lose_fires = [indices[kinds[a['slot']], a['occurrence']] for a in fires(own['lose'])]
    defect = json.loads((out/'defect.json').read_text())
    wrong = defect['wrong_action_steps']
    first = lose_fires[0] if lose_fires else None
    findings = []
    if first is not None and not wrong[0] <= first <= wrong[1]:
        findings.append('first losing-run activation is outside wrong_action_steps')
    result = {'stage': 'replay_reject' if problems else 'replayed', 'problems': problems,
              'other_tasks': other,
              'unsolved': {'fired': sum(bool(fires(p)) for p in corpus['unsolved']), 'n': len(corpus['unsolved'])},
              'lose_activations': records[own['lose']], 'lose_fires': lose_fires, 'first_fire': first,
              'findings': findings, 'bundleDigest': checked['bundleDigest'],
              'gateBuildReplayPassed': True, 'effectivenessEvaluated': False}
    write_json(destination/'candidate-check.json', result)
    return result


def report(result: dict) -> str:
    lines = [f"stage: {result['stage']}", *result['problems']]
    if result['stage'] in ('replayed', 'replay_reject'):
        lines.append('own losing trace activations: ' + json.dumps(result['lose_activations']))
        lines.append('load/replay validation only; task effectiveness was not evaluated')
    return '\n'.join(lines) + '\n'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--corpus', type=Path, required=True)
    p.add_argument('--zcode', type=Path, required=True)
    p.add_argument('--destination', type=Path, required=True)
    p.add_argument('--node', default='node')
    a = p.parse_args()
    result = check(a.out, json.loads(a.corpus.read_text()), a.zcode, a.destination, a.node)
    print(report(result), end='')


if __name__ == '__main__':
    main()
