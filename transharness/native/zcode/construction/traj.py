"""Paged reader for native trace pairs; indices refer to recorded replay events."""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pair', type=Path, required=True)
    p.add_argument('command', choices=['task', 'list', 'show', 'grep', 'dump'])
    p.add_argument('side', nargs='?', choices=['win', 'lose'])
    p.add_argument('value', nargs='?')
    p.add_argument('--from', dest='start', type=int, default=0)
    p.add_argument('--skip', type=int, default=0)
    p.add_argument('--limit', type=int, default=10000)
    p.add_argument('--part', choices=['event', 'messages', 'nativeEvents', 'atif', 'coverage'], default='event')
    a = p.parse_args()
    pair = json.loads(a.pair.read_text())
    trace = pair['winner' if a.side == 'win' or a.command == 'task' else 'loser']
    events = trace['events']
    if a.command == 'task':
        # ZCode's persisted MessageWithParts and recorded provider wire messages
        # are explicit schemas; keep their text/parts intact.
        value = [m for m in trace['messages']
                 if (m['info']['role'] if 'info' in m else m['role']) == 'user']
    elif a.command == 'list':
        value = [{'index': i, 'kind': e['kind'], 'id': e['id']} for i, e in enumerate(events)][a.start:a.start+40]
    elif a.command == 'show':
        value = events[int(a.value)] if a.part == 'event' else trace['replayCoverage' if a.part == 'coverage' else a.part]
        if a.part == 'event' and 'atif' in trace:
            step_id = value.get('evidence', {}).get('step_id')
            value = {'event': value, 'atif_step': next((s for s in trace['atif']['steps'] if s['step_id'] == step_id), None)}
    elif a.command == 'grep':
        value = [{'index': i, 'event': e} for i, e in enumerate(events) if re.search(a.value, json.dumps(e), re.I)]
    else:
        print(json.dumps(trace, indent=2, ensure_ascii=False))
        return
    text = json.dumps(value, indent=2, ensure_ascii=False)
    print(text[a.skip:a.skip+a.limit])
    if len(text) > a.skip+a.limit:
        print(f'\nContinue with --skip {a.skip+a.limit}; {len(text)} characters total.')


if __name__ == '__main__':
    main()
