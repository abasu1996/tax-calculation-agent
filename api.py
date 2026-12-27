from decimal import Decimal
import os
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator
from tools import tax_breakdown
import asyncio
from orchestrator import orchestrate
from agent_models import ChatResponse
from typing import Literal
from library import EntryInput, EntryUpdate, LibraryEntry, list_entries, create_entry, update_entry, ConflictError
from workflows import (Workflow, WorkflowInput, WorkflowUpdate, WorkflowError,
                       list_workflows, get_workflow, get_published_workflow,
                       create_workflow, update_workflow, publish_workflow, executable_routes)
from tool_catalog import get_tool_catalog
from connection_models import ConnectionInput, ConnectionUpdate, ToolToggle, ToolTest
from connections import list_connections, save_connection, list_external_tools, toggle_tool
from external_runtime import discover_mcp, execute_external_tool, ExternalToolError
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.exception_handlers import request_validation_exception_handler
from starlette.middleware.trustedhost import TrustedHostMiddleware
from urllib.parse import urlsplit

app = FastAPI(title='Autonomous Agentic Platform')
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=['127.0.0.1', 'localhost', '[::1]', 'testserver'] + [
        host.strip() for host in os.getenv('APP_ALLOWED_HOSTS', '').split(',') if host.strip()
    ],
)

@app.middleware('http')
async def require_same_origin(request, call_next):
    origin = request.headers.get('origin')
    if request.url.path.startswith('/api/') and request.method in {'POST','PUT','PATCH','DELETE'}:
        public_origin = os.getenv('APP_PUBLIC_ORIGIN')
        expected_origin = public_origin or str(request.base_url).rstrip('/')
        if origin != expected_origin and (public_origin or origin):
            return JSONResponse({'detail':'Cross-origin changes are not allowed.'}, status_code=403)
    return await call_next(request)

@app.exception_handler(RequestValidationError)
async def validation_error(request, error):
    if request.url.path.startswith('/api/connections'):
        # Pydantic's default error input may echo an entire credential-bearing payload.
        return JSONResponse({'detail':'Invalid connection settings. Check the endpoint, authentication and object input schema.'},status_code=422)
    return await request_validation_exception_handler(request,error)


class Calculation(BaseModel):
    amount: Decimal = Field(ge=0, le=Decimal('999999999999.99'), max_digits=14, decimal_places=2)

@app.get('/api/health')
def health():
    return {'status': 'ok'}

@app.post('/api/calculate')
async def calculate(request: Calculation):
    try:
        async with asyncio.timeout(CHAT_TIMEOUT_SECONDS):
            response = await orchestrate([{'role':'user','content':f'Calculate tax on invoice amount {request.amount:.2f}.'}])
        selected = next((step for step in response.trace if step.kind == 'tool' and step.id == 'calculate_sap_tax'), None)
        if response.status != 'completed' or response.tools_used != ['calculate_sap_tax'] or not selected:
            raise ValueError('The orchestrator did not use the calculator')
        if Decimal(str(selected.arguments.get('amount'))) != request.amount:
            raise ValueError('The calculator used a different amount')
        return {**tax_breakdown(request.amount), 'message':response.message}
    except Exception:
        # Provider exceptions can include private endpoint details.
        raise HTTPException(502, 'The tax agent could not complete this calculation. Check the SAP AI Core configuration and try again.') from None

class ChatMessage(BaseModel):
    role: Literal['user', 'assistant']
    content: str = Field(min_length=1, max_length=20000)

    @model_validator(mode='after')
    def user_length(self):
        if self.role == 'user' and len(self.content) > 4000:
            raise ValueError('User messages must be at most 4000 characters.')
        return self

class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)

    @model_validator(mode='after')
    def context_length(self):
        if sum(len(message.content) for message in self.messages) > 100000:
            raise ValueError('Conversation is too long. Start a new chat.')
        return self

CHAT_TIMEOUT_SECONDS = 180

@app.post('/api/chat', response_model=ChatResponse)
async def chat(request: ChatRequest):
    messages = checked_messages(request)
    try:
        async with asyncio.timeout(CHAT_TIMEOUT_SECONDS):
            return await orchestrate(messages)
    except TimeoutError:
        raise HTTPException(504, 'The agent workflow timed out. Please try again.') from None
    except Exception:
        raise HTTPException(502, 'The agent workflow could not complete the request.') from None


def checked_messages(request: ChatRequest):
    messages = request.messages
    if any(not m.content.strip() for m in messages):
        raise HTTPException(422, 'Messages cannot be empty.')
    for index, message in enumerate(messages):
        if message.role != ('user' if index % 2 == 0 else 'assistant'):
            raise HTTPException(422, 'Messages must alternate user and assistant.')
    if messages[-1].role != 'user':
        raise HTTPException(422, 'The last message must be from the user.')
    return [m.model_dump() for m in messages]


@app.get('/api/workflows', response_model=list[Workflow])
def workflow_list():
    return list_workflows()


