import asyncio
from types import SimpleNamespace

from transharness.runtime.terminus_adapter import TerminusInterventions


class NativeHarness:
    def __init__(self):
        self.commands = [SimpleNamespace(keystrokes='printf test', duration_sec=0.1)]

    async def _query_llm(self, chat, prompt, original_instruction='', session=None):
        return prompt

    async def _handle_llm_interaction(self, chat, prompt, original_instruction='', session=None):
        return self.commands, True, 'native feedback', 'analysis', 'plan', {'raw': 'response'}

    async def _execute_commands(self, commands, session):
        return False, 'native terminal output'


class Integrated(TerminusInterventions, NativeHarness):
    pass


def test_empty_adapter_preserves_native_protocol():
    async def exercise():
        agent = Integrated()
        assert await agent._query_llm(None, 'original') == 'original'
        assert (await agent._handle_llm_interaction(None, 'original'))[2] == 'native feedback'
        assert await agent._execute_commands(agent.commands, None) == (False, 'native terminal output')
    asyncio.run(exercise())


def test_intervention_changes_guidance_without_changing_native_parser_feedback():
    class Bridge:
        async def call(self, op, payload):
            if op == 'before_query':
                return {'messages': []}
            if op == 'plan':
                return {'keep_indices': [0], 'denied': [], 'allow_completion': False,
                        'completion_messages': [{'role': 'user', 'content': 'Check the requirement.'}]}
            return {'output': payload['output'], 'returncode': None, 'messages': []}
    async def exercise():
        agent = Integrated(event_bridge=Bridge())
        commands, complete, feedback, *rest = await agent._handle_llm_interaction(None, 'original')
        assert commands == agent.commands and complete is False
        assert feedback == 'native feedback' and rest[-1] == {'raw': 'response'}
        assert 'Check the requirement.' in await agent._query_llm(None, 'original')
        assert await agent._query_llm(None, 'original') == 'original'
        assert await agent._execute_commands(commands, None) == (False, 'native terminal output')
    asyncio.run(exercise())
