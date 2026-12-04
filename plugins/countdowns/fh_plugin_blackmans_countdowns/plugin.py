import asyncio
import hashlib
import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from contextlib import closing
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict, StringConstraints
from typing import Annotated
from app.plugins import Plugin, get_setting
from app.core.security import get_current_user
from app.core.database import get_db
from app.routers.calendar import collect_events, _parse, _hub_active, _caldav_active, connector_for_user, _hub_event
from app.config import settings
from app.models.user import User

PREFIX='/api/plugins/blackmans_countdowns'
router=APIRouter(prefix=PREFIX)
LOG=logging.getLogger(__name__)
def today(): return datetime.now(ZoneInfo('Australia/Perth')).date()
def connection():
    path=Path(settings.data_dir)/'plugins'/'blackmans_countdowns_state'
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    db=sqlite3.connect(path/'selections.sqlite3',timeout=1)
    db.execute('CREATE TABLE IF NOT EXISTS selections (user_id TEXT PRIMARY KEY, keys_json TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS household_v3 (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, items TEXT NOT NULL)')
    return db

def read_shared():
    with closing(connection()) as db:
        row=db.execute('SELECT revision,items FROM household_v3 WHERE id=1').fetchone()
    return (row[0],json.loads(row[1])) if row else (0,None)

def write_shared(items,revision,expected=None,refresh=False):
    with closing(connection()) as db,db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT revision,items FROM household_v3 WHERE id=1').fetchone()
        oldrev,olditems=(row[0],json.loads(row[1])) if row else (0,None)
        if revision!=oldrev or (refresh and olditems!=expected): return False
        # Refreshes only invalidate an open editor if membership changes.
        newrev=oldrev+int(not refresh or [e['key'] for e in olditems or []]!=[e['key'] for e in items])
        db.execute('INSERT INTO household_v3 VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,items=excluded.items',(newrev,json.dumps(items)))
    return True

def legacy_keys(user):
    with closing(connection()) as db:
        row=db.execute('SELECT keys_json FROM selections WHERE user_id=?',(str(user.id),)).fetchone()
    return json.loads(row[0]) if row else []

def normalize(events,day):
    result={}
    for e in events:
        try:
            start=_parse(e['start']); days=(start.date()-day).days
            if not 0<=days<365: continue
            source=e.get('source'); cid=e.get('calendar_id'); uid=e.get('id') if source=='hub' else e.get('uid')
            if source not in ('hub','caldav') or not cid or uid is None or uid=='': continue
            key=hashlib.sha256(json.dumps([source,cid,str(uid)],ensure_ascii=False).encode()).hexdigest()
            item=dict(key=key,title=str(e.get('title') or 'Untitled')[:400],calendar=str(e.get('calendar') or cid)[:200],calendar_id=str(cid),start=start.isoformat(),source=source,uid=str(uid),recurring=bool(e.get('recurring') or e.get('recurrence') not in (None,'','none')))
            if key not in result or item['start']<result[key]['start']: result[key]=item
        except (ValueError,TypeError,KeyError,AttributeError): continue
    return sorted(result.values(),key=lambda e:e['start'])

async def upcoming(user,db):
    day=today()
    return normalize(await asyncio.wait_for(collect_events(db,user,365,start=datetime.combine(day,datetime.min.time())),timeout=12),day)

def public(item):
    # Never expose source UID, owner identity or calendar credentials.
    n=(_parse(item['start']).date()-today()).days
    return {k:item[k] for k in ('key','title','calendar','start')}|{'days':n,'unverified':bool(item.get('unverified'))}

class Selection(BaseModel):
    model_config=ConfigDict(extra='forbid')
    keys:list[Annotated[str,StringConstraints(pattern=r"^[a-f0-9]{64}$")]]=Field(max_length=5)
    revision:int=Field(ge=0)

@router.get('/events')
async def events(user=Depends(get_current_user),db=Depends(get_db)):
    revision,shared=read_shared(); failed=False
    try: available=await upcoming(user,db)
    except Exception: available=[]; failed=True
    known={e['key']:public(e) for e in available}
    if shared is None:
        legacy=legacy_keys(user); selected=[k for k in legacy if k in known]; missing=len(legacy)-len(selected)
    else:
        selected=[e['key'] for e in shared]; missing=0
        # The household selection is authoritative even if the viewing user cannot retrieve its source.
        known.update({e['key']:public(e) for e in shared})
    return {'events':sorted(known.values(),key=lambda e:e['start']),'selected':selected,'revision':revision,'migration':shared is None,'legacy_missing':missing,'calendar_unavailable':failed}

