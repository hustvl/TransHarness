"""Loss-explicit native events -> ATIF v1.7, without reward or status inference."""
from __future__ import annotations

import json
from typing import Any


def convert(run: dict[str, Any], instruction: str, model: str, reasoning: str) -> dict:
    observation_contract = run.get('observationContract')
    if observation_contract not in (None, 'atif-observable-v1'):
        raise ValueError(f'Unsupported observation contract: {observation_contract}')
    events = sorted(run['events'], key=lambda e: e['sequenceNumber'])
    steps: list[dict] = [{'step_id': 1, 'source': 'user', 'message': instruction}]
    active: dict[tuple[str, str], dict] = {}
    issuers: dict[str, dict] = {}
    observed = {tool['callId']: tool for tool in (run.get('evolution') or {}).get('observed', [])}
    wires = {m['toolCallId']: m for e in events if e['type'] == 'model_request'
             for m in e['payload']['messages'] if m.get('role') == 'tool'}
    network = []
    for event in events:
        data, kind = event['payload'], event['type']
        if kind == 'model_request':
            source = data['querySource']
            key = (event['turnId'], source)
            step = {'step_id': len(steps) + 1, 'source': 'agent', 'timestamp': event['timestamp'],
                    'message': '', 'model_name': data['modelId'], 'reasoning_effort': reasoning,
                    'llm_call_count': 1, 'extra': {'nativeRequestId': event['id'], 'querySource': source, 'providerId': data['providerId']}}
            steps.append(step)
            active[key] = step
        elif kind == 'model_complete':
            step = active[(event['turnId'], data['querySource'])]
            step['message'] = data['content']
            step['extra']['stopReason'] = data['stopReason']
            usage = data['usage']
            metrics = {dst: usage[src] for src, dst in [('inputTokens', 'prompt_tokens'), ('outputTokens', 'completion_tokens'), ('cacheReadTokens', 'cached_tokens')] if isinstance(usage.get(src), int)}
            if 'reasoningTokens' in usage:
                metrics['extra'] = {'reasoning_tokens': usage['reasoningTokens']}
            step['metrics'] = metrics
        elif kind == 'tool_call_scheduled':
            step = active[(event['turnId'], 'main_turn')]
            call = {'tool_call_id': data['toolCallId'], 'function_name': data['toolName'], 'arguments': data['input']}
            step.setdefault('tool_calls', []).append(call)
            issuers[data['toolCallId']] = step
        elif kind in ('tool_call_result', 'tool_call_error'):
            call_id = data['toolCallId']
            step = issuers[call_id]
            extra: dict = {'nativeEventId': event['id'], 'observedByModel': call_id in wires}
            if call_id in observed:
                tool = observed[call_id]
                content = tool['view']
                if observation_contract == 'atif-observable-v1':
                    extra.update({key: tool[key] for key in ('success', 'returncode', 'protectedContent', 'originalView')})
                    # isError belongs to the model's wire message, not ObservedTool.
                    # Absence remains unknown; exit status and textual output are distinct facts.
                    if call_id in wires and 'isError' in wires[call_id]:
                        extra['is_error'] = wires[call_id]['isError']
                    if kind == 'tool_call_result':
                        extra['nativeResult'] = data['result']
                    else:
                        extra['nativeError'] = data['error']
                else:
                    extra.update(success=tool['success'], is_error=tool['isError'], raw=tool['raw'])
            elif kind == 'tool_call_result':
                result = data['result']
                content = result['content']
                extra['success'] = result['success']
                if call_id in wires:
                    extra['is_error'] = wires[call_id]['isError']
            else:
                content = data['error']
                extra.update(success=False, nativeError=data['error'])
            if not isinstance(content, str):
                extra['nativeContent'] = content
                content = json.dumps(content, ensure_ascii=False)
            step.setdefault('observation', {'results': []})['results'].append({'source_call_id': call_id, 'content': content, 'extra': extra})
        elif kind == 'model_network_status':
            network.append({'nativeEventId': event['id'], **data})

    agent_steps = steps[1:]
    metrics: dict = {'total_steps': len(steps)}
    for source, target in [('prompt_tokens', 'total_prompt_tokens'), ('completion_tokens', 'total_completion_tokens'), ('cached_tokens', 'total_cached_tokens')]:
        if all(source in step.get('metrics', {}) for step in agent_steps):
            metrics[target] = sum(step['metrics'][source] for step in agent_steps)
    if agent_steps and all('prompt_tokens' in step.get('metrics', {}) for step in agent_steps):
        metrics['extra'] = {'peak_context_tokens': max(step['metrics']['prompt_tokens'] for step in agent_steps)}
    return {'schema_version': 'ATIF-v1.7', 'session_id': run.get('sessionId'),
            'agent': {'name': 'zcode-evolution', 'version': run['bundleDigest'], 'model_name': model},
            'steps': steps, 'final_metrics': metrics,
            'notes': 'Each agent step is one native logical model_request, including non-main querySource. Internal HTTP retry events are preserved separately. Unknown usage is omitted, not zero-filled. Native events/messages retain the complete provider input and evolution notices.',
            'extra': {'bundleDigest': run['bundleDigest'], 'observationContract': observation_contract, 'failure': run.get('failure'), 'networkEvents': network, 'effectivenessEvaluated': False}}
