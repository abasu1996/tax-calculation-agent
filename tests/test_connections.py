import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from fastapi.testclient import TestClient
from api import app
from connection_models import ConnectionInput,ConnectionUpdate
from connections import save_connection,list_connections,list_external_tools,toggle_tool,get_connection
from external_runtime import execute_external_tool,discover_mcp,ExternalToolError,validate_destination,build_external_tool
from tool_catalog import get_tool_catalog

SCHEMA={'type':'object','properties':{'city':{'type':'string'}},'required':['city'],'additionalProperties':False}

class FixtureHTTP(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        if self.path.startswith('/redirect'):
            self.send_response(302);self.send_header('Location','http://169.254.169.254/latest');self.end_headers();return
        query=parse_qs(urlsplit(self.path).query)
        self.reply({'city':query.get('city',[''])[0],'constant':query.get('units',[''])[0],
                    'auth':self.headers.get('Authorization',''), 'query_key':query.get('key',[''])[0],
                    'api_header':self.headers.get('X-API-Key','')})
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.reply({'body':body,'path':self.path})
    def reply(self,data):
        raw=json.dumps(data).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(raw)

class ConnectionCase(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),FixtureHTTP)
        cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True);cls.thread.start()
        cls.url=f'http://127.0.0.1:{cls.http.server_port}/weather'
    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown();cls.http.server_close();cls.thread.join()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        env=patch.dict(os.environ,{'AGENT_LIBRARY_DB':self.temp.name+'/library.sqlite3','CONNECTION_KEY_PATH':self.temp.name+'/library.key'})
        env.start();self.addCleanup(env.stop)
    def config(self,**changes):
        return dict(name='Test weather API',kind='http',url=self.url,description='Get test-only weather for a city.',
                    input_schema=SCHEMA,allow_private_network=True,**changes)
    def create(self,**changes):
        entry=save_connection(ConnectionInput(**self.config(**changes)))
        tool=list_external_tools(entry['id'])[0]
        return entry,tool
    async def test_encrypted_write_only_secret_and_auth_redaction(self):
        entry,tool=self.create(auth_type='bearer',credential='fixture-secret')
        self.assertTrue(entry['has_credential'])
        self.assertNotIn('fixture-secret',json.dumps(list_connections()))
        self.assertNotIn(b'fixture-secret',Path(self.temp.name+'/library.sqlite3').read_bytes())
        self.assertEqual(Path(self.temp.name+'/library.key').stat().st_mode&0o777,0o600)
        with self.assertRaises(ExternalToolError): await execute_external_tool(tool['id'],{'city':'Test'})
        toggle_tool(tool['id'],True,tool['revision'])
        value=await execute_external_tool(tool['id'],{'city':'Test'})
        self.assertIn('Test',value);self.assertIn('[redacted]',value);self.assertNotIn('fixture-secret',value)
        reusable=await execute_external_tool(tool['id'],{'city':'Test'},include_data=True)
        self.assertEqual(reusable.data['city'],'Test')
        self.assertEqual(reusable.data['auth'],'Bearer [redacted]')
        self.assertNotIn('fixture-secret',json.dumps(reusable.data))
        new=save_connection(ConnectionUpdate(**self.config(auth_type='bearer',credential='rotated-secret'),revision=entry['revision']),entry['id'])
        self.assertEqual(get_connection(entry['id'],True)['_credential'],'rotated-secret')
        self.assertEqual(new['revision'],2)
    async def test_api_mapping_and_langchain_wrapper(self):
        data=self.config();data['url']=self.url+'?units=metric';data.update(auth_type='query',auth_name='key',credential='fixture-secret')
        entry=save_connection(ConnectionInput(**data));tool=list_external_tools(entry['id'])[0]
        tool=toggle_tool(tool['id'],True,tool['revision'])
        wrapped=build_external_tool(tool)
        message=await wrapped.ainvoke({'name':tool['id'],'args':{'city':'Test'},'id':'one','type':'tool_call'})
        self.assertTrue(message.artifact['ok']);self.assertIn('metric',message.content);self.assertNotIn('fixture-secret',message.content)
        data.update(method='POST',url=self.url+'/{city}',auth_type='header',auth_name='X-API-Key')
        updated=save_connection(ConnectionUpdate(**data,revision=entry['revision']),entry['id'])
        tool=list_external_tools(entry['id'])[0]
        self.assertFalse(tool['enabled'])
        output=await execute_external_tool(tool['id'],{'city':'New York'},manual_test=True)
        self.assertIn('New%20York',output)
    async def test_result_note_is_available_to_orchestrator(self):
        _,tool=self.create(result_note='Historical sample data.')
        self.assertEqual(tool['result_note'],'Historical sample data.')
        registered=next(item for item in get_tool_catalog(include_unavailable=True) if item['id']==tool['id'])
        self.assertEqual(registered['result_note'],'Historical sample data.')
    async def test_reusable_data_survives_display_truncation(self):
        _,tool=self.create()
        toggle_tool(tool['id'],True,tool['revision'])
        city='X'*4000
        result=await execute_external_tool(tool['id'],{'city':city},include_data=True)
        self.assertIn('[Response truncated]',result.text)
        self.assertEqual(result.data['city'],city)
    async def test_disable_and_validation(self):
        entry,tool=self.create();toggle_tool(tool['id'],True,tool['revision'])
        with self.assertRaises(ExternalToolError): await execute_external_tool(tool['id'],{'unknown':'x'})
        save_connection(ConnectionUpdate(**self.config(enabled=False),revision=1),entry['id'])
        with self.assertRaises(ExternalToolError): await execute_external_tool(tool['id'],{'city':'Test'},manual_test=True)
    async def test_destination_boundaries(self):
        config={**self.config(),'_credential':''}
        config['allow_private_network']=False
        with self.assertRaises(ExternalToolError): await validate_destination(self.url,config)
        with self.assertRaises(ExternalToolError): await validate_destination('http://example.com',config)
        config['url']='http://169.254.169.254/latest';config['allow_private_network']=True
        with self.assertRaises(ExternalToolError): await validate_destination(config['url'],config)
        data=self.config();data['url']=self.url.replace('/weather','/redirect')
        entry=save_connection(ConnectionInput(**data));tool=list_external_tools(entry['id'])[0]
        with self.assertRaises(ExternalToolError): await execute_external_tool(tool['id'],{'city':'Test'},manual_test=True)
    async def test_credential_not_reused_on_different_url(self):
        entry,_=self.create(auth_type='bearer',credential='fixture-secret')
        data=self.config(auth_type='bearer');data['url']=self.url+'/different'
        with self.assertRaises(ValueError): save_connection(ConnectionUpdate(**data,revision=1),entry['id'])
    async def test_api_errors_never_echo_credentials(self):
        client=TestClient(app)
        invalid=self.config(credential='fixture-secret');invalid['url']='not a url'
        response=client.post('/api/connections',json=invalid)
        self.assertEqual(response.status_code,422);self.assertNotIn('fixture-secret',response.text)
        response=client.post('/api/connections',json=self.config(),headers={'Origin':'https://evil.example'})
        self.assertEqual(response.status_code,403)
    async def test_external_schema_references_rejected(self):
        config=self.config();config['input_schema']={'type':'object','$ref':'https://example.com/schema'}
        with self.assertRaises(ValueError): ConnectionInput(**config)

class MCPTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.servers=[]
        for transport in ['streamable-http','sse']:
            sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
            process=subprocess.Popen([sys.executable,str(Path(__file__).with_name('mcp_fixture.py')),str(port),transport],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            cls.servers.append((transport,port,process))
            for _ in range(100):
                try:
                    with socket.create_connection(('127.0.0.1',port),timeout=.1): break
                except OSError: time.sleep(.05)
            else: raise RuntimeError('Fixture did not start')
    @classmethod
    def tearDownClass(cls):
        for _,_,process in cls.servers:
            process.terminate();process.wait(timeout=10)
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        env=patch.dict(os.environ,{'AGENT_LIBRARY_DB':temp.name+'/library.sqlite3','CONNECTION_KEY_PATH':temp.name+'/library.key'})
        env.start();self.addCleanup(env.stop)
    async def test_remote_transports_discovery_call_and_errors(self):
        for transport,port,_ in self.servers:
            with self.subTest(transport=transport):
                config=ConnectionInput(name='Fixture MCP',kind='mcp',url=f'http://127.0.0.1:{port}/'+('mcp' if transport=='streamable-http' else 'sse'),
                    transport=transport.replace('-','_'),allow_private_network=True,auth_type='bearer',credential='fixture-secret')
                entry=save_connection(config)
                discovered=await discover_mcp(entry['id'])
                self.assertEqual(len(discovered),2);self.assertTrue(all(not tool['enabled'] for tool in discovered))
                tool=next(item for item in discovered if item['name']=='fixture_weather')
                tool=toggle_tool(tool['id'],True,tool['revision'])
                output=await execute_external_tool(tool['id'],{'city':'Test city'})
                self.assertIn('Test city',output);self.assertIn('true',output);self.assertNotIn('fixture-secret',output)
                refreshed=await discover_mcp(entry['id'])
                self.assertTrue(next(item for item in refreshed if item['id']==tool['id'])['enabled'])
                failing=next(item for item in refreshed if item['name']=='fixture_error')
                with self.assertRaises(ExternalToolError): await execute_external_tool(failing['id'],{},manual_test=True)
