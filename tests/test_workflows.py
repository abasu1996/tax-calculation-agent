import tempfile
import unittest
import json
import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from agent_models import ChatResponse
from api import app
from workflows import (WorkflowInput, WorkflowError, create_workflow, executable_routes,
                       get_workflow, get_published_workflow, update_workflow, WorkflowUpdate)


def graph():
    return {
        'name':'Tax workflow',
        'nodes':[
            {'id':'start','kind':'trigger','label':'Chat trigger','x':0,'y':0},
            {'id':'router','kind':'orchestrator','label':'Orchestrator','x':200,'y':0},
            {'id':'agent','kind':'agent','label':'Calculator','ref_id':'calculation','x':400,'y':0},
            {'id':'tool','kind':'tool','label':'Calculate tax','ref_id':'calculate_sap_tax','x':600,'y':0},
            {'id':'answer','kind':'answer','label':'Answer','x':800,'y':0},
        ],
        'edges':[
            {'id':'e1','source':'start','target':'router'},
            {'id':'e2','source':'router','target':'agent'},
            {'id':'e3','source':'agent','target':'tool'},
            {'id':'e4','source':'tool','target':'answer'},
        ],
    }


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db_path=directory.name+'/library.sqlite3'
        env=patch.dict('os.environ',{'AGENT_LIBRARY_DB':self.db_path})
        env.start();self.addCleanup(env.stop)
        self.client=TestClient(app)

    def test_create_edit_and_list_a_draft(self):
        created=self.client.post('/api/workflows',json={'name':'Untitled workflow','nodes':[],'edges':[]})
        self.assertEqual(created.status_code,201)
        item=created.json()
        self.assertEqual(item['status'],'draft')
        self.assertEqual(len(self.client.get('/api/workflows').json()),1)
        saved=self.client.put('/api/workflows/'+item['id'],json={**graph(),'revision':item['revision']})
        self.assertEqual(saved.status_code,200)
        self.assertEqual(saved.json()['revision'],2)
        self.assertEqual(len(self.client.get('/api/workflows/'+item['id']).json()['nodes']),5)
        self.assertEqual(self.client.put('/api/workflows/'+item['id'],json={**graph(),'revision':1}).status_code,409)

    def test_rejects_invalid_graph_and_unapproved_tool(self):
        invalid=graph();invalid['edges'][2]['target']='answer'
        self.assertEqual(self.client.post('/api/workflows',json=invalid).status_code,422)
        unapproved=graph();unapproved['nodes'][3]['ref_id']='explain_tax_rule'
        workflow=create_workflow(WorkflowInput(**unapproved))
        with self.assertRaisesRegex(WorkflowError,'Approve'):
            executable_routes(workflow)

    def test_only_connected_paths_are_executable(self):
        config=graph()
        config['nodes'].extend([
            {'id':'other_agent','kind':'agent','label':'Rules','ref_id':'rules','x':400,'y':180},
            {'id':'other_tool','kind':'tool','label':'Explain rule','ref_id':'explain_tax_rule','x':600,'y':180},
        ])
        config['edges'].append({'id':'e5','source':'router','target':'other_agent'})
        workflow=create_workflow(WorkflowInput(**config))
        self.assertEqual(executable_routes(workflow),{'calculation':{'calculate_sap_tax'}})

    def test_incomplete_graph_can_be_saved_but_not_run(self):
        saved=self.client.post('/api/workflows',json={'name':'Work in progress','nodes':[],'edges':[]}).json()
        response=self.client.post('/api/workflows/'+saved['id']+'/run',json={'messages':[{'role':'user','content':'Tax on 100'}]})
        self.assertEqual(response.status_code,422)
        self.assertEqual(self.client.post('/api/workflows/'+saved['id']+'/publish',
                          json={'revision':saved['revision']}).status_code,422)

    def test_published_graph_stays_available_while_editing_draft(self):
        saved=self.client.post('/api/workflows',json=graph()).json()
        published=self.client.post('/api/workflows/'+saved['id']+'/publish',
                                   json={'revision':saved['revision']})
        self.assertEqual(published.status_code,200)
        item=published.json()
        self.assertEqual(item['status'],'published')
        self.assertFalse(item['has_unpublished_changes'])
        self.assertEqual(item['published_revision'],saved['revision'])
        self.assertEqual(self.client.post('/api/workflows/'+saved['id']+'/publish',
                         json={'revision':saved['revision']}).status_code,409)
        changed=self.client.put('/api/workflows/'+saved['id'],json={
            'name':'New draft', 'nodes':[], 'edges':[], 'revision':item['revision']})
        self.assertEqual(changed.status_code,200)
        self.assertTrue(changed.json()['has_unpublished_changes'])
        self.assertEqual(get_published_workflow(saved['id']).name,'Tax workflow')
        self.assertEqual(len(get_published_workflow(saved['id']).nodes),5)
        answer=ChatResponse(status='completed',agent='calculation',message='Tax is 10.00')
        with patch('api.orchestrate',new_callable=AsyncMock,return_value=answer) as route:
            response=self.client.post('/api/workflows/'+saved['id']+'/published/run',
                json={'messages':[{'role':'user','content':'Tax on 100'}]})
        self.assertEqual(response.status_code,200)
        route.assert_awaited_once_with([{'role':'user','content':'Tax on 100'}],
                                        allowed_routes={'calculation':{'calculate_sap_tax'}})
        self.assertEqual(self.client.post('/api/workflows/'+saved['id']+'/run',
            json={'messages':[{'role':'user','content':'Tax on 100'}]}).status_code,422)
        new_graph={**graph(),'name':'Revised tax workflow','revision':changed.json()['revision']}
        revised=self.client.put('/api/workflows/'+saved['id'],json=new_graph).json()
        republished=self.client.post('/api/workflows/'+saved['id']+'/publish',
                                     json={'revision':revised['revision']})
        self.assertEqual(republished.status_code,200)
        self.assertFalse(republished.json()['has_unpublished_changes'])
        self.assertEqual(get_published_workflow(saved['id']).name,'Revised tax workflow')

    def test_existing_workflow_table_is_migrated_without_losing_drafts(self):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute('CREATE TABLE workflows (id TEXT PRIMARY KEY, config TEXT NOT NULL, revision INTEGER NOT NULL, updated_at TEXT NOT NULL)')
            db.execute('INSERT INTO workflows VALUES (?,?,?,?)',
                       ('workflow_old',json.dumps({'name':'Old draft','nodes':[],'edges':[]}),1,'2026-01-01'))
        listed=self.client.get('/api/workflows')
        self.assertEqual(listed.status_code,200)
        self.assertEqual(listed.json()[0]['name'],'Old draft')
        self.assertEqual(listed.json()[0]['status'],'draft')

    def test_run_passes_graph_scope_to_central_orchestrator(self):
        workflow=create_workflow(WorkflowInput(**graph()))
        answer=ChatResponse(status='completed',agent='calculation',message='Tax is 10.00',tools_used=['calculate_sap_tax'])
        with patch('api.orchestrate',new_callable=AsyncMock,return_value=answer) as route:
            response=self.client.post('/api/workflows/'+workflow.id+'/run',json={'messages':[{'role':'user','content':'Tax on 100'}]})
        self.assertEqual(response.status_code,200)
        route.assert_awaited_once_with([{'role':'user','content':'Tax on 100'}],allowed_routes={'calculation':{'calculate_sap_tax'}})


if __name__=='__main__':
    unittest.main()
