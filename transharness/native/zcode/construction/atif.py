"""Project only recorded ZCode ATIF facts. Missing fields remain unknown."""
from __future__ import annotations

CONTRACT = 'atif-observable-v1'


def pack_native(run):
    events = sorted(run['events'], key=lambda e: e.get('sequenceNumber', 0))
    calls, results, wires, replay, tools = {}, {}, {}, [], []
    recorded = {t['callId']: t for t in (run.get('evolution') or {}).get('observed', [])}
    denied = {a['occurrence'] for a in (run.get('evolution') or {}).get('audit', [])
              if a['effect']['kind'] == 'deny'}
    for event in events:
        if event['type'] == 'model_request':
            for message in event['payload']['messages']:
                if message.get('role') == 'tool':
                    wires[message['toolCallId']] = message
    step = 0
    for event in events:
        kind, data = event['type'], event['payload']
        if kind == 'turn_started':
            step = 0
        elif kind == 'model_request' and data.get('querySource') == 'main_turn':
            replay.append({'kind': 'step', 'id': event['id'], 'step': step})
            step += 1
        elif kind == 'tool_call_scheduled':
            calls[data['toolCallId']] = data
            if data['toolCallId'] in denied:
                replay.append({'kind': 'tool_allowed', 'id': data['toolCallId'],
                               'name': data['toolName'], 'input': data['input']})
        elif kind == 'tool_call_started':
            call = calls[data['toolCallId']]
            replay.append({'kind': 'tool_allowed', 'id': data['toolCallId'], 'name': call['toolName'], 'input': call['input']})
        elif kind in ('tool_call_result', 'tool_call_error'):
            results[data['toolCallId']] = event
        elif kind == 'tool_batch_complete':
            for cid in data['toolCallIds']:
                if cid in recorded:
                    t = recorded[cid]
                    fact = {k: t[k] for k in ('callId', 'name', 'input', 'success', 'returncode', 'protectedContent')}
                    fact['view'] = t['originalView']
                else:
                    call = calls[cid]
                    result = results.get(cid)
                    payload = result['payload'].get('result') if result and result['type'] == 'tool_call_result' else None
                    wire = wires.get(cid)
                    fact = tool_fact(cid, call['toolName'], call['input'], wire.get('content') if wire else None, payload)
                replay.append({'kind': 'observation', 'id': cid, 'tool': fact, 'protected': fact['protectedContent']})
                tools.append(fact)
        elif kind == 'model_complete' and data.get('querySource') == 'main_turn' and data.get('stopReason') == 'stop' and data.get('toolCallCount') == 0:
            replay.append({'kind': 'completion', 'id': event['id'], 'text': data['content']})
    return {'schemaVersion': 2, 'observationContract': CONTRACT, 'sourceFormat': 'native',
            'events': replay, 'tools': tools, 'nativeEvents': events, 'messages': run.get('messages', []),
            'effectivenessEvaluated': False}


def tool_fact(call_id, name, arguments, content, result=None, protected=None):
    result = result or {}
    command = ((result.get('perf') or {}).get('detail') or {}).get('command') or {}
    code = command.get('exitCode')
    return {'callId': call_id, 'name': name, 'input': arguments,
            'success': result.get('success') if type(result.get('success')) is bool else None,
            'returncode': code if type(code) is int else None,
            'view': content if isinstance(content, str) else None,
            'protectedContent': protected if type(protected) is bool else None}


