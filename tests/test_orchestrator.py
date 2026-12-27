import json
import unittest
import tempfile
from library import list_entries, create_entry, update_entry, EntryInput, EntryUpdate
from unittest.mock import AsyncMock, patch
from langchain_core.messages import AIMessage, ToolMessage
from agent_models import AgentResult, ChatResponse, PlannedTask, RoutingDecision, RunStep, TaskPlan, ToolDecision
from orchestrator import orchestrate, plan_tasks, run_selected_tool, resolve_item_field, extract_records
from external_runtime import ExternalResult
from tool_catalog import TOOL_IDS
from tool_execution import LOCAL_TOOLS
from result_rendering import item_label
from specialists import format_tool_results, run_specialist
from tools import UNSUPPORTED, tax_breakdown

HISTORY = [{'role':'user','content':'Explain rounding'}]

def route(name):
    return {'structured_response': RoutingDecision(target=name)}

def result(name, status):
    return AgentResult(agent=name, status=status, message='tool answer')

class LibraryTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        env = patch.dict('os.environ', {'AGENT_LIBRARY_DB': self.directory.name + '/library.sqlite3'})
        env.start()
        self.addCleanup(env.stop)

class RoutingTests(LibraryTestCase):
    def setUp(self):
        super().setUp()
        planner = patch('orchestrator.plan_tasks', new_callable=AsyncMock,
                        return_value=TaskPlan(tasks=[PlannedTask(request=HISTORY[-1]['content'])]))
        planner.start()
        self.addCleanup(planner.stop)

    async def test_fallback_passes_context_and_previous_attempt(self):
        supervisor = AsyncMock()
        supervisor.ainvoke.side_effect = [route('calculation'), route('rules')]
        with patch('orchestrator.get_supervisor', return_value=supervisor), patch('orchestrator.run_selected_tool', new_callable=AsyncMock) as specialist:
            specialist.side_effect = [(result('calculation','unsupported'), []), (result('rules','completed'), [])]
            response = await orchestrate(HISTORY)
            self.assertEqual(response.agent, 'rules')
            self.assertEqual([a.status for a in response.attempts], ['unsupported','completed'])
            self.assertEqual(specialist.await_args_list[1].args[0].id, 'rules')
            self.assertEqual(specialist.await_args_list[1].args[1], HISTORY)
            payload = json.loads(supervisor.ainvoke.await_args_list[1].args[0]['messages'][0]['content'])
            self.assertEqual(payload['available_specialists'], ['rules'])
            self.assertEqual(payload['previous_attempts'][0]['status'], 'unsupported')

    async def test_missing_input_stops_without_fallback(self):
        supervisor = AsyncMock()
        supervisor.ainvoke.return_value = route('calculation')
        with patch('orchestrator.get_supervisor', return_value=supervisor), patch('orchestrator.run_selected_tool', new_callable=AsyncMock, return_value=(result('calculation','needs_input'), [])) as specialist:
            self.assertEqual((await orchestrate(HISTORY)).status, 'needs_input')
            self.assertEqual(specialist.await_count, 1)

    async def test_failure_does_not_route_to_another_agent(self):
        supervisor = AsyncMock()
        supervisor.ainvoke.return_value = route('calculation')
        with patch('orchestrator.get_supervisor', return_value=supervisor), patch('orchestrator.run_selected_tool', new_callable=AsyncMock, return_value=(result('calculation','failed'), [])):
            with self.assertRaises(RuntimeError):
                await orchestrate(HISTORY)
            self.assertEqual(supervisor.ainvoke.await_count, 1)

    async def test_repeat_agent_is_blocked(self):
        supervisor = AsyncMock()
        supervisor.ainvoke.return_value = route('calculation')
        with patch('orchestrator.get_supervisor', return_value=supervisor), patch('orchestrator.run_selected_tool', new_callable=AsyncMock, return_value=(result('calculation','unsupported'), [])) as specialist:
            with self.assertRaises(RuntimeError):
                await orchestrate(HISTORY)
            self.assertEqual(specialist.await_count, 1)

    async def test_two_unsupported_results_stop(self):
        supervisor = AsyncMock()
        supervisor.ainvoke.side_effect = [route('calculation'), route('rules')]
        with patch('orchestrator.get_supervisor', return_value=supervisor), patch('orchestrator.run_selected_tool', new_callable=AsyncMock, side_effect=[(result('calculation','unsupported'), []), (result('rules','unsupported'), [])]):
            response = await orchestrate(HISTORY)
            self.assertEqual(response.message, UNSUPPORTED)
            self.assertEqual(len(response.attempts), 2)

    async def test_unsupported_router_calls_no_specialist(self):
        supervisor = AsyncMock()
        supervisor.ainvoke.return_value = route('unsupported')
        with patch('orchestrator.get_supervisor', return_value=supervisor), patch('orchestrator.run_selected_tool', new_callable=AsyncMock) as specialist:
            self.assertEqual((await orchestrate(HISTORY)).status, 'unsupported')
            specialist.assert_not_awaited()

