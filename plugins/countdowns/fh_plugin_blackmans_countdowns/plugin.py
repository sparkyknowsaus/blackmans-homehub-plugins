import asyncio
import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from app.plugins import Plugin, get_setting
from app.core.security import get_current_user
from app.core.database import get_db
from app.routers.calendar import collect_events, _parse
from app.config import settings

PREFIX = '/api/plugins/blackmans_countdowns'
router = APIRouter(prefix=PREFIX)

def today():
    return datetime.now(ZoneInfo('Australia/Perth')).date()

def connection():
    path = Path(settings.data_dir) / 'plugins' / 'blackmans_countdowns_state'
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path / 'selections.sqlite3', timeout=0.5)
    db.execute('CREATE TABLE IF NOT EXISTS selections (user_id TEXT PRIMARY KEY, keys_json TEXT NOT NULL)')
    return db

def read_keys(user):
    with connection() as db:
        row = db.execute('SELECT keys_json FROM selections WHERE user_id=?', (str(user.id),)).fetchone()
    db.close()
    return json.loads(row[0]) if row else []

def write_keys(user, keys):
    with connection() as db:
        db.execute('INSERT INTO selections VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET keys_json=excluded.keys_json', (str(user.id),json.dumps(keys)))
    db.close()

def normalize(events, day):
    result = {}
    for e in events:
        try:
            start = _parse(e['start']); days = (start.date()-day).days
            if not 0 <= days < 365: continue
            source = e.get('source'); cid = e.get('calendar_id'); uid = e.get('id') if source=='hub' else e.get('uid')
            if source not in ('hub','caldav') or not cid or uid is None or uid=='': continue
            # Recurring series track the next occurrence, not a fixed instance.
            key = hashlib.sha256(json.dumps([source,cid,str(uid)],ensure_ascii=False).encode()).hexdigest()
            item = dict(key=key,title=str(e.get('title') or 'Untitled'),calendar=str(e.get('calendar') or cid),start=start.isoformat(),days=days)
            if key not in result or item['start'] < result[key]['start']: result[key]=item
        except (ValueError,TypeError,KeyError): continue
    return sorted(result.values(),key=lambda e:e['start'])

async def upcoming(user,db):
    day=today()
    return normalize(await collect_events(db,user,365,start=datetime.combine(day,datetime.min.time())),day)

class Selection(BaseModel):
    keys: list[str] = Field(max_length=5)

@router.get('/events')
async def events(user=Depends(get_current_user),db=Depends(get_db)):
    return {'events':await upcoming(user,db),'selected':read_keys(user)}

@router.put('/selection')
async def selection(data:Selection,user=Depends(get_current_user),db=Depends(get_db)):
    keys=list(dict.fromkeys(data.keys))
    available={e['key'] for e in await upcoming(user,db)}
    if any(k not in available for k in keys): raise HTTPException(400,'Event unavailable; reload the list.')
    write_keys(user,keys)
    return {'selected':keys}

class CountdownPlugin(Plugin):
    def __init__(self):
        super().__init__(id='blackmans_countdowns',name='HomeHub Countdowns',version='0.2.0')
    def routers(self): return [router]
    async def today_cards(self,user,db):
        keys=read_keys(user)
        lines=[]; count=0
        if keys:
            try:
                items=await asyncio.wait_for(upcoming(user,db),timeout=3.0)
                for e in items:
                    if e['key'] in keys:
                        n=e['days']; lines.append({'text':e['title'][:160],'secondary':'Today' if n==0 else 'Tomorrow' if n==1 else f'{n} days'}); count+=1
            except Exception:
                lines=[{'text':'Calendar temporarily unavailable. Try again later.'}]
        if not lines: lines=[{'text':'No upcoming selections. Open Manage countdowns.'}]
        card={'id':'countdowns','title':'Countdowns','icon':'event','lines':lines,'badge':f'{count} upcoming'}
        url=str(get_setting('BLACKMANS_COUNTDOWNS_MANAGER_URL','') or '')
        if url.startswith('https://'): card['link']=url
        return [card]
