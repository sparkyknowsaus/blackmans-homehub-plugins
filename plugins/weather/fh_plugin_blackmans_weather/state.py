"""Small independent persistent configuration store; no cross-plugin imports."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from fastapi import HTTPException
from app.config import settings
from app.core.security import require_roles

edit_user = require_roles('admin', 'partner')

def connect(plugin_id):
    path = Path(settings.data_dir) / 'plugins' / (plugin_id + '_state')
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(path / 'config.sqlite3', timeout=1)
    conn.execute('CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, payload TEXT NOT NULL)')
    return conn

def read(plugin_id, default):
    with closing(connect(plugin_id)) as conn:
        row = conn.execute('SELECT revision,payload FROM config WHERE id=1').fetchone()
    return {'revision': row[0], 'config': json.loads(row[1])} if row else {'revision': 0, 'config': default}

def save(plugin_id, revision, config):
    with closing(connect(plugin_id)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT revision FROM config WHERE id=1').fetchone()
        current = row[0] if row else 0
        if current != revision:
            raise HTTPException(409, 'Configuration changed. Reload before saving.')
        conn.execute('INSERT INTO config VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,payload=excluded.payload', (current+1,json.dumps(config,allow_nan=False)))
    return {'revision': current+1, 'config': config}

def can_edit(user):
    return bool(getattr(user,'is_admin',False) or getattr(user,'role',None) in ('admin','partner') or not getattr(user,'role',None))
