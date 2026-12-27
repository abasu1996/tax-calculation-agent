"""Persistent, local workspace library. Every request reads a fresh snapshot."""
import json
import re
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4
from pydantic import BaseModel, ConfigDict, Field, model_validator
from tool_catalog import TOOL_IDS

class EntryInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=2, max_length=80)
    kind: Literal['agent', 'skill'] = 'agent'
    description: str = Field(min_length=10, max_length=600)
    instructions: str = Field(min_length=10, max_length=4000)
    tools: list[str] = Field(min_length=1, max_length=20)
    reference_text: str = Field(default='', max_length=3000)
    enabled: bool = True

    @model_validator(mode='after')
    def validate_tools(self):
        if len(set(self.tools)) != len(self.tools) or not all(name in TOOL_IDS or re.fullmatch(r'ext_[0-9a-f]{32}_[0-9a-f]{12}', name) for name in self.tools):
            raise ValueError('Select valid, distinct tools from the catalog.')
        if 'read_registered_knowledge' in self.tools and not self.reference_text:
            raise ValueError('Add reference text for the Read saved reference tool.')
        return self

class EntryUpdate(EntryInput):
    revision: int = Field(ge=1)

class LibraryEntry(EntryInput):
    id: str
    revision: int
    updated_at: str

DEFAULTS = [
    ('calculation', dict(name='Calculation assistant', kind='agent',
        description='Calculate invoice tax and totals with the fixed 10% demonstration rule. Ask for an amount when it is missing.',
        instructions='Calculate invoice tax using the fixed 10% demonstration rate. Resolve follow-up amounts from conversation context. If a valid amount is missing, ask for it. Questions only about rules or rounding are for another specialist.',
        tools=['calculate_sap_tax'], reference_text='', enabled=True)),
    ('rules', dict(name='Tax rules assistant', kind='agent',
        description='Explain the application’s fixed 10% demonstration tax rate, rounding behavior, and tax capabilities.',
        instructions='Explain only the supported fixed 10% rule and rounding. Decline calculation requests so another specialist can handle them. Do not provide regional tax advice.',
        tools=['explain_tax_rule'], reference_text='', enabled=True)),
]

class ConflictError(Exception):
    pass

@contextmanager
def connection():
    path = Path(os.getenv('AGENT_LIBRARY_DB', str(Path(__file__).parent / 'data' / 'library.sqlite3')))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS entries (id TEXT PRIMARY KEY, config TEXT NOT NULL, revision INTEGER NOT NULL, updated_at TEXT NOT NULL)')
            for entry_id, config in DEFAULTS:
                db.execute('INSERT OR IGNORE INTO entries VALUES (?, ?, 1, ?)',
                           (entry_id, json.dumps(config), now()))
        yield db
    finally:
        db.close()

def now():
    return datetime.now(timezone.utc).isoformat()

def decode(row):
    return LibraryEntry(**json.loads(row['config']), id=row['id'], revision=row['revision'], updated_at=row['updated_at'])

def list_entries(enabled_only=False):
    with connection() as db:
        entries = [decode(row) for row in db.execute('SELECT * FROM entries ORDER BY rowid')]
    return [entry for entry in entries if entry.enabled or not enabled_only]

def validate_registered_tools(config):
    from tool_catalog import get_tool_catalog
    known = {item['id'] for item in get_tool_catalog(include_unavailable=True)}
    if not set(config.tools) <= known:
        raise ValueError('One or more selected tools no longer exist. Reload the library.')

def create_entry(config: EntryInput):
    validate_registered_tools(config)
    entry_id = 'entry_' + uuid4().hex
    with connection() as db, db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT COUNT(*) FROM entries').fetchone()[0] >= 50:
            raise ConflictError('This workspace supports up to 50 library entries.')
        db.execute('INSERT INTO entries VALUES (?, ?, 1, ?)', (entry_id, config.model_dump_json(), now()))
        return decode(db.execute('SELECT * FROM entries WHERE id = ?', (entry_id,)).fetchone())

def update_entry(entry_id: str, config: EntryUpdate):
    validate_registered_tools(config)
    with connection() as db, db:
        row = db.execute('SELECT * FROM entries WHERE id = ?', (entry_id,)).fetchone()
        if row is None:
            raise KeyError(entry_id)
        payload = config.model_dump(exclude={'revision'})
        updated = db.execute('UPDATE entries SET config=?, revision=revision+1, updated_at=? WHERE id=? AND revision=?',
                             (json.dumps(payload), now(), entry_id, config.revision))
        if updated.rowcount != 1:
            raise ConflictError('This entry changed in another window. Reload the library before editing.')
        return decode(db.execute('SELECT * FROM entries WHERE id=?', (entry_id,)).fetchone())
