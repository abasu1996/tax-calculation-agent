"""Connection persistence and dynamically registered tool metadata."""
import hashlib
import json
import re
from uuid import uuid4
from library import connection, now, ConflictError
from connection_models import ConnectionInput
from credential_store import encrypt, decrypt

SECRET_FIELDS={'credential','clear_credential','revision'}

def tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS connections (id TEXT PRIMARY KEY, config TEXT NOT NULL, secret TEXT NOT NULL, revision INTEGER NOT NULL, updated_at TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS external_tools (id TEXT PRIMARY KEY, connection_id TEXT NOT NULL, remote_name TEXT NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL, input_schema TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 1)')

def public(row):
    return {**json.loads(row['config']), 'id':row['id'], 'has_credential':bool(row['secret']),
            'revision':row['revision'],'updated_at':row['updated_at']}

def list_connections():
    with connection() as db,db:
        tables(db)
        return [public(row) for row in db.execute('SELECT * FROM connections ORDER BY rowid')]

def get_connection(connection_id, with_secret=False):
    with connection() as db,db:
        tables(db)
        row=db.execute('SELECT * FROM connections WHERE id=?',(connection_id,)).fetchone()
        if row is None:
            raise KeyError(connection_id)
        result=public(row)
        if with_secret:
            result['_credential']=decrypt(row['secret'])
        return result

def tool_id(connection_id, remote_name):
    return 'ext_'+connection_id.removeprefix('conn_')+'_'+hashlib.sha256(remote_name.encode()).hexdigest()[:12]

def save_connection(config: ConnectionInput, connection_id=None):
    with connection() as db,db:
        tables(db)
        db.execute('BEGIN IMMEDIATE')
        previous=None
        if connection_id:
            previous=db.execute('SELECT * FROM connections WHERE id=?',(connection_id,)).fetchone()
            if previous is None: raise KeyError(connection_id)
            if previous['revision']!=config.revision: raise ConflictError('Connection changed. Reload before editing.')
        elif db.execute('SELECT COUNT(*) FROM connections').fetchone()[0]>=50:
            raise ConflictError('This workspace supports up to 50 connections.')
        data=config.model_dump(exclude=SECRET_FIELDS)
        prior=json.loads(previous['config']) if previous else None
        # Never carry a credential silently to a different destination or auth mechanism.
        auth_identity=lambda item:(item['url'],item['kind'],item['auth_type'],item['auth_name'])
        identity_changed=prior and auth_identity(prior)!=auth_identity(data)
        if identity_changed and previous['secret'] and config.credential is None and data['auth_type']!='none':
            raise ValueError('Re-enter the credential when changing the endpoint or authentication settings.')
        secret=previous['secret'] if previous else ''
        if config.clear_credential or config.auth_type=='none': secret=''
        if config.credential is not None and config.auth_type!='none': secret=encrypt(config.credential.get_secret_value())
        if config.auth_type!='none' and not secret: raise ValueError('Enter a credential for this authentication method.')
        connection_id=connection_id or 'conn_'+uuid4().hex
        revision=previous['revision']+1 if previous else 1
        db.execute('INSERT OR REPLACE INTO connections VALUES (?,?,?,?,?)',(connection_id,json.dumps(data),secret,revision,now()))
        # Configuration edits revoke tool enablement. Re-enable explicitly after testing.
        if previous and data!=prior:
            db.execute('UPDATE external_tools SET enabled=0, revision=revision+1 WHERE connection_id=?',(connection_id,))
        if data['kind']=='http':
            external_id=tool_id(connection_id,'request')
            db.execute('DELETE FROM external_tools WHERE connection_id=? AND id<>?',(connection_id,external_id))
            db.execute('''INSERT INTO external_tools VALUES (?,?,?,?,?,?,0,1)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name, description=excluded.description,
                input_schema=excluded.input_schema''',
                (external_id,connection_id,'request',data['name'],data['description'],json.dumps(data['input_schema'])))
        elif prior and prior['kind']=='http':
            db.execute('DELETE FROM external_tools WHERE connection_id=?',(connection_id,))
        return public(db.execute('SELECT * FROM connections WHERE id=?',(connection_id,)).fetchone())

def list_external_tools(connection_id=None, active_only=False):
    with connection() as db,db:
        tables(db)
        rows=db.execute('SELECT t.*,c.config FROM external_tools t JOIN connections c ON c.id=t.connection_id ORDER BY t.rowid')
        result=[]
        for row in rows:
            if connection_id and row['connection_id']!=connection_id: continue
            config=json.loads(row['config'])
            active=bool(row['enabled']) and config['enabled']
            if active_only and not active: continue
            result.append({'id':row['id'],'connection_id':row['connection_id'],'remote_name':row['remote_name'],
                           'name':row['name'],'description':row['description'],'input_schema':json.loads(row['input_schema']),
                           'enabled':bool(row['enabled']),'available':active,'revision':row['revision'],
                           'source':config['name'],'kind':config['kind'],
                           'result_note':config.get('result_note','')})
        return result

def get_external_tool(external_id):
    return next((item for item in list_external_tools() if item['id']==external_id),None)

def toggle_tool(external_id, enabled, revision):
    with connection() as db,db:
        tables(db)
        row=db.execute('SELECT * FROM external_tools WHERE id=?',(external_id,)).fetchone()
        if row is None: raise KeyError(external_id)
        changed=db.execute('UPDATE external_tools SET enabled=?,revision=revision+1 WHERE id=? AND revision=?',(enabled,external_id,revision))
        if not changed.rowcount: raise ConflictError('Tool changed. Reload before editing.')
    return get_external_tool(external_id)

def store_discovery(connection_id, revision, discovered):
    with connection() as db,db:
        tables(db)
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT revision FROM connections WHERE id=?',(connection_id,)).fetchone()
        if not row or row['revision']!=revision: raise ConflictError('Connection changed during discovery. Try again.')
        old={row['id']:dict(row) for row in db.execute('SELECT * FROM external_tools WHERE connection_id=?',(connection_id,))}
        ids=[]
        for item in discovered:
            external_id=tool_id(connection_id,item['name']);ids.append(external_id)
            schema=json.dumps(item['input_schema'],sort_keys=True)
            previous=old.get(external_id)
            unchanged=previous and json.loads(previous['input_schema'])==item['input_schema'] and previous['description']==item['description']
            enabled=previous['enabled'] if unchanged else 0
            next_revision=previous['revision']+1 if previous else 1
            db.execute('INSERT OR REPLACE INTO external_tools VALUES (?,?,?,?,?,?,?,?)',
                       (external_id,connection_id,item['name'],item['name'],item['description'],schema,enabled,next_revision))
        for removed in set(old)-set(ids):
            db.execute('DELETE FROM external_tools WHERE id=?',(removed,))
    return list_external_tools(connection_id)