class MultiTaskTests(LibraryTestCase):
    def test_result_label_prefers_descriptive_field_over_identifier(self):
        self.assertEqual(item_label({'ID':8,'Name':'LCD HDTV'},0),'LCD HDTV')

    def test_item_field_binding_uses_actual_result_keys(self):
        self.assertEqual(resolve_item_field('product price', [{'Price': 10}]), 'Price')
        self.assertEqual(resolve_item_field('price', [{'UnitPrice': 10}]), 'UnitPrice')
        self.assertIsNone(resolve_item_field('price', [{'SalePrice': 10, 'ListPrice': 12}]))

    async def test_dependent_fanout_uses_source_values_and_preserves_order(self):
        plan = TaskPlan(tasks=[
            PlannedTask(id='search', request='Find two products'),
            PlannedTask(id='tax', request='Calculate tax for each product price',
                        depends_on=['search'], for_each='search', item_field='product price',
                        item_request='Calculate tax on invoice amount {value}.')])
        seen = []
        async def execute(messages, *args):
            question = messages[-1]['content']
            seen.append(question)
            if question == 'Find two products':
                return ChatResponse(status='completed', agent='products', message='Two products.',
                    tool_data=[{'Name':'Product A','Price': '10.00'}, {'Name':'Product B','Price':'20.00'}],
                    tools_used=['product_service'])
            amount = question.removeprefix('Calculate tax on invoice amount ').removesuffix('.')
            return ChatResponse(status='completed', agent='calculation', message='Calculated.',
                tool_data=tax_breakdown(amount), tools_used=['calculate_sap_tax'],
                trace=[RunStep(kind='agent', id='calculation', name='Calculation assistant', status='selected'),
                       RunStep(kind='tool', id='calculate_sap_tax', name='Calculate invoice tax', status='completed')])
        with patch('orchestrator.plan_tasks', new_callable=AsyncMock, return_value=plan), \
             patch('orchestrator.route_one_task', side_effect=execute):
            response = await orchestrate([{'role':'user','content':'Find two products and calculate each tax'}])
        self.assertEqual(response.status, 'completed')
        self.assertEqual([task.status for task in response.tasks], ['completed','completed'])
        self.assertEqual(response.tasks[1].depends_on, ['search'])
        self.assertEqual(response.tasks[1].for_each, 'search')
        self.assertEqual(response.tasks[1].item_count, 2)
        self.assertEqual([step.item_index for step in response.tasks[1].trace], [0,0,1,1])
        self.assertEqual([step.item_label for step in response.tasks[1].trace],
                         ['Product A','Product A','Product B','Product B'])
        self.assertEqual(seen, ['Find two products', 'Calculate tax on invoice amount 10.00.',
                                'Calculate tax on invoice amount 20.00.'])
        self.assertIn('| Product A | 10.00 | 10.00 | 1.00 | 11.00 | 10 | completed |', response.message)
        self.assertIn('| Product B | 20.00 | 20.00 | 2.00 | 22.00 | 10 | completed |', response.message)

    async def test_generic_nested_mcp_result_can_feed_another_agent(self):
        plan = TaskPlan(tasks=[
            PlannedTask(id='fetch', request='Fetch sensor readings'),
            PlannedTask(id='convert', request='Convert each reading', depends_on=['fetch'],
                        for_each='fetch', item_field='reading', item_request='Convert {value}')])
        calls = []
        async def execute(messages, *args):
            question=messages[-1]['content'];calls.append(question)
            if question == 'Fetch sensor readings':
                return ChatResponse(status='completed',agent='sensor',message='Two readings.',
                    tool_data={'payload':{'records':[{'label':'Sensor A','reading':5},
                                                    {'label':'Sensor B','reading':7}]}})
            value=int(question.removeprefix('Convert '))
            return ChatResponse(status='completed',agent='converter',message='Converted.',
                                tool_data={'converted':value*2,'unit':'points'},tools_used=['ext_converter'])
        with patch('orchestrator.plan_tasks',new_callable=AsyncMock,return_value=plan), \
             patch('orchestrator.route_one_task',side_effect=execute):
            response=await orchestrate([{'role':'user','content':'Fetch and convert sensor readings'}])
        self.assertEqual(response.status,'completed')
        self.assertEqual(calls,['Fetch sensor readings','Convert 5','Convert 7'])
        self.assertIn('| Sensor A | 5 | 10 | points | completed |',response.message)
        self.assertIn('| Sensor B | 7 | 14 | points | completed |',response.message)

    async def test_whole_record_can_supply_multiple_tool_inputs(self):
        plan = TaskPlan(tasks=[
            PlannedTask(id='list', request='List devices'),
            PlannedTask(id='check', request='Check each device', depends_on=['list'],
                        for_each='list', item_request='Check device {value}')])
        seen = []
        async def execute(messages, *args):
            question=messages[-1]['content'];seen.append(question)
            if question == 'List devices':
                return ChatResponse(status='completed',agent='inventory',message='One device.',
                                    tool_data=[{'serial':'ABC-1','site':'Plant 7'}])
            return ChatResponse(status='completed',agent='maintenance',message='Healthy.',
                                tool_data={'health':'ok'})
        with patch('orchestrator.plan_tasks',new_callable=AsyncMock,return_value=plan), \
             patch('orchestrator.route_one_task',side_effect=execute):
            response=await orchestrate([{'role':'user','content':'List and check devices'}])
        self.assertEqual(response.status,'completed')
        self.assertIn('"serial": "ABC-1"',seen[1])
        self.assertIn('"site": "Plant 7"',seen[1])
        self.assertIn('| Item | health | Status |',response.tasks[1].message)

    def test_multiple_result_arrays_need_an_explicit_collection_field(self):
        source={'payload':{'records':[{'reading':5}],'warnings':['old data']}}
        self.assertIsNone(extract_records(source)[0])
        self.assertEqual(extract_records(source,item_field='reading')[0],[{'reading':5}])
        self.assertEqual(extract_records(source,'records')[0],[{'reading':5}])

    async def test_failed_dependency_skips_its_consumer(self):
        plan = TaskPlan(tasks=[
            PlannedTask(id='search', request='Find products'),
            PlannedTask(id='tax', request='Calculate their tax', depends_on=['search'],
                        for_each='search', item_field='Price', item_request='Tax on {value}')])
        with patch('orchestrator.plan_tasks', new_callable=AsyncMock, return_value=plan), \
             patch('orchestrator.route_one_task', new_callable=AsyncMock,
                   return_value=ChatResponse(status='unsupported', agent='products', message='Search unavailable.')) as route:
            response = await orchestrate([{'role':'user','content':'Find products and calculate their tax'}])
        self.assertEqual(route.await_count, 1)
        self.assertEqual([task.status for task in response.tasks], ['unsupported', 'unsupported'])
        self.assertIn('prerequisite', response.tasks[1].message.lower())

    async def test_ambiguous_field_stops_before_calculator_calls(self):
        plan = TaskPlan(tasks=[
            PlannedTask(id='search', request='Find products'),
            PlannedTask(id='tax', request='Calculate tax for each price', depends_on=['search'],
                        for_each='search', item_field='price', item_request='Tax on {value}')])
        source = ChatResponse(status='completed', agent='products', message='Two prices.',
                              tool_data=[{'SalePrice':10,'ListPrice':12}])
        with patch('orchestrator.plan_tasks', new_callable=AsyncMock, return_value=plan), \
             patch('orchestrator.route_one_task', new_callable=AsyncMock, return_value=source) as route:
            response = await orchestrate([{'role':'user','content':'Find products and tax each price'}])
        self.assertEqual(route.await_count, 1)
        self.assertEqual(response.tasks[1].status, 'unsupported')
        self.assertIn('SalePrice', response.tasks[1].message)

    async def test_planner_receives_latest_request_and_context(self):
        planner = AsyncMock()
        planner.ainvoke.return_value = {'structured_response':TaskPlan(tasks=[
            PlannedTask(request='Explain the tax rule'),
            PlannedTask(request='Find the latest 10 products')])}
        history = HISTORY + [{'role':'assistant','content':'The fixed rule is 10%.'},
                             {'role':'user','content':'Explain the tax rule and find the latest 10 products'}]
        with patch('orchestrator.get_task_planner',return_value=planner):
            plan = await plan_tasks(history)
        self.assertEqual(len(plan.tasks),2)
        self.assertIn('latest 10',plan.tasks[1].request)
        payload = json.loads(planner.ainvoke.await_args.args[0]['messages'][0]['content'])
        self.assertEqual(payload['latest_request'],history[-1]['content'])
        self.assertEqual(payload['conversation_context'],history[:-1])

    async def test_two_tasks_keep_scope_and_combine_results(self):
        request = [{'role':'user','content':'Explain the rule and find products'}]
        plan = TaskPlan(tasks=[PlannedTask(request='Explain the rule'),
                               PlannedTask(request='Find products')])
        routes = {'rules':{'explain_tax_rule'},'products':{'product_service'}}
        async def execute(messages, catalog, entries, allowed_routes):
            self.assertEqual(allowed_routes,routes)
            question = messages[-1]['content']
            if question == 'Explain the rule':
                return ChatResponse(status='completed',agent='rules',agent_name='Tax rules assistant',
                                    message='The fixed rate is 10%.',tools_used=['explain_tax_rule'],
                                    trace=[RunStep(kind='tool',id='explain_tax_rule',name='Explain the tax rule',status='completed')])
            return ChatResponse(status='completed',agent='products',agent_name='Product Search Agent',
                                message='Product data.',tools_used=['product_service'],
                                trace=[RunStep(kind='tool',id='product_service',name='Product Service',status='completed')])
        with patch('orchestrator.plan_tasks',new_callable=AsyncMock,return_value=plan), \
             patch('orchestrator.route_one_task',side_effect=execute) as route:
            answer = await orchestrate(request,allowed_routes=routes)
        self.assertEqual(answer.status,'completed')
        self.assertEqual(answer.agent,'supervisor')
        self.assertEqual(len(answer.tasks),2)
        self.assertEqual(answer.tools_used,['explain_tax_rule','product_service'])
        self.assertEqual([step.task_index for step in answer.trace],[0,1])
        self.assertEqual([call.args[0][-1]['content'] for call in route.call_args_list],
                         ['Explain the rule','Find products'])

    async def test_partial_result_keeps_success_and_specific_limitation(self):
        plan = TaskPlan(tasks=[PlannedTask(request='Explain the tax rule'),
                               PlannedTask(request='Find the latest 10 products')])
        async def execute(messages, *args):
            if 'tax' in messages[-1]['content']:
                return ChatResponse(status='completed',agent='rules',message='The fixed rate is 10%.')
            return ChatResponse(status='unsupported',agent='products',
                                message='Product Service has no documented newest-first ordering.')
        with patch('orchestrator.plan_tasks',new_callable=AsyncMock,return_value=plan), \
             patch('orchestrator.route_one_task',side_effect=execute):
            answer = await orchestrate([{'role':'user','content':'Tax rule and latest 10 products'}])
        self.assertEqual(answer.status,'partial')
        self.assertIn('The fixed rate is 10%.',answer.message)
        self.assertIn('newest-first ordering',answer.message)
        self.assertEqual([task.status for task in answer.tasks],['completed','unsupported'])

    async def test_failure_in_one_task_does_not_discard_another(self):
        plan = TaskPlan(tasks=[PlannedTask(request='Explain the tax rule'),
                               PlannedTask(request='Find products')])
        async def execute(messages, *args):
            if 'products' in messages[-1]['content']:
                raise RuntimeError('private endpoint detail')
            return ChatResponse(status='completed',agent='rules',message='The fixed rate is 10%.')
        with patch('orchestrator.plan_tasks',new_callable=AsyncMock,return_value=plan), \
             patch('orchestrator.route_one_task',side_effect=execute):
            answer = await orchestrate([{'role':'user','content':'Tax rule and products'}])
        self.assertEqual(answer.status,'partial')
        self.assertEqual(answer.tasks[1].status,'failed')
        self.assertNotIn('private endpoint detail',answer.message)

    async def test_workflow_scope_applies_to_every_planned_task(self):
        plan = TaskPlan(tasks=[PlannedTask(request='Explain the tax rule'),
                               PlannedTask(request='Find products')])
        supervisor = AsyncMock()
        async def select(payload, config):
            question = json.loads(payload['messages'][0]['content'])['conversation'][-1]['content']
            return route('rules' if 'tax rule' in question else 'unsupported')
        supervisor.ainvoke.side_effect = select
        with patch('orchestrator.plan_tasks',new_callable=AsyncMock,return_value=plan), \
             patch('orchestrator.get_supervisor',return_value=supervisor), \
             patch('orchestrator.run_selected_tool',new_callable=AsyncMock,
                   return_value=(AgentResult(agent='rules',status='completed',message='Fixed 10% rule.'),[])) as tool:
            answer = await orchestrate([{'role':'user','content':'Tax rule and products'}],
                                       allowed_routes={'rules':{'explain_tax_rule'}})
        self.assertEqual(answer.status,'partial')
        self.assertEqual([task.status for task in answer.tasks],['completed','unsupported'])
        tool.assert_awaited_once()
        self.assertEqual(tool.await_args.args[0].id,'rules')
        self.assertEqual(tool.await_args.args[3],{'explain_tax_rule'})

