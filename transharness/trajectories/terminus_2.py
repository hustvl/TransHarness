"""Native ATIF1.8 reader: one shared terminal observation per recorded episode."""
import argparse
import json
from pathlib import Path
import re


def read(path):
    path=Path(path);d=json.loads(path.read_text())
    if d.get('schema_version')!='ATIF-v1.8':raise ValueError('Expected exact pinned native Terminus2 ATIF-v1.8')
    instruction=path.parent/'instruction.md'
    if instruction.exists():d['_transharness_task_instruction']=instruction.read_text()
    return d


def task_text(trajectory):
    if '_transharness_task_instruction' not in trajectory:raise ValueError('Exact original task instruction sidecar required; do not infer it from the harness prompt')
    return trajectory['_transharness_task_instruction']


def steps(trajectory):
    result=[];model_step=0
    for step in trajectory['steps']:
        if step['source']!='agent':continue
        calls=step.get('tool_calls') or [];observations=(step.get('observation') or {}).get('results') or []
        if len(observations)>1:raise ValueError('Native shared terminal observation format changed')
        output=observations[0].get('content','') if observations else ''
        if not isinstance(output,str):raise ValueError('Nontext native terminal output requires explicit format review')
        commands=[];complete=False
        for call in calls:
            name=call['function_name']
            if name=='bash_command':
                args=call['arguments'];assert isinstance(args['keystrokes'],str)
                commands.append(dict(keystrokes=args['keystrokes'],duration=args['duration']))
            elif name=='mark_task_complete':complete=True
            else:raise ValueError('Unsupported native call type '+name)
        if commands and not observations:raise ValueError('Recorded native command batch has no recorded terminal observation')
        result.append(dict(index=len(result),model_step=model_step,atif_step=step['step_id'],tool='terminal_batch' if calls else 'native_feedback',args=dict(commands=commands,task_complete_proposed=complete),call_id=[c['tool_call_id'] for c in calls],observation=output,returncode=None,exception_info='',not_executed=False,reasoning=step.get('reasoning_content') or '',text=step.get('message') or '',shared_output_not_assigned_to_individual_commands=True,has_reconstructable_native_action_events=bool(calls),no_command_feedback_action_event_ambiguity=not calls))
        model_step+=1
    return result


def replay(runtime,trajectory):
    from transharness.trajectories.replay import replay as native_replay
    return native_replay(runtime,trajectory,steps,'terminus2')


def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['task','list','show','grep','dump']);p.add_argument('run',nargs='?',choices=['win','lose'],default='lose');p.add_argument('items',nargs='*');p.add_argument('--pair',type=Path,default=Path('/work/pair'));p.add_argument('--from',dest='start',type=int,default=0);p.add_argument('--to',dest='end',type=int);a=p.parse_args()
    d=read(a.pair/a.run/'trajectory.json')
    if a.command=='task':print(task_text(d));return
    if a.command=='dump':print(json.dumps(d,ensure_ascii=False,indent=2));return
    for row in steps(d):
        i=row['index']
        if a.command=='list' and a.start<=i and (a.end is None or i<=a.end):print(f"[{i}] model={row['model_step']} atif={row['atif_step']} {row['tool']} rc=UNKNOWN {str(row['args'])[:180]}")
        elif a.command=='show' and int(a.items[0])<=i<=(int(a.items[1]) if len(a.items)>1 else int(a.items[0])):print(json.dumps(row,ensure_ascii=False,indent=2))
        elif a.command=='grep':
            for key in ['args','observation','reasoning','text']:
                for line in str(row[key]).splitlines():
                    if re.search(a.items[0],line,re.I):print(f'[{i}] {key}: {line}')


if __name__=='__main__':main()
