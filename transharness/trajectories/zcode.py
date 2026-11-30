"""Pinned ZCode0.17.1 native ATIF reader; call-ID joins, no historical execution."""
import argparse
import json
from pathlib import Path
import re


def read(path):
    path=Path(path);d=json.loads(path.read_text())
    identity = d.get('schema_version'), d.get('agent', {}).get('name')
    if identity not in {('ATIF-v1.8', 'zcode'), ('ATIF-v1.7', 'zcode-evolution')}:
        raise ValueError('Expected a supported native ZCode trajectory')
    instruction=path.parent/'instruction.md'
    if instruction.exists():d['_transharness_task_instruction']=instruction.read_text()
    return d


def task_text(trajectory):
    if '_transharness_task_instruction' not in trajectory:raise ValueError('Exact original task instruction required')
    return trajectory['_transharness_task_instruction']


def steps(trajectory):
    result=[];agents=[s for s in trajectory['steps'] if s['source']=='agent']
    native_final=trajectory.get('extra',{}).get('native_final') or {}
    for model_step,step in enumerate(agents):
        calls=step.get('tool_calls') or []
        observations=(step.get('observation') or {}).get('results') or []
        by_id={}
        for obs in observations:
            cid=obs['source_call_id']
            if cid in by_id:raise ValueError('Duplicate native result ID')
            by_id[cid]=obs
        ids=[c['tool_call_id'] for c in calls]
        if len(set(ids))!=len(ids) or set(by_id)-set(ids):raise ValueError('Invalid native call/result identity')
        public_native = trajectory['agent']['name'] == 'zcode-evolution'
        stopped = ((step.get('extra') or {}).get('stopReason') == 'stop' if public_native else
                   native_final.get('type') == 'result' and native_final.get('response') == step.get('message'))
        completion = not calls and step is agents[-1] and stopped
        for call in calls or [None]:
            obs=by_id.get(call['tool_call_id']) if call else None
            content=obs.get('content','') if obs else ''
            if not isinstance(content,str):raise ValueError('Nontext tool result requires explicit reader')
            metadata = (obs or {}).get('extra') or {}
            native = metadata.get('native_tool_result') or {}
            native_result = metadata.get('nativeResult') or native.get('result') or {}
            perf=(native_result.get('perf') or {}).get('detail') or {}
            command=perf.get('command') or {}
            rc = metadata.get('returncode', command.get('exitCode')) if call and call['function_name'] == 'Bash' else None
            if rc is not None and type(rc) is not int:raise ValueError('Invalid recorded exit code')
            success = metadata.get('success', native_result.get('success'))
            # Non-shell success is explicit native handler success, not an invented shell exit code.
            result.append(dict(index=len(result),model_step=model_step,atif_step=step['step_id'],
                tool=call['function_name'] if call else 'native_feedback',
                args=dict(call['arguments'],task_complete_proposed=False) if call else dict(task_complete_proposed=completion),
                call_id=call['tool_call_id'] if call else None,observation=content,returncode=rc,
                native_handler_success=success,exception_info='' if success is not False else 'Native tool handler reported failure',
                not_executed=obs is None,reasoning=step.get('reasoning_content') or '',text=step.get('message') or '',
                has_reconstructable_native_action_events=bool(call),
                observation_sent_to_model=metadata.get('observedByModel', metadata.get('observation_sent_to_model'))))
    return result


def replay(runtime,trajectory):
    from transharness.trajectories.replay import replay as native_replay
    return native_replay(runtime,trajectory,steps,'zcode')


def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['task','list','show','grep','dump']);p.add_argument('run',nargs='?',choices=['win','lose'],default='lose');p.add_argument('items',nargs='*');p.add_argument('--pair',type=Path,default=Path('/work/pair'));p.add_argument('--from',dest='start',type=int,default=0);p.add_argument('--to',dest='end',type=int);a=p.parse_args()
    d=read(a.pair/a.run/'trajectory.json')
    if a.command=='task':print(task_text(d));return
    if a.command=='dump':print(json.dumps(d,ensure_ascii=False,indent=2));return
    for row in steps(d):
        i=row['index']
        if a.command=='list' and a.start<=i and (a.end is None or i<=a.end):print(f"[{i}] model={row['model_step']} atif={row['atif_step']} {row['tool']} rc={row['returncode']} {str(row['args'])[:180]}")
        elif a.command=='show' and int(a.items[0])<=i<=(int(a.items[1]) if len(a.items)>1 else int(a.items[0])):print(json.dumps(row,ensure_ascii=False,indent=2))
        elif a.command=='grep':
            for key in ['args','observation','reasoning','text']:
                for line in str(row[key]).splitlines():
                    if re.search(a.items[0],line,re.I):print(f'[{i}] {key}: {line}')


if __name__=='__main__':main()
