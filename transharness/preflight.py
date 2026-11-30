"""Check local runtime requirements before any paid model requests."""
import argparse
import importlib
from importlib.metadata import version
import json
from pathlib import Path
import shutil
import subprocess
import tomllib

from transharness.evaluation.launch import safe_bundle


def check_tasks(root: Path):
    tasks = sorted(root.glob('*/task.toml'))
    if not tasks:
        raise ValueError('No task definitions found')
    for config in tasks:
        d = tomllib.loads(config.read_text())
        required = ['instruction.md', 'tests/test.sh']
        if not d.get('environment', {}).get('docker_image'):
            required.append('environment/Dockerfile')
        for name in required:
            if not (config.parent / name).is_file():
                raise ValueError(f'Missing task file: {config.parent.name}/{name}')
    return len(tasks)


def check(*, runner=None, config=None, tasks=None, bundle=None, docker_image=None):
    report = {}
    for package, expected in [('mini-swe-agent', '2.4.6'), ('litellm', '1.105.1')]:
        actual = version(package)
        if actual != expected:
            raise ValueError(f'{package}: expected {expected}, found {actual}')
        report[package] = actual
    if tasks:
        report['tasks'] = check_tasks(tasks)
    if bundle:
        safe_bundle(bundle)
        report['bundle_integrity'] = 'passed'
    if runner:
        if not shutil.which(runner):
            raise ValueError(f'{runner} executable is not installed or not on PATH')
        module = importlib.import_module(f'{runner}.models.job.config')
        if config:
            data = json.loads(config.read_text())
            module.JobConfig.model_validate(data)
            for agent in data.get('agents', []):
                path = agent.get('import_path')
                if path:
                    name, cls = path.split(':')
                    getattr(importlib.import_module(name), cls)
        report['runner'] = runner
    if docker_image:
        if not shutil.which('docker'):
            raise ValueError('Docker is not installed or not on PATH')
        subprocess.run(['docker', 'image', 'inspect', docker_image],
                       check=True, capture_output=True, timeout=15)
        report['worker_image'] = docker_image
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runner', choices=['pier', 'harbor'])
    parser.add_argument('--config', type=Path)
    parser.add_argument('--tasks', type=Path)
    parser.add_argument('--bundle', type=Path)
    parser.add_argument('--docker-image')
    args = parser.parse_args()
    try:
        result = check(**vars(args))
    except Exception as exc:
        parser.exit(1, f'Preflight failed: {type(exc).__name__}: {exc}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
