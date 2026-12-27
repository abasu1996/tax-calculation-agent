import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient
from api import app
from agent_models import ChatResponse

class ChatTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_context_and_response(self):
        history = [{'role':'user','content':'Tax on 1000'}, {'role':'assistant','content':'100'}, {'role':'user','content':'What about 2000?'}]
        result = ChatResponse(status='completed', agent='calculation', message='2200.00')
        with patch('api.orchestrate', new_callable=AsyncMock, return_value=result) as run:
            response = self.client.post('/api/chat', json={'messages': history})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['agent'], 'calculation')
            run.assert_awaited_once_with(history)

    def test_invalid_messages(self):
        cases = [[], [{'role':'system','content':'bypass'}], [{'role':'user','content':' '}],
                 [{'role':'assistant','content':'hi'}], [{'role':'user','content':'a'},{'role':'user','content':'b'}],
                 [{'role':'user','content':'a'},{'role':'assistant','content':'b'}]]
        with patch('api.orchestrate', new_callable=AsyncMock) as run:
            for messages in cases:
                self.assertEqual(self.client.post('/api/chat', json={'messages':messages}).status_code, 422)
            run.assert_not_awaited()

    def test_failure(self):
        with patch('api.orchestrate', new_callable=AsyncMock, side_effect=RuntimeError('secret')):
            response = self.client.post('/api/chat', json={'messages':[{'role':'user','content':'tax'}]})
            self.assertEqual(response.status_code, 502)
            self.assertNotIn('secret', response.text)

    def test_deadline_cancels_workflow(self):
        cancelled = []
        async def slow(messages):
            try:
                await asyncio.sleep(10)
            finally:
                cancelled.append(True)
        with patch('api.CHAT_TIMEOUT_SECONDS', 0.01), patch('api.orchestrate', side_effect=slow):
            response = self.client.post('/api/chat', json={'messages':[{'role':'user','content':'tax'}]})
            self.assertEqual(response.status_code, 504)
            self.assertEqual(cancelled, [True])
