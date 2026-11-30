"""Run native policy events in a separate credential-free Docker worker."""
import asyncio
import json
import os
from pathlib import Path
import uuid

from transharness.evaluation.launch import safe_bundle


class DockerEventBridge:
    def __init__(self, bundle: Path, logs: Path, image='transharness-worker:latest',
                 harness='terminus-2'):
        self.bundle = bundle.resolve(strict=True)
        controllers = {'terminus-2': 'transharness.runtime.terminus_controller'}
        if harness not in controllers or safe_bundle(self.bundle).get('harness') != harness:
            raise ValueError('Policy collection does not match the native harness')
        self.controller = controllers[harness]
        self.logs, self.image = logs, image
        self.process = None
        self.closed = False
        self.lock = asyncio.Lock()
        self.container_name = 'transharness-' + uuid.uuid4().hex
        self.stderr = None

    async def start(self):
        self.logs.mkdir(parents=True, exist_ok=False)
        self.stderr = (self.logs / 'worker.stderr').open('wb')
        package = Path(__file__).resolve().parents[1]
        command = ['docker', 'run', '--rm', '--pull=never', '--name', self.container_name,
                   '--network=none', '--read-only', '--cpus=0.25', '--memory=128m',
                   '--pids-limit=64', '--cap-drop=ALL', '--security-opt=no-new-privileges',
                   '--user', f'{os.getuid()}:{os.getgid()}',
                   '--tmpfs', '/tmp:rw,noexec,nosuid,size=16777216',
                   '--mount', f'type=bind,src={package},dst=/opt/transharness/transharness,readonly',
                   '--mount', f'type=bind,src={self.bundle},dst=/bundle,readonly',
                   '-e', 'PYTHONPATH=/opt/transharness', '-e', 'PYTHONDONTWRITEBYTECODE=1',
                   '-i', self.image, 'python3', '-m', self.controller,
                   '--bundle', '/bundle']
        self.process = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=self.stderr, limit=16777216)

    async def call(self, op, payload):
        async with self.lock:
            if self.closed:
                raise RuntimeError('Policy worker is closed')
            if self.process is None:
                await self.start()
            raw = (json.dumps({'op': op, 'payload': payload}, allow_nan=False)+'\n').encode()
            if len(raw) > 16777216:
                raise ValueError('Native event exceeds the worker frame limit')
            self.process.stdin.write(raw)
            await self.process.stdin.drain()
            line = await asyncio.wait_for(self.process.stdout.readline(), timeout=60)
            if not line:
                raise RuntimeError('Policy worker stopped; inspect worker.stderr')
            response = json.loads(line)
            with (self.logs / 'events.jsonl').open('a') as f:
                f.write(json.dumps({'request': {'op': op, 'payload': payload}, 'response': response})+'\n')
            return response

    async def close(self):
        if self.closed:
            return
        self.closed = True
        if self.process is None:
            return
        try:
            if not self.process.stdin.is_closing():
                self.process.stdin.close()
            await asyncio.wait_for(self.process.wait(), timeout=20)
            if self.process.returncode:
                raise RuntimeError('Policy worker exited with an error; inspect worker.stderr')
        finally:
            # This unique name belongs only to this bridge's new worker.
            cleanup = await asyncio.create_subprocess_exec('docker', 'rm', '-f', self.container_name,
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(cleanup.wait(), timeout=20)
            if self.process.returncode is None:
                self.process.kill()
                await self.process.wait()
            if self.stderr:
                self.stderr.close()