def pack_atif(atif):
    if atif.get('schema_version') not in ('ATIF-v1.7', 'ATIF-v1.8') or not atif.get('agent', {}).get('name', '').startswith('zcode'):
        raise ValueError('expected a ZCode ATIF-v1.7/v1.8 trajectory')
    final = (atif.get('extra') or {}).get('native_final') or {}
    turn = final.get('turnId')
    agents = [s for s in atif['steps'] if s['source'] == 'agent']
    events, tools, omitted = [], [], []
    # A recorded native final and matching result turn IDs identify the main turn.
    # Other captures (nested agents, retries, summaries) are not invented as main steps.
    complete_count = (final.get('usage') or {}).get('modelRequestCount') == len(agents)
    for ordinal, step in enumerate(agents):
        extra = step.get('extra') or {}
        calls = step.get('tool_calls') or []
        observations = {o['source_call_id']: o for o in (step.get('observation') or {}).get('results', [])}
        if len(observations) != len((step.get('observation') or {}).get('results', [])):
            raise ValueError('duplicate ATIF observation identity')
        native = {cid: (o.get('extra') or {}).get('native_tool_result') for cid, o in observations.items()}
        turns = {n['turn_id'] for n in native.values() if n and n.get('turn_id')}
        terminal = (ordinal == len(agents)-1 and extra.get('complete_transport') is True
                    and extra.get('finish_reason') == 'stop' and not calls
                    and final.get('type') == 'result' and (final.get('projection') or {}).get('status') == 'idle'
                    and step.get('message', '') == final.get('response'))
        main = terminal or bool(turn and turns == {turn}) or extra.get('querySource') == 'main_turn'
        if not main:
            omitted.append({'step_id': step['step_id'], 'reason': 'main-turn attribution unavailable or foreign'})
            continue
        prefix = f"atif:{step['step_id']}"
        evidence = {'step_id': step['step_id'], 'capture_number': extra.get('capture_number')}
        events.append({'kind': 'step', 'id': prefix, 'step': ordinal if complete_count else None,
                       'evidence': evidence})
        for call in calls:
            cid = call['tool_call_id']
            if cid not in observations:
                omitted.append({'step_id': step['step_id'], 'call_id': cid, 'reason': 'no recorded result'})
                continue
            # A requested call can be rejected before execution. Only an actual native
            # completed result establishes its before-execution hook, as in Mini replay.
            if native[cid] and type((native[cid].get('result') or {}).get('success')) is bool:
                events.append({'kind': 'tool_allowed', 'id': cid, 'name': call['function_name'],
                               'input': call['arguments'], 'evidence': evidence})
            else:
                omitted.append({'step_id': step['step_id'], 'call_id': cid, 'reason': 'execution hook unverified'})
        for call in calls:
            cid = call['tool_call_id']
            if cid not in observations:
                continue
            observation = observations[cid]
            meta = observation.get('extra') or {}
            if meta.get('observation_sent_to_model') is not True:
                omitted.append({'step_id': step['step_id'], 'call_id': cid, 'reason': 'model visibility unverified'})
                continue
            fact = tool_fact(cid, call['function_name'], call['arguments'], observation['content'],
                             (native[cid] or {}).get('result'), meta.get('protectedContent'))
            tools.append(fact)
            events.append({'kind': 'observation', 'id': cid, 'tool': fact,
                           'protected': fact['protectedContent'], 'evidence': evidence})
        if terminal:
            events.append({'kind': 'completion', 'id': prefix+':complete', 'text': final['response'], 'evidence': evidence})
    if not events:
        raise ValueError('ATIF has no attributable main-turn events')
    identities = [(e['kind'], e['id']) for e in events]
    if len(identities) != len(set(identities)):
        raise ValueError('duplicate ATIF projected event identity')
    return {'schemaVersion': 2, 'observationContract': CONTRACT, 'sourceFormat': atif['schema_version'],
            'events': events, 'tools': tools, 'atif': atif,
            'messages': [{'role': s['source'], 'content': s.get('message', '')}
                         for s in atif['steps'] if s['source'] in ('system', 'user')],
            'replayCoverage': {'omitted': omitted, 'terminalObserved': any(e['kind'] == 'completion' for e in events),
                               'boundary': 'recorded main-turn events only; unknown facts are null'},
            'effectivenessEvaluated': False}
