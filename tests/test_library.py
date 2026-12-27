import json
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage
from api import app
from library import EntryInput, EntryUpdate, create_entry, list_entries, update_entry
from agent_models import AgentResult, PlannedTask, RoutingDecision, TaskPlan
from orchestrator import orchestrate
from specialists import run_specialist

CONFIG = dict(name='Shipping policy', kind='skill',
              description='Answer questions about Acme shipping times and tracking.',
              instructions='Use the saved shipping policy for questions about delivery. Decline other topics.',
              tools=['read_registered_knowledge'],
              reference_text='Acme delivers within 3 business days. Tracking arrives by email.', enabled=True)
QUESTION = [{'role':'user','content':'When does Acme deliver?'}]

class LibraryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict('os.environ', {'AGENT_LIBRARY_DB':directory.name+'/library.sqlite3'})
        env.start(); self.addCleanup(env.stop)
        self.client = TestClient(app)

    def test_create_edit_disable_and_persistence(self):
        self.assertEqual(len(self.client.get('/api/library').json()), 2)
        response = self.client.post('/api/library', json=CONFIG)
        self.assertEqual(response.status_code, 201)
        entry = response.json()
        self.assertEqual(entry['kind'], 'skill')
        self.assertEqual(len(TestClient(app).get('/api/library').json()), 3)
        updated = self.client.put('/api/library/'+entry['id'], json={**CONFIG, 'revision':1, 'enabled':False})
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()['revision'], 2)
        self.assertNotIn(entry['id'], [e.id for e in list_entries(enabled_only=True)])
        conflict = self.client.put('/api/library/'+entry['id'], json={**CONFIG, 'revision':1})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(len(list_entries()), 3)

    def test_invalid_registration(self):
        cases = [dict(tools=['execute_shell']), dict(tools=[]), dict(reference_text=' '),
                 dict(name=' '), dict(kind='remote'), dict(tools=['explain_tax_rule','explain_tax_rule']),
                 dict(instructions='x'), dict(reference_text='x'*3001)]
        for change in cases:
            with self.subTest(change=change):
                self.assertEqual(self.client.post('/api/library',json={**CONFIG,**change}).status_code,422)
        self.assertEqual(len(list_entries()),2)
        self.assertEqual(self.client.put('/api/library/missing',json={**CONFIG,'revision':1}).status_code,404)

class DynamicRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict('os.environ', {'AGENT_LIBRARY_DB':directory.name+'/library.sqlite3'})
        env.start(); self.addCleanup(env.stop)
        planner = patch('orchestrator.plan_tasks',new_callable=AsyncMock,
                        return_value=TaskPlan(tasks=[PlannedTask(request=QUESTION[-1]['content'])]))
        planner.start(); self.addCleanup(planner.stop)

    async def test_new_skill_is_discovered_and_disabled_on_next_request(self):
        entry = create_entry(EntryInput(**CONFIG))
        supervisor = AsyncMock()
        supervisor.ainvoke.return_value = {'structured_response':RoutingDecision(target=entry.id)}
        with patch('orchestrator.get_supervisor',return_value=supervisor), patch('orchestrator.run_selected_tool',new_callable=AsyncMock) as run:
            run.return_value = (AgentResult(agent=entry.id,status='completed',message=entry.reference_text), [])
            result = await orchestrate(QUESTION)
            self.assertEqual(result.agent_name,entry.name)
            context = json.loads(supervisor.ainvoke.await_args.args[0]['messages'][0]['content'])
            self.assertIn(entry.id, context['available_specialists'])
            self.assertEqual(run.await_args.args[0].instructions,entry.instructions)
            update_entry(entry.id, EntryUpdate(**{**CONFIG,'enabled':False},revision=1))
            with self.assertRaises(RuntimeError):
                await orchestrate(QUESTION)
            self.assertEqual(run.await_count,1)

    async def test_empty_enabled_library_calls_no_model(self):
        for entry in list_entries():
            config=entry.model_dump(exclude={'id','revision','updated_at'})
            update_entry(entry.id,EntryUpdate(**{**config,'enabled':False},revision=entry.revision))
        with patch('orchestrator.get_supervisor') as get:
            self.assertEqual((await orchestrate(QUESTION)).status,'unsupported')
            get.assert_not_called()

    async def test_custom_skill_returns_saved_text_not_freeform_model_answer(self):
        entry=create_entry(EntryInput(**CONFIG))
        agent=AsyncMock()
        agent.ainvoke.return_value={'messages':QUESTION+[
            ToolMessage(content=entry.reference_text,name='read_registered_knowledge',tool_call_id='1'),
            AIMessage(content='Invented answer')
        ]}
        with patch('specialists.get_specialist',return_value=agent) as factory, \
             patch('specialists.format_tool_results',new_callable=AsyncMock,
                   side_effect=lambda messages, parts: '\n\n'.join(parts)):
            result=await run_specialist(entry,QUESTION)
            self.assertEqual(result.message,CONFIG['reference_text'])
            original_key=factory.call_args.args[0]
            updated=update_entry(entry.id,EntryUpdate(**{**CONFIG,'reference_text':'Updated policy: delivery takes 5 business days.'},revision=1))
            result=await run_specialist(updated,QUESTION)
            self.assertEqual(result.message,updated.reference_text)
            self.assertNotEqual(original_key,factory.call_args.args[0])

    async def test_unassigned_tool_is_rejected(self):
        entry=create_entry(EntryInput(**CONFIG))
        agent=AsyncMock()
        agent.ainvoke.return_value={'messages':QUESTION+[ToolMessage(content='tax',name='calculate_sap_tax',tool_call_id='1')]}
        with patch('specialists.get_specialist',return_value=agent):
            self.assertEqual((await run_specialist(entry,QUESTION)).status,'failed')
