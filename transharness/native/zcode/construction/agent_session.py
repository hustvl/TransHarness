"""Native ZCode author/reviewer sessions. Preparation is offline; run is explicit."""
from __future__ import annotations
import json
from pathlib import Path
import subprocess
import os
import shutil

from transharness.native.zcode.construction.backend import HERE, write_json

def run_session(session: Path, frozen_h0: Path, zcode: Path, provider_env: dict[str,str], selection: dict, node: str='node') -> dict:
    config=json.loads((session/'session.json').read_text());config.update({'env':dict(provider_env),'modelSelection':selection})
    # Provider env contains paths, never an API key. Actual credentials remain in the provider-owned private file.
    if any('KEY' in name or 'TOKEN' in name for name in provider_env):raise ValueError('Pass provider config paths, not credential values')
    write_json(session/'run-input.json',config)
    command = [node,str(HERE/'runner.mjs'),'run',str(zcode),str(frozen_h0),str(session/'run-input.json'),str(session/'run.json')]
    # Hide the host corpus/statistics. Candidate/reference inputs are read-only.
    # The provider uses network in this namespace; this is not Mini's key-free tool container.
    runtime = session/'.runtime'
    runtime.mkdir()
    (runtime/'home').mkdir()
    (runtime/'data').mkdir()
    config['database'] = str(runtime/'sessions.sqlite')
    config['eventLog'] = str(runtime/'events.jsonl')
    config['env']['ZCODE_DATA_BASE_DIR'] = str(runtime/'data')
    write_json(session/'run-input.json', config)
    executable = Path(shutil.which(node) or node).resolve()
    sandbox = ['bwrap', '--unshare-user', '--unshare-pid', '--die-with-parent', '--new-session',
               '--clearenv', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp']
    for path in ('/usr', '/bin', '/lib', '/lib64', '/etc'):
        if Path(path).exists(): sandbox += ['--ro-bind', path, path]
    # /etc/resolv.conf 可链接到 /run；仅挂载 /etc 会破坏宿主共享网络的 DNS。
    # 挂载解析器的真实文件，不暴露整个 /run 或改变原生网络策略。
    resolver = Path('/etc/resolv.conf').resolve(strict=True)
    if not resolver.is_relative_to('/etc'):
        sandbox += ['--ro-bind', str(resolver), str(resolver)]
    for path in (zcode, frozen_h0, executable.parent.parent, Path(__file__).resolve().parents[3],
                 session):
        sandbox += ['--ro-bind', str(path), str(path)]
    for value in provider_env.values():
        path = Path(value)
        if not path.is_absolute(): raise ValueError('provider configuration paths must be absolute')
        if path.is_file(): sandbox += ['--ro-bind', str(path), str(path)]
    for path in (runtime, session/'out'):
        sandbox += ['--bind', str(path), str(path)]
    if (session/'exchange').is_dir():
        sandbox += ['--bind', str(session/'exchange'), str(session/'exchange')]
    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy'):
        if name in os.environ: sandbox += ['--setenv', name, os.environ[name]]
    sandbox += ['--setenv', 'HOME', str(runtime/'home'), '--setenv', 'PATH',
                str(executable.parent)+':/usr/local/bin:/usr/bin:/bin',
                '--setenv', 'PYTHONDONTWRITEBYTECODE', '1', '--chdir', str(session)]
    command[0] = str(executable)
    command[-1] = str(runtime/'run.json')
    try:
        subprocess.run([*sandbox, *command], check=True)
    finally:
        if (runtime/'run.json').is_file(): shutil.copyfile(runtime/'run.json', session/'run.json')
    return json.loads((session/'run.json').read_text())

