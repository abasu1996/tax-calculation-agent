import unittest
import os
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient
from api import app
from agent_models import ChatResponse, RunStep, TaskOutcome
from tools import tax_breakdown

def calculated(amount='1000.00'):
    return ChatResponse(status='completed',agent='calculation',agent_name='Calculation assistant',
                        message='Your tax is 100.00.',tools_used=['calculate_sap_tax'],
                        trace=[RunStep(kind='tool',id='calculate_sap_tax',name='Calculate invoice tax',
                                       status='completed',arguments={'amount':amount})])

class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
    def test_rounding(self):
        self.assertEqual(tax_breakdown('0.05')['tax'], '0.01')
        self.assertEqual(tax_breakdown('1000')['total'], '1100.00')
    def test_invalid_input(self):
        with patch('api.orchestrate',new_callable=AsyncMock) as agent:
            for value in ['-1', 'NaN', 'Infinity', '1.001', '1000000000000', 'abc']:
                self.assertEqual(self.client.post('/api/calculate', json={'amount':value}).status_code, 422)
            agent.assert_not_awaited()
    def test_agent_tool_result(self):
        with patch('api.orchestrate',new_callable=AsyncMock,return_value=calculated()) as route:
            response = self.client.post('/api/calculate', json={'amount':'1000'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['total'], '1100.00')
            route.assert_awaited_once_with([{'role':'user','content':'Calculate tax on invoice amount 1000.00.'}])
    def test_provider_failure(self):
        with patch('api.orchestrate',new_callable=AsyncMock,side_effect=RuntimeError('private credential')):
            response = self.client.post('/api/calculate', json={'amount':'1000'})
            self.assertEqual(response.status_code, 502)
            self.assertNotIn('private credential', response.text)
    def test_missing_tool_result(self):
        with patch('api.orchestrate',new_callable=AsyncMock,return_value=ChatResponse(status='completed',agent='rules',message='100')):
            self.assertEqual(self.client.post('/api/calculate', json={'amount':'1000'}).status_code, 502)

    def test_mismatched_tool_amount(self):
        with patch('api.orchestrate',new_callable=AsyncMock,return_value=calculated('2000.00')):
            self.assertEqual(self.client.post('/api/calculate', json={'amount':'1000'}).status_code, 502)

    def test_chat_returns_individual_task_results_and_accepts_prior_answer(self):
        answer=ChatResponse(status='partial',agent='supervisor',message='Rule answered; product search unavailable.',
                            tasks=[TaskOutcome(request='Explain rule',status='completed',agent='rules',message='10% demo rate.'),
                                   TaskOutcome(request='Find products',status='unsupported',agent='supervisor',message='No product path.')])
        history=[{'role':'user','content':'Earlier question'},
                 {'role':'assistant','content':'A'*5000},
                 {'role':'user','content':'Explain rule and find products'}]
        with patch('api.orchestrate',new_callable=AsyncMock,return_value=answer) as route:
            response=self.client.post('/api/chat',json={'messages':history})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['status'],'partial')
        self.assertEqual(len(response.json()['tasks']),2)
        route.assert_awaited_once_with(history)

    def test_public_origin_is_required_for_mutations(self):
        with patch.dict(os.environ, {'APP_PUBLIC_ORIGIN': 'https://tax.example.com'}):
            self.assertEqual(self.client.post('/api/calculate', json={'amount':'1000'}).status_code, 403)
            self.assertEqual(self.client.post('/api/calculate', json={'amount':'1000'}, headers={'Origin':'https://wrong.example.com'}).status_code, 403)
            with patch('api.orchestrate',new_callable=AsyncMock,return_value=calculated()):
                self.assertEqual(self.client.post('/api/calculate', json={'amount':'1000'}, headers={'Origin':'https://tax.example.com'}).status_code, 200)

if __name__ == '__main__':
    unittest.main()
