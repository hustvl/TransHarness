import json
from pathlib import Path
import subprocess

import pytest

from transharness.data.materialize import materialize


def test_materialize_pins_revision_without_touching_checkout(tmp_path):
    repo = tmp_path / 'upstream'
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()
    git('init', '-q')
    task = repo / 'datasets/source/task-a'
    task.mkdir(parents=True)
    (task/'task.toml').write_text('version = "1.0"\n')
    (task/'instruction.md').write_text('Solve the original source task.\n')
    git('add', '.')
    git('-c', 'user.name=Release test', '-c', 'user.email=test@example.invalid',
        'commit', '-qm', 'Source fixture')
    revision = git('rev-parse', 'HEAD')
    (task/'instruction.md').write_text('Uncommitted local edit must be ignored.\n')
    manifest = tmp_path/'tasks.json'
    manifest.write_text(json.dumps({'tasks': [dict(name='task-a', git_commit_id=revision,
                                                  registry_path='datasets/source/task-a')]}))
    output = tmp_path/'export'
    result = materialize(manifest, repo, output)
    assert result['tasks'] == 1 and result['files'] == 2
    assert (output/'task-a/instruction.md').read_text() == 'Solve the original source task.\n'
    assert (task/'instruction.md').read_text() == 'Uncommitted local edit must be ignored.\n'
    with pytest.raises(FileExistsError):
        materialize(manifest, repo, output)


def test_materialize_rejects_unsafe_task_name(tmp_path):
    manifest = tmp_path/'tasks.json'
    manifest.write_text(json.dumps({'tasks': [dict(name='../escape', git_commit_id='a'*40,
                                                  registry_path='datasets/source/task-a')]}))
    with pytest.raises(ValueError, match='Unsafe task path'):
        materialize(manifest, tmp_path, tmp_path/'export')
