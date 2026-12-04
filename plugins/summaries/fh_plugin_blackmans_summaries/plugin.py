"""Bounded read-only summaries. Paperless uses the requesting user's own account.
Server-wide media data is administrator-only. No persistent cache or raw payloads.
"""
import asyncio
import json
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import httpx
from fastapi import APIRouter, Depends, Response
from app.plugins import Plugin, get_setting
from app.core.security import get_current_user
from app.core.database import get_db

ID = 'blackmans_summaries'
PREFIX = 'BLACKMANS_SUMMARIES_'
router = APIRouter(prefix='/api/plugins/' + ID)
LIMIT = 1024 * 1024
TZ = ZoneInfo('Australia/Perth')

class ServiceError(Exception):
    def __init__(self, status): self.status = status

def setting(key): return str(get_setting(key, '') or '').strip()

def url(value, https_only=False):
    try:
        u = urlsplit(value)
        if (u.scheme not in (('https',) if https_only else ('http', 'https'))
                or not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment
                or not u.hostname.isascii() or "%" in u.netloc
                or '\\' in value or any(c.isspace() or ord(c)<32 or ord(c)==127 for c in value)):
            return None
        _ = u.port
        return value.rstrip('/')
    except (ValueError, TypeError): return None

def active(user): return bool(user and getattr(user, 'is_active', False))
def admin(user): return active(user) and (getattr(user,'is_admin',False) is True or getattr(user,'role',None)=='admin')
def count(value):
    if type(value) is not int or not 0 <= value <= 100000000: raise ServiceError('invalid_response')
    return value

def status(s): return {'status':s}

def builtin_active(key):
    from app.plugins.registry import plugin_registry
    p = plugin_registry.get(key)
    return bool(p and p.active)

async def get_json(base, path, headers, params=None):
    # All destinations are administrator settings and paths are fixed, not client inputs.
    if not url(base): raise ServiceError('not_configured')
    async with httpx.AsyncClient(timeout=2.2, follow_redirects=False, trust_env=False) as client:
        async with client.stream('GET', base.rstrip('/')+path, headers={'Accept':'application/json', **headers}, params=params) as r:
            if r.status_code in (401,403): raise ServiceError('auth_failed')
            if r.status_code != 200: raise ServiceError('unavailable')
            raw = bytearray()
            async for block in r.aiter_bytes(chunk_size=16384):
                if len(raw)+len(block)>LIMIT: raise ServiceError('invalid_response')
                raw.extend(block)
    try: data=json.loads(raw)
    except (ValueError, UnicodeError): raise ServiceError('invalid_response') from None
    if not isinstance(data,dict): raise ServiceError('invalid_response')
    return data

async def paperless(user, db):
    # Exact pinned 1.0.1 router: _token decrypts only this user's PaperlessAccount.
    from app.routers import paperless as core
    if not core._active(): return status('not_configured')
    token=core._token(db,user)
    if not token: return status('no_account')
    base=setting('PAPERLESS_URL')
    headers={'Authorization':'Token '+token,'Accept':'application/json; version=9'}
    start=(datetime.now(TZ).date()-timedelta(days=6)).isoformat()
    async def query(extra):
        data=await get_json(base,'/api/documents/',headers,{'page_size':1,'fields':'id',**extra})
        return count(data.get('count'))
    total, recent, inbox=await asyncio.gather(query({}),query({'added__date__gte':start}),query({'is_in_inbox':'true'}),return_exceptions=True)
    if isinstance(total,Exception): raise total
    return {'status':'available','total':total,'added_7_days':None if isinstance(recent,Exception) else recent,
            'inbox':None if isinstance(inbox,Exception) else inbox,
            'link':url(setting('PAPERLESS_PUBLIC_URL'),True)}

async def seerr():
    if not builtin_active('seerr'): return status('not_configured')
    base,key=setting('SEERR_URL'),setting('SEERR_API_KEY')
    if not base or not key: return status('not_configured')
    d=await get_json(base,'/api/v1/request/count',{'X-Api-Key':key})
    return {'status':'available', **{k:count(d.get(k)) for k in ('pending','processing','available','total')},
            'link':url(setting(PREFIX+'SEERR_PUBLIC_URL'),True)}

def sections(value):
    if not re.fullmatch(r'[1-9][0-9]{0,8}(?:\s*,\s*[1-9][0-9]{0,8}){0,3}',value): return []
    return list(dict.fromkeys(x.strip() for x in value.split(',')))

