"""Terminus 2 event controller for ordered TransHarness policies."""
import argparse
import json
from pathlib import Path
import sys

from transharness.runtime import api
from transharness.runtime.check import load_plugin
from transharness.evaluation.launch import safe_bundle


def load_runtime(bundle):
    root = Path(bundle)
    manifest = safe_bundle(root)
    order = manifest['policy_order']
    if len(order) != len(set(order)) or set(order) != set(manifest['plugin_sha256']):
        raise ValueError('Policy order must contain every verified policy exactly once')
    runtime = api.Runtime(tuple(load_plugin(root / path) for path in order), shared_slots=True)
    if runtime.extra_tools:
        raise api.ContractError('Native Terminus 2 accepts command denial, not additional tool schemas')
    return runtime


class EventController:
    def __init__(self,api,runtime):self.api=api;self.runtime=runtime
    def dispatch(self,op,payload):
        r=self.runtime;before=len(r.activations)
        if op=='before_query':
            messages=[]
            if not r.started:
                r.started=True;messages.extend(r.messages('agent_loop',r.event('session_start')))
            r.model_step+=1;messages.extend(r.messages('agent_loop',r.event('before_query')))
            result=dict(messages=messages)
        elif op=='plan':
            keep=[];denied=[]
            for i,command in enumerate(payload['commands']):
                r.action_step+=1
                event=r.event('before_action',tool_step=r.action_step,tool='bash_command',args=command)
                reason=r.deny(event)
                if reason:denied.append(dict(index=i,reason=reason))
                else:keep.append(i)
            messages=r.messages('completion',r.event('before_submit')) if payload['task_complete'] else []
            result=dict(keep_indices=keep,denied=denied,completion_messages=messages,allow_completion=not messages)
        elif op=='observe':
            # Native tmux reports an aggregate screen, not shell exit codes.
            # Never infer returncode0 or attach shared output to each command.
            content,extra=r.observe('terminal_batch',{'commands':payload['commands']},payload['output'],None,'TimeoutError' if payload['timeout'] else '')
            if content!=payload['output'] or extra:raise self.api.ContractError('Unknown native command status cannot be rewritten or relabeled successful')
            result=dict(output=content,messages=extra,returncode=None)
        else:raise ValueError('Unknown fixed event operation')
        result['activations']=r.activations[before:];return result



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    args = parser.parse_args()
    controller = EventController(api, load_runtime(args.bundle))
    for raw in sys.stdin.buffer:
        if len(raw) > 16777216:
            raise ValueError('Oversized event frame')
        request = json.loads(raw)
        answer = controller.dispatch(request['op'], request.get('payload', {}))
        print(json.dumps(answer, ensure_ascii=False, allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