@router.put('/selection')
async def selection(data:Selection,user=Depends(get_current_user),db=Depends(get_db)):
    keys=list(dict.fromkeys(data.keys)); revision,shared=read_shared()
    if data.revision!=revision: raise HTTPException(409,'Household selection changed; reload before saving.')
    available={e['key']:e for e in shared or []}
    if any(k not in available for k in keys):
        try: fresh=await upcoming(user,db)
        except Exception: raise HTTPException(503,'Calendar unavailable; reload and try again.')
        for e in fresh: available.setdefault(e['key'],{**e,'owner':str(user.id)})
    if any(k not in available for k in keys): raise HTTPException(400,'Event unavailable; reload the list.')
    if not write_shared([available[k] for k in keys],revision): raise HTTPException(409,'Household selection changed; reload before saving.')
    return {'selected':keys,'revision':revision+1}

def resolved_one_off(old, data):
    """Return a verified single-event snapshot, None if expired, or old unverified for a series."""
    if data.get('recurring') or data.get('recurrence') not in (None,'','none'):
        return {**old,'unverified':True}
    start=_parse(data['start'])
    if start.date()<today(): return None
    return {**old,'title':str(data.get('title') or old['title'])[:400],'start':start.isoformat(),'recurring':False,'unverified':False}

def inspect_hub(old,db):
    if not _hub_active(): return {**old,'unverified':True}
    from app.models.hub import HubEvent
    row=db.query(HubEvent).filter(HubEvent.id==int(old['uid'])).first()
    if row is None: return None
    return resolved_one_off(old,_hub_event(row))

async def inspect_caldav(old,user,db):
    """Only remove on a direct UID lookup in an identified, still-visible calendar.
    Never infer absence from the collector's silently partial results.
    """
    if not user or not _caldav_active(): return {**old,'unverified':True}
    connector=connector_for_user(db,user)
    if not connector.is_configured: return {**old,'unverified':True}
    async def direct():
        matches=[c for c in await connector.list_calendars() if c.get('id')==old['calendar_id'] and c.get('url')]
        if len(matches)!=1: return {**old,'unverified':True}
        data=await connector.read_event(matches[0]['url'],old['uid'])
        if data is None:
            # read_event also returns None if the calendar vanished: check it is still visible.
            if any(c.get('id')==old['calendar_id'] and c.get('url')==matches[0]['url'] for c in await connector.list_calendars()): return None
            return {**old,'unverified':True}
        return resolved_one_off(old,data)
    return await asyncio.wait_for(direct(),timeout=8)

class CountdownPlugin(Plugin):
    schedule_minutes=5
    def __init__(self): super().__init__(id='blackmans_countdowns',name='HomeHub Countdowns',version='0.3.0')
    def routers(self): return [router]
    async def scheduled(self,db):
        revision,shared=read_shared()
        if not shared: return
        refreshed=[]; owners={}; accounts={}
        for old in shared:
            owner=old.get('owner')
            if owner not in owners:
                try:
                    user=db.query(User).filter(User.id==int(owner)).first()
                    if not user or not user.is_active: raise ValueError('Account unavailable')
                    accounts[owner]=user
                    owners[owner]={e['key']:e for e in await upcoming(user,db)}
                except Exception as exc: owners[owner]=None; LOG.warning('Countdown source refresh unavailable: %s',type(exc).__name__)
            available=owners[owner]
            if available is not None and old['key'] in available:
                refreshed.append({**available[old['key']],'owner':owner}); continue
            try:
                if old['source']=='hub': updated=inspect_hub(old,db)
                else: updated=await inspect_caldav(old,accounts.get(owner),db)
            except Exception as exc:
                LOG.warning('Countdown direct verification unavailable: %s',type(exc).__name__)
                updated={**old,'unverified':True}
            if updated is not None: refreshed.append(updated)
        write_shared(refreshed,revision,expected=shared,refresh=True)
    async def today_cards(self,user,db):
        _,shared=read_shared(); lines=[]; count=0
        if shared is None: lines=[{'text':'Open Control Centre to confirm your shared countdowns.'}]
        else:
            for e in sorted(shared,key=lambda e:e['start']):
                n=(_parse(e['start']).date()-today()).days
                if n<0: continue
                label='Today' if n==0 else 'Tomorrow' if n==1 else f'{n} days'
                if e.get('unverified'): label+=' · unverified'
                lines.append({'text':e['title'][:160],'secondary':label}); count+=1
        if not lines: lines=[{'text':'No upcoming selections. Open Control Centre.'}]
        card=dict(id='countdowns',title='Household countdowns',icon='event',lines=lines,badge=f'{count} upcoming')
        url=str(get_setting('BLACKMANS_COUNTDOWNS_MANAGER_URL','') or '')
        if url.startswith('https://'): card['link']=url
        return [card]