def text(value,limit=100):
    return ' '.join(value.split())[:limit] if isinstance(value,str) else ''

async def plex():
    base,key=setting(PREFIX+'PLEX_URL'),setting(PREFIX+'PLEX_TOKEN')
    ids=sections(setting(PREFIX+'PLEX_SECTIONS'))
    if not base or not key or not ids: return status('not_configured')
    headers={'X-Plex-Token':key,'X-Plex-Client-Identifier':'blackmans-homehub-summaries','X-Plex-Product':'HomeHub','X-Plex-Container-Start':'0','X-Plex-Container-Size':'5'}
    async def recent(section):
        d=await get_json(base,f'/library/sections/{section}/recentlyAdded',headers)
        c=d.get('MediaContainer')
        if not isinstance(c,dict): raise ServiceError('invalid_response')
        rows=c.get('Metadata',[]) if c.get('size')==0 else c.get('Metadata')
        if not isinstance(rows,list): raise ServiceError('invalid_response')
        result=[]
        for item in rows[:5]:
            if not isinstance(item,dict) or item.get('type') not in ('movie','show','season','episode'): continue
            title=text(item.get('title'))
            stamp=item.get('addedAt')
            if not title or type(stamp) is not int or not 0<stamp<=4102444800: continue
            if item['type'] in ('episode','season') and text(item.get('grandparentTitle') or item.get('parentTitle')):
                title=text(item.get('grandparentTitle') or item.get('parentTitle'))+' — '+title
            result.append((stamp,title[:145]))
        return result
    groups=await asyncio.gather(*(recent(i) for i in ids),return_exceptions=True)
    if all(isinstance(g,Exception) for g in groups): raise groups[0]
    items=sorted({(stamp,title) for g in groups if not isinstance(g,Exception) for stamp,title in g},reverse=True)[:5]
    return {'status':'partial' if any(isinstance(g,Exception) for g in groups) else 'available',
            'recent':[{'title':title,'added':datetime.fromtimestamp(stamp,TZ).date().isoformat()} for stamp,title in items],
            'link':url(setting(PREFIX+'PLEX_PUBLIC_URL'),True)}

async def bounded(coro):
    try: return await asyncio.wait_for(coro,timeout=3)
    except ServiceError as e: return status(e.status)
    except (Exception,): return status('unavailable')

async def summary(user,db):
    if not active(user): return {}
    jobs={'paperless':paperless(user,db)}
    if admin(user): jobs.update(seerr=seerr(),plex=plex())
    results=await asyncio.gather(*(bounded(c) for c in jobs.values()))
    return dict(zip(jobs,results))

@router.get('/config')
async def config(response:Response, user=Depends(get_current_user), db=Depends(get_db)):
    response.headers['Cache-Control']='private, no-store'
    return await summary(user,db)

def card(key,title,icon,lines,d):
    result=dict(id=key,title=title,icon=icon,lines=lines[:6])
    if d.get('link'): result['link']=d['link']
    return result

def cards(data):
    result=[]
    for key,d in data.items():
        if d['status'] not in ('available','partial'):
            if d['status'] in ('not_configured','no_account'): continue
            title,icon={'paperless':('My documents','book'),'seerr':('Media requests','movie'),'plex':('Recently added to Plex','movie')}[key]
            result.append(card(key,title,icon,['Summary unavailable — open Control Centre.'],d));continue
        if key=='paperless':
            lines=[f"{d['total']} documents visible to you", 'Added in last 7 calendar days: '+str(d['added_7_days']) if d['added_7_days'] is not None else 'Recent count unavailable', 'Inbox: '+str(d['inbox']) if d['inbox'] is not None else 'Inbox count unavailable']
            result.append(card(key,'My documents','book',lines,d))
        elif key=='seerr': result.append(card(key,'Media requests','movie',[f"Pending approval: {d['pending']}",f"Approved, not fully available: {d['processing']}",f"Available approved requests: {d['available']}"],d))
        else:
            lines=[r['title'] for r in d['recent']] or ['No recent items returned.']
            if d['status']=='partial': lines.append('Some selected libraries unavailable.')
            result.append(card(key,'Recently added to Plex','movie',lines,d))
    return result

class HomePlugin(Plugin):
    def __init__(self): super().__init__(id=ID,name='Household Service Summaries',version='0.1.0')
    def routers(self): return [router]
    async def today_cards(self,user,db): return cards(await summary(user,db))
