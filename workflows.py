"""Saved user-built workflow graphs and their executable routing scope."""
import json
from collections import defaultdict
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from library import ConflictError, connection, list_entries, now
from tool_catalog import get_tool_catalog

NodeKind = Literal['trigger', 'orchestrator', 'agent', 'tool', 'answer']
NEXT_KIND = {
    'trigger': {'orchestrator'},
    'orchestrator': {'agent'},
    'agent': {'tool'},
    'tool': {'answer'},
    'answer': set(),
}


class WorkflowNode(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    id: str = Field(min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9_-]+$')
    kind: NodeKind
    label: str = Field(min_length=1, max_length=80)
    ref_id: str = Field(default='', max_length=100)
    x: float = Field(ge=-10000, le=10000)
    y: float = Field(ge=-10000, le=10000)


class WorkflowEdge(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9_-]+$')
    source: str
    target: str


class WorkflowInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=100)
    nodes: list[WorkflowNode] = Field(default_factory=list, max_length=60)
    edges: list[WorkflowEdge] = Field(default_factory=list, max_length=120)

    @model_validator(mode='after')
    def valid_graph(self):
        nodes = {node.id: node for node in self.nodes}
        if len(nodes) != len(self.nodes) or len({edge.id for edge in self.edges}) != len(self.edges):
            raise ValueError('Node and connection IDs must be unique.')
        for kind in ('trigger', 'orchestrator', 'answer'):
            if sum(node.kind == kind for node in self.nodes) > 1:
                raise ValueError(f'Use only one {kind} node per workflow.')
        pairs = set()
        for edge in self.edges:
            source, target = nodes.get(edge.source), nodes.get(edge.target)
            if not source or not target or target.kind not in NEXT_KIND[source.kind]:
                raise ValueError('Connect Trigger → Orchestrator → Agent → Tool → Answer.')
            pair = (edge.source, edge.target)
            if pair in pairs:
                raise ValueError('Duplicate connection.')
            pairs.add(pair)
        return self


class WorkflowUpdate(WorkflowInput):
    revision: int = Field(ge=1)


class Workflow(WorkflowInput):
    id: str
    revision: int
    updated_at: str
    status: Literal['draft', 'published'] = 'draft'
    published_revision: int | None = None
    published_at: str | None = None
    has_unpublished_changes: bool = False


class WorkflowError(ValueError):
    pass


def _table(db):
    db.execute('''CREATE TABLE IF NOT EXISTS workflows (
        id TEXT PRIMARY KEY, config TEXT NOT NULL, revision INTEGER NOT NULL,
        updated_at TEXT NOT NULL, published_config TEXT,
        published_revision INTEGER, published_at TEXT)''')
    columns = {row['name'] for row in db.execute('PRAGMA table_info(workflows)')}
    for name, definition in [('published_config', 'TEXT'),
                             ('published_revision', 'INTEGER'), ('published_at', 'TEXT')]:
        if name not in columns:
            db.execute(f'ALTER TABLE workflows ADD COLUMN {name} {definition}')


def _decode(row, published=False):
    snapshot = row['published_config']
    if published and not snapshot:
        raise WorkflowError('Publish this workflow before running its published version.')
    return Workflow(**json.loads(snapshot if published else row['config']),
                    id=row['id'], revision=row['revision'], updated_at=row['updated_at'],
                    status='published' if snapshot else 'draft',
                    published_revision=row['published_revision'], published_at=row['published_at'],
                    has_unpublished_changes=bool(snapshot and json.loads(row['config']) != json.loads(snapshot)))


def list_workflows():
    with connection() as db:
        _table(db)
        return [_decode(row) for row in db.execute('SELECT * FROM workflows ORDER BY updated_at DESC, rowid DESC')]


def get_workflow(workflow_id):
    with connection() as db:
        _table(db)
        row = db.execute('SELECT * FROM workflows WHERE id=?', (workflow_id,)).fetchone()
        if row is None:
            raise KeyError(workflow_id)
        return _decode(row)


