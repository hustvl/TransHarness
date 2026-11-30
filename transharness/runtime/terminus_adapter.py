"""Empty target delegates exactly; candidate bridge stays outside the model host."""
import json


class TerminusInterventions:
    def __init__(self,*args,event_bridge=None,**kwargs):
        self.event_bridge=event_bridge
        self.pending_notes=[]
        super().__init__(*args,**kwargs)

    @staticmethod
    def _notes(messages):
        notes=[]
        for message in messages:
            assert message['role']=='user' and isinstance(message['content'],str)
            extra=message.get('extra',{})
            notes.append('[THE '+str(extra.get('mini_evo_plugin',''))+' / '+str(extra.get('mini_evo_slot',''))+']\n'+message['content'])
        return notes

    async def _query_llm(self,chat,prompt,original_instruction='',session=None):
        if self.event_bridge is None:return await super()._query_llm(chat,prompt,original_instruction,session)
        response=await self.event_bridge.call('before_query',{})
        notes=self.pending_notes+self._notes(response['messages'])
        self.pending_notes=[]
        actual=prompt+('\n\n'+'\n\n'.join(notes) if notes else '')
        return await super()._query_llm(chat,actual,original_instruction,session)

    async def _handle_llm_interaction(self,chat,prompt,original_instruction='',session=None):
        value=await super()._handle_llm_interaction(chat,prompt,original_instruction,session)
        if self.event_bridge is None:return value
        commands,complete,feedback,analysis,plan,llm_response=value
        public=[dict(keystrokes=c.keystrokes,duration=c.duration_sec) for c in commands]
        result=await self.event_bridge.call('plan',dict(commands=public,task_complete=complete))
        keep=result['keep_indices'];assert all(type(i) is int and 0<=i<len(commands) for i in keep) and keep==sorted(set(keep))
        notes=[x['reason'] for x in result['denied']]+self._notes(result['completion_messages'])
        self.pending_notes.extend(notes)
        # Native feedback containing ERROR: takes the parser-error path.
        # Deliver plugin text at the next query without changing parser feedback.
        # Rejected command proposals remain in the original model response and
        # activation journal; native tool_calls list only commands actually sent.
        return [commands[i] for i in keep],complete and result['allow_completion'],feedback,analysis,plan,llm_response

    async def _execute_commands(self,commands,session):
        value=await super()._execute_commands(commands,session)
        if self.event_bridge is None:return value
        timeout,output=value
        result=await self.event_bridge.call('observe',dict(commands=[dict(keystrokes=c.keystrokes,duration=c.duration_sec) for c in commands],timeout=timeout,output=output))
        assert result['output']==output and result['returncode'] is None and not result['messages']
        return value
