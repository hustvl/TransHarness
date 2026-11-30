"""Exercise the documented pairing-to-construction path without model calls."""
import json
from pathlib import Path

import pytest

from transharness.evolution.pairing import prepare as pair
from transharness.evolution.session import prepare as construct


def test_pairing_and_construction_preserve_source_members(tmp_path):
    archive = tmp_path / 'archive'
    archive.mkdir()
    task = 'instance_owner__project-' + 'a' * 40
    rows = []
    for trial, reward, role in [('win', 1, 'canonical'), ('lose', 0, 'canonical'),
                                 ('old', 0, 'replaced')]:
        record = archive / 'records' / trial
        record.mkdir(parents=True)
        (record / 'trajectory.json').write_text(json.dumps({
            'schema_version': 'ATIF-v1.7', 'steps': []}))
        (record / 'run-settings.json').write_text('{}')
        rows.append(dict(task=task, trial=trial, reward=reward, overlay_role=role,
                         path=f'records/{trial}/trajectory.json'))
    (archive / 'index.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    settings = tmp_path / 'settings.json'
    settings.write_text(json.dumps({'model_config': {'model_name': 'example/model'}}))
    selection = tmp_path / 'pairs'
    summary = pair(archive, selection, settings)
    assert summary['mixed_tasks'] == summary['all_pairs'] == 1
    run = tmp_path / 'construction'
    result = construct(run, ['pair-0001'], selection=selection, archive=archive)
    assert result['archive_records']['canonical'] == 2
    assert result['endpoint'] is None
    corpus = json.loads((run / 'pair-0001/checker-corpus.json').read_text())
    assert corpus['own']['win'] != corpus['own']['lose']
    assert len(list((run / 'corpus').rglob('trajectory.json'))) == 2
    assert json.loads((run / 'baseline-settings.json').read_text()) == json.loads(settings.read_text())
    with pytest.raises(FileExistsError):
        pair(archive, selection, settings)


def test_pairing_rejects_archive_escape(tmp_path):
    archive = tmp_path / 'archive'
    archive.mkdir()
    (tmp_path / 'outside.json').write_text('{}')
    (tmp_path / 'run-settings.json').write_text('{}')
    rows = [dict(task='task', trial=t, reward=r, path='../outside.json')
            for t, r in [('win', 1), ('lose', 0)]]
    (archive / 'index.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    with pytest.raises(ValueError, match='escapes'):
        pair(archive, tmp_path / 'pairs', tmp_path / 'run-settings.json')


def test_generated_tools_have_complete_imports(tmp_path):
    import os
    import subprocess
    import sys
    from transharness.evolution.session import write_tools
    tools = tmp_path / 'tools'
    write_tools(tools)
    env = {**os.environ, 'PYTHONPATH': str(tools / 'lib')}
    for name, module in [('traj', 'transharness.evolution.traj'),
                         ('patchcheck', 'transharness.runtime.patchcheck')]:
        assert f'-m {module}' in (tools / name).read_text()
        result = subprocess.run([sys.executable, '-m', module, '--help'],
                                env=env, cwd=tmp_path, capture_output=True, text=True, timeout=15)
        assert result.returncode == 0, result.stderr


def test_batch_concurrency_errors_before_model_setup(tmp_path):
    import subprocess
    import sys
    for module in ['session', 'selection']:
        result = subprocess.run([sys.executable, '-m', f'transharness.evolution.{module}',
                                 '--root', str(tmp_path/'run'), '--batch', '-1'],
                                capture_output=True, text=True, timeout=15)
        assert result.returncode != 0
        assert 'positive concurrency' in result.stderr