class CentralToolTests(LibraryTestCase):
    def test_every_local_catalog_tool_has_an_executor(self):
        self.assertEqual(set(LOCAL_TOOLS), TOOL_IDS)

    def planner(self, decision):
        planner = AsyncMock()
        planner.ainvoke.return_value = {'structured_response': ToolDecision(**decision)}
        return planner

    async def test_orchestrator_executes_approved_calculator_and_records_trace(self):
        entry = next(item for item in list_entries() if item.id == 'calculation')
        catalog = {'calculate_sap_tax': {'id':'calculate_sap_tax','name':'Calculate invoice tax'}}
        planner = self.planner({'action':'call_tool','tool_id':'calculate_sap_tax','arguments':{'amount':'100.00'}})
        with patch('orchestrator.get_tool_planner',return_value=planner), \
             patch('orchestrator.format_tool_results',new_callable=AsyncMock,side_effect=lambda messages,parts:parts[0]):
            result, trace = await run_selected_tool(entry,[{'role':'user','content':'Calculate tax on 100'}],catalog)
        self.assertEqual(result.status,'completed')
        self.assertEqual(result.tools_used,['calculate_sap_tax'])
        self.assertIn('110.00',result.message)
        self.assertEqual([step.kind for step in trace],['agent','tool'])
        self.assertEqual(trace[1].arguments,{'amount':'100.00'})

    async def test_unapproved_tool_is_rejected_before_execution(self):
        entry = next(item for item in list_entries() if item.id == 'rules')
        catalog = {'calculate_sap_tax': {'id':'calculate_sap_tax','name':'Calculate invoice tax'},
                   'explain_tax_rule': {'id':'explain_tax_rule','name':'Explain the tax rule'}}
        planner = self.planner({'action':'call_tool','tool_id':'calculate_sap_tax','arguments':{'amount':'100.00'}})
        with patch('orchestrator.get_tool_planner',return_value=planner), \
             patch('tool_execution.tax_breakdown') as calculator:
            with self.assertRaisesRegex(RuntimeError,'unapproved'):
                await run_selected_tool(entry,HISTORY,catalog)
            calculator.assert_not_called()

    async def test_missing_amount_asks_for_input_without_calling_tool(self):
        entry = next(item for item in list_entries() if item.id == 'calculation')
        catalog = {'calculate_sap_tax': {'id':'calculate_sap_tax','name':'Calculate invoice tax'}}
        planner = self.planner({'action':'call_tool','tool_id':'calculate_sap_tax','arguments':{}})
        with patch('orchestrator.get_tool_planner',return_value=planner):
            result, trace = await run_selected_tool(entry,HISTORY,catalog)
        self.assertEqual(result.status,'needs_input')
        self.assertEqual(result.tools_used,[])
        self.assertEqual([step.kind for step in trace],['agent'])

    async def test_unsupported_tool_reason_is_returned_to_user(self):
        entry = next(item for item in list_entries() if item.id == 'rules')
        planner = self.planner({'action':'unsupported','reason':'This service cannot sort by release date.'})
        with patch('orchestrator.get_tool_planner',return_value=planner):
            result, trace = await run_selected_tool(entry,HISTORY,
                {'explain_tax_rule':{'id':'explain_tax_rule','name':'Explain the tax rule'}})
        self.assertEqual(result.status,'unsupported')
        self.assertEqual(result.message,'This service cannot sort by release date.')
        self.assertEqual([step.kind for step in trace],['agent'])

    async def test_external_result_note_is_appended_after_formatting(self):
        entry = next(item for item in list_entries() if item.id == 'rules').model_copy(
            update={'tools':['ext_demo']})
        catalog = {'ext_demo':{'id':'ext_demo','name':'Demo products',
                               'result_note':'Historical demonstration data.'}}
        planner = self.planner({'action':'call_tool','tool_id':'ext_demo','arguments':{}})
        with patch('orchestrator.get_tool_planner',return_value=planner), \
             patch('tool_execution.execute_external_tool',new_callable=AsyncMock,
                   return_value=ExternalResult('[{"Name":"Milk"}]',[{'Name':'Milk'}])), \
             patch('orchestrator.format_tool_results',new_callable=AsyncMock,return_value='Milk is listed.'):
            result, _ = await run_selected_tool(entry,HISTORY,catalog)
        self.assertEqual(result.status,'completed')
        self.assertTrue(result.message.endswith('Source note: Historical demonstration data.'))
        self.assertEqual(result.tool_data,[{'Name':'Milk'}])

    async def test_workflow_scope_rejects_an_agent_tool_outside_graph(self):
        entry = next(item for item in list_entries() if item.id == 'calculation')
        catalog = {'calculate_sap_tax': {'id':'calculate_sap_tax','name':'Calculate invoice tax'}}
        planner = self.planner({'action':'call_tool','tool_id':'calculate_sap_tax','arguments':{'amount':'100.00'}})
        with patch('orchestrator.get_tool_planner',return_value=planner), \
             patch('tool_execution.tax_breakdown') as calculator:
            with self.assertRaisesRegex(RuntimeError,'unapproved'):
                await run_selected_tool(entry,HISTORY,catalog,allowed_tool_ids=set())
            calculator.assert_not_called()

