"""Freeze and launch a benchmark job from an explicit runner configuration."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess


def safe_bundle(path: Path):
    root=path.resolve(strict=True)
    metadata=json.loads((root/'bundle.json').read_text())
    if not any(metadata.get(k) for k in ('plugin_sha256', 'files', 'files_sha256')):
        raise ValueError('Bundle has no policy integrity manifest')
    for prefix,key in [('', 'plugin_sha256'),('', 'files'),('', 'files_sha256'),('code','code_sha256')]:
        for name,expected in metadata.get(key,{}).items():
            source=(root/prefix/name).resolve(strict=True)
            if not source.is_relative_to(root):
                raise ValueError('Bundle member escapes its root')
            if hashlib.sha256(source.read_bytes()).hexdigest()!=expected:
                raise ValueError(f'Bundle member changed: {name}')
    return metadata


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runner',choices=['pier','harbor'],required=True)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--tasks',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--attempts',type=int,default=3)
    parser.add_argument('--concurrency',type=int,default=1)
    parser.add_argument('--bundle',type=Path)
    parser.add_argument('--run',action='store_true',help='Launch the job; otherwise only validate and write the configuration')
    args=parser.parse_args()
    print(json.dumps(launch(args)))


def launch(args):
    if args.attempts<1 or args.concurrency<1:raise ValueError('attempts and concurrency must be positive')
    root=args.output.resolve()
    if root.exists():raise FileExistsError(root)
    tasks=args.tasks.resolve(strict=True)
    names=sorted(p.parent.name for p in tasks.glob('*/task.toml'))
    if not names:raise ValueError('no benchmark tasks found')
    config=args.config if isinstance(args.config, dict) else json.loads(args.config.read_text())
    if len(config.get('agents', [])) != 1:
        raise ValueError('Specify exactly one agent per job')
    def check_secrets(x):
        if isinstance(x,dict):
            for k,v in x.items():
                if k.lower().replace('_','').replace('-','') in {'apikey','accesstoken','authorization','password'} and v:
                    raise ValueError('Use environment variables for credentials; do not put secrets in job configs')
                check_secrets(v)
        elif isinstance(x,list):
            for v in x:check_secrets(v)
    check_secrets(config)
    config.update(job_name=root.name,jobs_dir=str(root/'jobs'),n_attempts=args.attempts,
                  n_concurrent_trials=args.concurrency,datasets=[{'path':str(tasks),'task_names':names}])
    if args.bundle:
        metadata = safe_bundle(args.bundle)
        harness = getattr(args, 'harness', None)
        if harness and metadata.get('harness', 'mini-swe') != harness:
            raise ValueError(f'Expected a {harness} collection')
        if config['agents'][0].get('import_path', '').endswith(':TransHarnessMiniAgent'):
            if metadata.get('harness', 'mini-swe') != 'mini-swe':
                raise ValueError('This agent requires a Mini-SWE bundle')
            if 'mini_bundle.py' not in metadata.get('code_sha256', {}):
                raise ValueError('Mini-SWE collection is missing its exported runtime')
        if config['agents'][0].get('import_path', '').endswith(':TransHarnessQwenAgent'):
            config['agents'][0].setdefault('kwargs', {})['bundle_path'] = str(args.bundle.resolve())
        elif config['agents'][0].get('import_path', '').endswith(':TransHarnessTerminusAgent'):
            if metadata.get('harness') != 'terminus-2':
                raise ValueError('This agent requires a Terminus 2 bundle')
            config['agents'][0].setdefault('kwargs', {})['bundle_path'] = str(args.bundle.resolve())
        elif config['agents'][0].get('import_path', '').endswith(':TransHarnessDeepSeekAgent'):
            mount = '/opt/transharness-dsh-policies'
            config['agents'][0].setdefault('kwargs', {})['bundle_mount'] = mount
            config.setdefault('environment', {}).setdefault('mounts', []).append(
                {'type': 'bind', 'source': str(args.bundle.resolve() / 'runtime'), 'target': mount, 'read_only': True})
        elif 'bundle_mount' not in config['agents'][0].get('kwargs',{}):
            raise ValueError('bundle requires an agent config with an explicit bundle_mount')
        else:
            mount=config['agents'][0]['kwargs']['bundle_mount']
            config.setdefault('environment',{}).setdefault('mounts',[]).append(
                {'type':'bind','source':str(args.bundle.resolve()),'target':mount,'read_only':True})
    elif config['agents'][0].get('import_path', '').endswith(':TransHarnessTerminusAgent'):
        raise ValueError('The evolved Terminus 2 agent requires --bundle')
    if args.runner=='pier':
        from pier.models.job.config import JobConfig
        from .pier_mounts import ensure_trial_logs

        mounts = config.get('environment', {}).get('mounts')
        if mounts:
            ensure_trial_logs(mounts)
    else:
        from harbor.models.job.config import JobConfig
    JobConfig.model_validate(config)
    root.mkdir(parents=True)
    frozen=root/'config.json';frozen.write_text(json.dumps(config,indent=2)+'\n')
    (root/'inputs.json').write_text(json.dumps({'tasks':names,'config_sha256':hashlib.sha256(frozen.read_bytes()).hexdigest()},indent=2)+'\n')
    if args.run:
        subprocess.run([args.runner,'run','-c',str(frozen),'--yes'],check=True)
    return {'tasks':len(names),'attempts':args.attempts,'configuration':str(frozen),'launched':args.run,
            'job':str(root/'jobs'/root.name)}


if __name__=='__main__':
    main()
