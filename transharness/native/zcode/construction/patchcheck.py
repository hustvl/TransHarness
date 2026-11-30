"""Host-owned bounded checks, with an exchange-only client inside native sessions."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import re
import threading
import time
import uuid
from transharness.native.zcode.construction.backend import write_json
from transharness.native.zcode.construction.candidate_check import check, report


class Checks:
    def __init__(self, phase: Path, host: Path, zcode: Path, node: str, limit: int):
        self.phase, self.host, self.zcode, self.node = phase, host, zcode, node
        self.limit, self.used = limit, 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.error = None

    def answer(self, identifier: str):
        from transharness.native.zcode.construction.session import snapshot
        if not re.fullmatch(r'[a-f0-9]{32}', identifier):
            raise ValueError('invalid patchcheck request ID')
        destination = self.host/identifier
        destination.mkdir(parents=True)
        if self.used >= self.limit:
            result = {'stage': 'check_limit', 'problems': [f"this session's {self.limit} counted checks are used up"]}
        else:
            try:
                snapshot(self.phase/'out', destination/'candidate')
                result = check(destination/'candidate', json.loads((self.phase/'tools/checker.json').read_text()),
                               self.zcode, destination/'checked', self.node)
            except Exception as exc:
                result = {'stage': 'checker_error', 'problems': [f'{type(exc).__name__}: {exc}']}
            if result['stage'] not in ('incomplete', 'no_transferable_defect'):
                self.used += 1
        write_json(destination/'result.json', result)
        text = report(result)
        # Only sanitized feedback is visible in the session; counter/results stay on host.
        (self.phase/'checks'/f'{identifier}.txt').write_text(text)
        temporary = self.phase/'exchange'/f'.{identifier}.tmp'
        with temporary.open('x') as file:
            file.write(text)
        temporary.replace(self.phase/'exchange'/f'{identifier}.response')
        return result

    def serve(self):
        seen = set()
        try:
            while not self.stop.wait(.2):
                for request in sorted((self.phase/'exchange').glob('*.request')):
                    identifier = request.stem
                    if identifier not in seen:
                        seen.add(identifier)
                        self.answer(identifier)
        except Exception as exc:
            self.error = f'{type(exc).__name__}: {exc}'


def main(phase: Path):
    parser = argparse.ArgumentParser(description='Ask the host checker; only own-loser feedback is returned.')
    parser.add_argument('--wait', metavar='REQUEST_ID')
    args = parser.parse_args()
    identifier = args.wait or uuid.uuid4().hex
    if not re.fullmatch(r'[a-f0-9]{32}', identifier):
        parser.error('invalid request ID')
    exchange = phase/'exchange'
    if not args.wait:
        (exchange/f'{identifier}.request').write_text('{}\n')
    deadline = time.monotonic()+20
    while time.monotonic() < deadline:
        response = exchange/f'{identifier}.response'
        if response.is_file():
            print(response.read_text(), end='')
            return
        time.sleep(.2)
    print(f'pending check: run python3 tools/patchcheck.py --wait {identifier}')
