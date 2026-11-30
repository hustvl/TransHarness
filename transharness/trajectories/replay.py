"""Native event replay with explicit source-reader feedback coordinates.

Runtime plugin inputs/counters remain native. Only returned checker attribution
uses the same row numbering shown by traj; no historical command is executed.
"""


def replay(runtime,data,decode,kind):
    mapping={}
    def emit(source_index,operation):
        before=len(runtime.activations);operation()
        for index in range(before,len(runtime.activations)):mapping[index]=source_index
    emit(-1,lambda:runtime.messages('agent_loop',runtime.event('session_start')))
    rows=decode(data);missing=[];feedback_only=[]
    for model_step in dict.fromkeys(row['model_step'] for row in rows):
        batch=[row for row in rows if row['model_step']==model_step]
        runtime.model_step=model_step
        emit(batch[0]['index'],lambda:runtime.messages('agent_loop',runtime.event('before_query')))
        if kind=='terminus2':
            assert len(batch)==1
            row=batch[0]
            if not row['has_reconstructable_native_action_events']:
                feedback_only.append(row['atif_step']);continue
            commands=row['args']['commands']
            for command in commands:
                runtime.action_step+=1
                emit(row['index'],lambda:runtime.deny(runtime.event('before_action',
                    tool_step=runtime.action_step,tool='bash_command',args=command)))
            if row['args']['task_complete_proposed']:
                emit(row['index'],lambda:runtime.messages('completion',runtime.event('before_submit')))
            # mark_task_complete alone has no terminal observation. An empty
            # fabricated observation must not be inserted into public history.
            if commands:
                emit(row['index'],lambda:runtime.observe('terminal_batch',{'commands':commands},
                    row['observation'],None,row.get('exception_info','')))
            continue
        assert kind == 'zcode'
        for row in batch:
            if row['args'].get('task_complete_proposed'):
                emit(row['index'],lambda:runtime.messages('completion',runtime.event('before_submit')))
            if not row['has_reconstructable_native_action_events']:continue
            runtime.action_step+=1
            args={k:v for k,v in row['args'].items() if k!='task_complete_proposed'}
            emit(row['index'],lambda:runtime.deny(runtime.event('before_action',
                tool_step=runtime.action_step,tool=row['tool'],args=args)))
        for row in batch:
            if not row['has_reconstructable_native_action_events']:continue
            if row['not_executed'] or row.get('observation_sent_to_model') is False:
                missing.append(row['index']);continue
            args={k:v for k,v in row['args'].items() if k!='task_complete_proposed'}
            emit(row['index'],lambda:runtime.observe(row['tool'],args,row['observation'],
                row['returncode'],row['exception_info']))
    activations=[dict(row,runtime_tool_step=row['tool_step'],
        source_tool_step=mapping[index],tool_step=mapping[index])
        for index,row in enumerate(runtime.activations)]
    return dict(steps=len(rows),activations=activations,missing_or_unsent_results=missing,
        feedback_only_steps=feedback_only,unknown_exit_status_preserved=True,
        source_tool_index_explicit=True,public_batch_boundary_no_invented_parallel_order=True,
        open_loop_not_policy_effectiveness=True,no_historical_programs_replayed=True)