@app.post('/api/workflows', response_model=Workflow, status_code=201)
def workflow_create(config: WorkflowInput):
    try:
        return create_workflow(config)
    except ConflictError as exc:
        raise HTTPException(409, str(exc)) from None


@app.get('/api/workflows/{workflow_id}', response_model=Workflow)
def workflow_get(workflow_id: str):
    try:
        return get_workflow(workflow_id)
    except KeyError:
        raise HTTPException(404, 'Workflow not found.') from None


@app.put('/api/workflows/{workflow_id}', response_model=Workflow)
def workflow_update(workflow_id: str, config: WorkflowUpdate):
    try:
        return update_workflow(workflow_id, config)
    except KeyError:
        raise HTTPException(404, 'Workflow not found.') from None
    except ConflictError as exc:
        raise HTTPException(409, str(exc)) from None


class PublishRequest(BaseModel):
    revision: int = Field(ge=1)


@app.post('/api/workflows/{workflow_id}/publish', response_model=Workflow)
def workflow_publish(workflow_id: str, request: PublishRequest):
    try:
        return publish_workflow(workflow_id, request.revision)
    except KeyError:
        raise HTTPException(404, 'Workflow not found.') from None
    except ConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    except WorkflowError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post('/api/workflows/{workflow_id}/run', response_model=ChatResponse)
async def workflow_run(workflow_id: str, request: ChatRequest):
    messages = checked_messages(request)
    try:
        workflow = get_workflow(workflow_id)
    except KeyError:
        raise HTTPException(404, 'Workflow not found.') from None
    try:
        routes = executable_routes(workflow)
    except WorkflowError as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        async with asyncio.timeout(CHAT_TIMEOUT_SECONDS):
            return await orchestrate(messages, allowed_routes=routes)
    except TimeoutError:
        raise HTTPException(504, 'The workflow timed out. Please try again.') from None
    except Exception:
        raise HTTPException(502, 'The workflow could not complete the request.') from None


@app.post('/api/workflows/{workflow_id}/published/run', response_model=ChatResponse)
async def published_workflow_run(workflow_id: str, request: ChatRequest):
    messages = checked_messages(request)
    try:
        workflow = get_published_workflow(workflow_id)
        routes = executable_routes(workflow)
    except KeyError:
        raise HTTPException(404, 'Workflow not found.') from None
    except WorkflowError as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        async with asyncio.timeout(CHAT_TIMEOUT_SECONDS):
            return await orchestrate(messages, allowed_routes=routes)
    except TimeoutError:
        raise HTTPException(504, 'The workflow timed out. Please try again.') from None
    except Exception:
        raise HTTPException(502, 'The workflow could not complete the request.') from None


@app.get('/api/library/tools')
def library_tools():
    return get_tool_catalog(include_unavailable=True)

@app.get('/api/library', response_model=list[LibraryEntry])
def library_list():
    return list_entries()

@app.post('/api/library', response_model=LibraryEntry, status_code=201)
def library_create(config: EntryInput):
    try:
        return create_entry(config)
    except ConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None

@app.put('/api/library/{entry_id}', response_model=LibraryEntry)
def library_update(entry_id: str, config: EntryUpdate):
    try:
        return update_entry(entry_id, config)
    except KeyError:
        raise HTTPException(404, 'Library entry not found.') from None
    except ConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.get('/api/connections')
def connections_list():
    return {'connections':list_connections(), 'tools':list_external_tools()}

@app.post('/api/connections', status_code=201)
def connection_create(config: ConnectionInput):
    try:
        return save_connection(config)
    except ConflictError as exc:
        raise HTTPException(409,str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None

@app.put('/api/connections/{connection_id}')
def connection_update(connection_id: str, config: ConnectionUpdate):
    try:
        return save_connection(config,connection_id)
    except KeyError:
        raise HTTPException(404,'Connection not found.') from None
    except ConflictError as exc:
        raise HTTPException(409,str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None

@app.post('/api/connections/{connection_id}/discover')
async def connection_discover(connection_id: str):
    try:
        return await discover_mcp(connection_id)
    except KeyError:
        raise HTTPException(404,'Connection not found.') from None
    except ConflictError as exc:
        raise HTTPException(409,str(exc)) from None
    except ExternalToolError as exc:
        raise HTTPException(502,str(exc)) from None

@app.patch('/api/connections/tools/{tool_id}')
def connection_toggle(tool_id: str, config: ToolToggle):
    try:
        return toggle_tool(tool_id,config.enabled,config.revision)
    except KeyError:
        raise HTTPException(404,'Tool not found.') from None
    except ConflictError as exc:
        raise HTTPException(409,str(exc)) from None

@app.post('/api/connections/tools/{tool_id}/test')
async def connection_test(tool_id: str, request: ToolTest):
    try:
        return {'result':await execute_external_tool(tool_id,request.arguments,manual_test=True)}
    except ExternalToolError as exc:
        raise HTTPException(502,str(exc)) from None


dist = Path(__file__).parent / 'frontend' / 'dist'
if dist.is_dir():
    app.mount('/', StaticFiles(directory=dist, html=True), name='frontend')
