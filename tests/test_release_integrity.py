"""Release-specific checks for model-free packaging and source preparation."""
import hashlib
import json
from pathlib import Path

import pytest

from transharness.evaluation.export_bundle import export
from transharness.evaluation.launch import safe_bundle
from transharness.runtime.check import load_plugin, static_gate

POLICIES=Path(__file__).resolve().parents[1]/'policies'


@pytest.mark.parametrize('manifest',[p for p in sorted(POLICIES.glob('*/*/bundle.json')) if 'slots' in json.loads(p.read_text()) and json.loads(p.read_text()).get('harness') != 'qwen-code'])
def test_frozen_policy_hashes_and_contract(manifest):
    metadata=safe_bundle(manifest.parent)
    names=[]
    for slot,files in metadata['slots'].items():
        for relative in files:
            p=manifest.parent/relative
            assert not static_gate(p.read_text())
            plugin=load_plugin(p)
            assert plugin.slot==slot
            names.append(plugin.name)
    assert len(names)==len(set(names))


def test_native_deepseek_policy_hashes():
    root=POLICIES/'deepseek-flash-1017/deepseek-harness'
    manifest=json.loads((root/'bundle.json').read_text())
    assert sum(map(len,manifest['modules'].values()))==8
    for path,expected in manifest['files'].items():
        assert hashlib.sha256((root/path).read_bytes()).hexdigest()==expected
    import yaml
    patch = root / manifest['runtime_patch']
    for operation in yaml.safe_load(patch.read_text()):
        for module in operation['insert']:
            assert (patch.parent / module['name']).is_file()


def test_native_zcode_policy_hashes():
    root=POLICIES/'glm-flash/zcode'
    manifest=json.loads((root/'bundle.json').read_text())
    assert sum(map(len,manifest['modules'].values()))==2
    for path,expected in manifest['files'].items():
        assert hashlib.sha256((root/path).read_bytes()).hexdigest()==expected


def test_export_is_self_contained_and_refuses_overwrite(tmp_path):
    source=POLICIES/'deepseek-flash-1017/mini-swe'
    output=tmp_path/'bundle'
    metadata=export(source,output)
    assert len(metadata['plugin_sha256'])==7
    assert (output/'code/mini_bundle.py').is_file()
    with pytest.raises(FileExistsError):export(source,output)
    first=next(iter(metadata['plugin_sha256']))
    with (output/first).open('a') as f:f.write('\n# changed\n')
    with pytest.raises(ValueError):safe_bundle(output)


def test_bundle_rejects_path_escape(tmp_path):
    outside=tmp_path/'outside.py';outside.write_text('x=1\n')
    root=tmp_path/'bundle';root.mkdir()
    (root/'bundle.json').write_text(json.dumps({'plugin_sha256':{'../outside.py':hashlib.sha256(outside.read_bytes()).hexdigest()}}))
    with pytest.raises(ValueError):safe_bundle(root)


def test_mini_export_rejects_native_event_profile(tmp_path):
    with pytest.raises(ValueError, match='matching native'):
        export(POLICIES/'deepseek-flash-1017/terminus-2', tmp_path/'wrong-adapter')
    assert not (tmp_path/'wrong-adapter').exists()


def test_terminus_controller_preserves_native_unknown_returncode():
    from transharness.runtime import api
    from transharness.runtime.terminus_controller import EventController, load_runtime
    controller = EventController(api, load_runtime(POLICIES/'deepseek-flash-1017/terminus-2'))
    controller.dispatch('before_query', {})
    command = {'keystrokes': 'printf test\n', 'duration': 0.1}
    result = controller.dispatch('plan', {'commands': [command], 'task_complete': False})
    assert result['keep_indices'] == [0]
    observed = controller.dispatch('observe', {'commands': [command], 'output': 'test', 'timeout': False})
    assert observed['returncode'] is None and observed['output'] == 'test'
    completion = controller.dispatch('plan', {'commands': [], 'task_complete': True})
    assert completion['completion_messages']
    assert completion['allow_completion'] is False
