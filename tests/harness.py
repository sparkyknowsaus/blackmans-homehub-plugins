"""Test fixture for the inspected FamilienHub 1.0.1 interfaces, not the live server."""
import sys, types, os, importlib, tempfile, logging
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass, field
from types import SimpleNamespace
from fastapi import FastAPI, Depends, Header, HTTPException
from fastapi.responses import HTMLResponse
from zoneinfo import ZoneInfo
ROOT=Path(__file__).resolve().parents[1]
TEMP=tempfile.TemporaryDirectory()
SETTINGS=SimpleNamespace(data_dir=TEMP.name, weather_latitude=-32.2, weather_longitude=115.7, weather_location_name='Test location')
CONFIG={'BLACKMANS_COUNTDOWNS_MANAGER_URL':'https://example.invalid/countdowns.html'}
@dataclass
class Plugin:
    id:str; name:str; version:str='1.0.0'; description:str=''; capabilities:frozenset=field(default_factory=frozenset); settings:tuple=(); builtin:bool=False; fallback:bool=False; family_tasks:bool=False
    schedule_minutes=None
@dataclass
class Setting:
    key:str; label:str; secret:bool=False; required:bool=True; help:str=''
class Column:
    def __eq__(self,other): return other
class User:
    id=Column()
    def __init__(self,id,role='partner',active=True): self.id=id; self.role=role; self.is_admin=role=='admin'; self.is_active=active
class HubEvent:
    id=Column()
USERS={'admin':User(1,'admin'),'partner':User(2),'child':User(3,'child')}
EVENTS={1:[],2:[],3:[]}; HUB=set(); FAIL=set(); NOTIFICATIONS=[]; DIRECT={}
class Query:
    def __init__(self,model): self.model=model; self.key=None
    def filter(self,key): self.key=key; return self
    def first(self):
        if self.model is HubEvent: return SimpleNamespace(id=self.key) if self.key in HUB else None
        return next((u for u in USERS.values() if u.id==self.key),None)
class DB:
    def query(self,m): return Query(m)
DB_INSTANCE=DB()
async def current(authorization:str|None=Header(default=None)):
    u=USERS.get((authorization or '').removeprefix('Bearer '))
    if not u or not u.is_active: raise HTTPException(401,'Authentication required')
    return u
def require_roles(*roles):
    async def dep(user=Depends(current)):
        if not user.is_admin and (user.role or 'partner') not in roles: raise HTTPException(403,'Forbidden')
        return user
    return dep
async def collect_events(db,user,days,start=None):
    if user.id in FAIL: raise RuntimeError('Simulated calendar outage')
    return EVENTS[user.id]
def parse(s):
    d=datetime.fromisoformat(s.replace('Z','+00:00'))
    return d.astimezone(ZoneInfo('Australia/Perth')).replace(tzinfo=None) if d.tzinfo else d
async def notify(*a,**kw): NOTIFICATIONS.append((a,kw)); return {'sent':True,'delivered':1}
def mod(name,**attrs):
    m=types.ModuleType(name);m.__dict__.update(attrs);sys.modules[name]=m;return m
for name in ('app','app.core','app.routers','app.models'): mod(name)
mod('app.plugins',Plugin=Plugin,get_setting=lambda k,d=None:CONFIG.get(k,d))
mod('app.plugins.base',Plugin=Plugin,Setting=Setting,CAPABILITIES=dict.fromkeys(('tasks','calendar','shopping','meal_source','meal_planning','documents','books','media_requests','weather','timetable','push_ntfy')))
mod('app.plugins.api',notify=notify)
mod('app.core.security',get_current_user=current,require_roles=require_roles)
mod('app.core.database',get_db=lambda:DB_INSTANCE)
mod('app.core.logging_config',get_logger=logging.getLogger)
mod('app.config',settings=SETTINGS)
class Connector:
    is_configured=True
    def __init__(self,user): self.user=user
    async def list_calendars(self):
        return [{'id':cid,'url':'https://example.invalid/'+cid} for (uid,cid) in DIRECT if uid==self.user.id]
    async def read_event(self,url,uid):
        result=DIRECT[(self.user.id,url.rsplit('/',1)[-1])]
        if isinstance(result,Exception): raise result
        return result
mod('app.routers.calendar',collect_events=collect_events,_parse=parse,_hub_active=lambda:True,_caldav_active=lambda:True,connector_for_user=lambda db,user:Connector(user),_hub_event=lambda row:row.event)
mod('app.models.user',User=User)
mod('app.models.hub',HubEvent=HubEvent)
MODULES={}; APP=FastAPI()
for key in ('countdowns','weather','vehicles','bins'):
    sys.path.insert(0,str(ROOT/'plugins'/key));m=importlib.import_module(f'fh_plugin_blackmans_{key}.plugin');MODULES[key]=m
    for router in [m.router]: APP.include_router(router,dependencies=[Depends(current)])
@APP.post('/api/auth/refresh')
async def refresh(): raise HTTPException(401,'Sign in')
@APP.post('/api/auth/login')
async def login(data:dict):
    if data.get('username') in USERS and data.get('password')=='test-only': return {'access_token':data['username']}
    raise HTTPException(401,'Invalid login')
@APP.get('/countdowns.html',response_class=HTMLResponse)
async def page(): return (ROOT/'plugins/countdowns/manager.html').read_text()