def get_published_workflow(workflow_id):
    with connection() as db:
        _table(db)
        row = db.execute('SELECT * FROM workflows WHERE id=?', (workflow_id,)).fetchone()
        if row is None:
            raise KeyError(workflow_id)
        return _decode(row, published=True)


def create_workflow(config: WorkflowInput):
    workflow_id = 'workflow_' + uuid4().hex
    with connection() as db, db:
        _table(db)
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT COUNT(*) FROM workflows').fetchone()[0] >= 100:
            raise ConflictError('This workspace supports up to 100 workflows.')
        db.execute('INSERT INTO workflows (id, config, revision, updated_at) VALUES (?, ?, 1, ?)',
                   (workflow_id, config.model_dump_json(), now()))
        return _decode(db.execute('SELECT * FROM workflows WHERE id=?', (workflow_id,)).fetchone())


def update_workflow(workflow_id: str, config: WorkflowUpdate):
    with connection() as db, db:
        _table(db)
        row = db.execute('SELECT * FROM workflows WHERE id=?', (workflow_id,)).fetchone()
        if row is None:
            raise KeyError(workflow_id)
        updated = db.execute('UPDATE workflows SET config=?, revision=revision+1, updated_at=? WHERE id=? AND revision=?',
                             (config.model_dump_json(exclude={'revision'}), now(), workflow_id, config.revision))
        if updated.rowcount != 1:
            raise ConflictError('This workflow changed in another window. Reload before saving.')
        return _decode(db.execute('SELECT * FROM workflows WHERE id=?', (workflow_id,)).fetchone())


def publish_workflow(workflow_id: str, revision: int):
    workflow = get_workflow(workflow_id)
    if workflow.revision != revision:
        raise ConflictError('This workflow changed. Reload before publishing.')
    executable_routes(workflow)
    with connection() as db, db:
        _table(db)
        db.execute('BEGIN IMMEDIATE')
        updated = db.execute('''UPDATE workflows SET published_config=config,
            published_revision=revision, published_at=?, revision=revision+1
            WHERE id=? AND revision=?''', (now(), workflow_id, revision))
        if updated.rowcount != 1:
            raise ConflictError('This workflow changed. Reload before publishing.')
        return _decode(db.execute('SELECT * FROM workflows WHERE id=?', (workflow_id,)).fetchone())


def executable_routes(workflow: Workflow):
    """Return only complete connected paths that the orchestrator may execute."""
    nodes = {node.id: node for node in workflow.nodes}
    by_source = defaultdict(list)
    for edge in workflow.edges:
        by_source[edge.source].append(edge.target)
    trigger = next((node for node in workflow.nodes if node.kind == 'trigger'), None)
    router = next((node for node in workflow.nodes if node.kind == 'orchestrator'), None)
    answer = next((node for node in workflow.nodes if node.kind == 'answer'), None)
    if not trigger or not router or not answer or router.id not in by_source[trigger.id]:
        raise WorkflowError('Add and connect Trigger → Orchestrator → Agent → Tool → Answer before running.')
    entries = {item.id: item for item in list_entries(enabled_only=True)}
    tools = {item['id'] for item in get_tool_catalog() if item.get('available') is not False}
    routes = defaultdict(set)
    for agent_id in by_source[router.id]:
        agent_node = nodes[agent_id]
        complete_tools = [tool_id for tool_id in by_source[agent_id] if answer.id in by_source[tool_id]]
        if not complete_tools:
            continue
        entry = entries.get(agent_node.ref_id)
        if not entry:
            raise WorkflowError(f'Configure and enable agent node “{agent_node.label}”.')
        for tool_id in complete_tools:
            tool_node = nodes[tool_id]
            if tool_node.ref_id not in tools:
                raise WorkflowError(f'Configure and enable tool node “{tool_node.label}”.')
            if tool_node.ref_id not in entry.tools:
                raise WorkflowError(f'Approve “{tool_node.label}” for “{entry.name}” in the agent library.')
            routes[entry.id].add(tool_node.ref_id)
    if not routes:
        raise WorkflowError('Connect at least one enabled Agent → approved Tool → Answer path.')
    return dict(routes)