class SpecialistTests(LibraryTestCase):
    async def invoke(self, name, extra):
        agent = AsyncMock()
        agent.ainvoke.return_value = {'messages': HISTORY + extra}
        entry = next(item for item in list_entries() if item.id == name)
        with patch('specialists.get_specialist', return_value=agent), \
             patch('specialists.format_tool_results', new_callable=AsyncMock,
                   side_effect=lambda messages, parts: '\n\n'.join(parts)):
            return await run_specialist(entry, HISTORY)

    async def test_tool_calculation_ignores_model_answer(self):
        message = ToolMessage(content='tax', name='calculate_sap_tax', tool_call_id='1', artifact=tax_breakdown('1000'))
        response = await self.invoke('calculation', [message,AIMessage(content='Invented total')])
        self.assertEqual(response.status, 'completed')
        self.assertIn('1100.00', response.message)
        self.assertNotIn('Invented', response.message)

    async def test_model_only_answer_is_failure(self):
        self.assertEqual((await self.invoke('rules', [AIMessage(content='Sunny')])).status, 'failed')

    async def test_refusal_triggers_unsupported(self):
        message = ToolMessage(content=UNSUPPORTED, name='unsupported_request', tool_call_id='1')
        self.assertEqual((await self.invoke('rules', [message])).status, 'unsupported')

    async def test_tool_error_is_failure(self):
        message = ToolMessage(content='error', name='calculate_sap_tax', tool_call_id='1', status='error')
        self.assertEqual((await self.invoke('calculation', [message])).status, 'failed')

    async def test_completed_result_is_formatted_by_llm(self):
        agent = AsyncMock()
        tool_message = ToolMessage(content='raw', name='explain_tax_rule', tool_call_id='1')
        agent.ainvoke.return_value = {'messages': HISTORY + [tool_message]}
        formatter = AsyncMock(return_value='Here is the rule in plain language.')
        entry = next(item for item in list_entries() if item.id == 'rules')
        with patch('specialists.get_specialist', return_value=agent), \
             patch('specialists.format_tool_results', formatter):
            response = await run_specialist(entry, HISTORY)
        self.assertEqual(response.message, 'Here is the rule in plain language.')
        self.assertEqual(formatter.await_args.args[0], HISTORY)
        self.assertEqual(formatter.await_args.args[1], ['raw'])

    async def test_formatter_receives_latest_question_and_grounded_results(self):
        formatter = AsyncMock()
        formatter.ainvoke.return_value = AIMessage(content='The temperature is 24 °C.')
        history = HISTORY + [
            {'role':'assistant','content':'Earlier reply'},
            {'role':'user','content':'What is it in Test City?'},
        ]
        with patch('specialists.get_response_formatter', return_value=formatter):
            answer = await format_tool_results(history, ['{"city":"Test City","temperature":24,"unit":"°C"}'])
        self.assertEqual(answer, 'The temperature is 24 °C.')
        request = formatter.ainvoke.await_args.args[0]
        payload = json.loads(request[1]['content'])
        self.assertEqual(payload['latest_user_question'], 'What is it in Test City?')
        self.assertEqual(payload['tool_results'][0], '{"city":"Test City","temperature":24,"unit":"°C"}')
        self.assertIn('Use only facts', request[0]['content'])
