import calendar
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, ConfigDict, model_validator
from app.plugins import Plugin, get_setting
from app.core.security import get_current_user
from . import state

ID='blackmans_bins'
router=APIRouter(prefix='/api/plugins/'+ID)
Colour=Literal['red','yellow','green']
Frequency=Literal['weekly','fortnightly','4weekly','monthly']
COLOURS={'red':'🔴 Red','yellow':'🟡 Yellow','green':'🟢 Green'}
def today(): return datetime.now(ZoneInfo('Australia/Perth')).date()
def occurs(day,anchor,freq):
    if day<anchor: return False
    if freq=='monthly':
        if day.weekday()!=anchor.weekday(): return False
        ordinal=(anchor.day-1)//7
        return (day.day-1)//7==ordinal or (ordinal==4 and day.day+7>calendar.monthrange(day.year,day.month)[1])
    return (day-anchor).days%{'weekly':7,'fortnightly':14,'4weekly':28}[freq]==0
def due(day,colour,anchor,freq,exceptions):
    if any(c==colour and replacement==day for (c,original),replacement in exceptions.items() if occurs(original,anchor,freq)): return True
    return occurs(day,anchor,freq) and (colour,day) not in exceptions
class Schedule(BaseModel):
    model_config=ConfigDict(extra='forbid')
    colour:Colour
    anchor:date
    frequency:Frequency
class ExceptionDate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    colour:Colour
    original:date
    replacement:date|None=None
class Config(BaseModel):
    model_config=ConfigDict(extra='forbid')
    weekday:int=Field(default=0,ge=0,le=6)
    schedules:list[Schedule]=Field(default_factory=list,max_length=3)
    exceptions:list[ExceptionDate]=Field(default_factory=list,max_length=40)
    remind:bool=False
    @model_validator(mode='after')
    def validate_dates(self):
        schedules={s.colour:s for s in self.schedules}
        if len(schedules)!=len(self.schedules): raise ValueError('Duplicate bin type')
        if any(s.anchor.weekday()!=self.weekday for s in self.schedules): raise ValueError('First collection date must match collection weekday')
        seen=set()
        for e in self.exceptions:
            k=(e.colour,e.original); s=schedules.get(e.colour)
            if k in seen or not s or not occurs(e.original,s.anchor,s.frequency): raise ValueError('Exception must identify a unique scheduled collection')
            if e.replacement and abs((e.replacement-e.original).days)>31: raise ValueError('Replacement must be within 31 days')
            seen.add(k)
        return self
class Update(BaseModel):
    revision:int=Field(ge=0)
    config:Config

def configuration(): return state.read(ID,Config().model_dump(mode='json'))
def upcoming(config,start,days):
    config=Config.model_validate(config)
    exc={(e.colour,e.original):e.replacement for e in config.exceptions}
    for i in range(days):
        day=start+timedelta(days=i)
        bins=[s.colour for s in config.schedules if due(day,s.colour,s.anchor,s.frequency,exc)]
        if bins: yield day,bins
@router.get('/config')
async def get_config(user=Depends(get_current_user)):
    d=configuration(); d['editable']=state.can_edit(user)
    d['upcoming']=[{'date':day.isoformat(),'bins':bins} for day,bins in upcoming(d['config'],today(),62)][:6]
    return d
@router.put('/config')
async def put_config(data:Update,user=Depends(state.edit_user)):
    return state.save(ID,data.revision,data.config.model_dump(mode='json'))
class HomePlugin(Plugin):
    schedule_minutes=5
    def __init__(self): super().__init__(id=ID,name='Bin Collection',version='0.1.0')
    def routers(self): return [router]
    async def today_cards(self,user,db):
        cfg=configuration()['config']; day=today()
        entries=list(upcoming(cfg,day,62))[:3]
        def timing(d):
            n=(d-day).days
            if n==0:return 'Today'
            if n==1:return 'Tomorrow'
            week=(n+day.weekday())//7
            return f'In {n} days'+(' · This week' if week==0 else ' · Next week' if week==1 else '')
        lines=[{'text':d.strftime('%a %d/%m')+': '+', '.join(COLOURS[b] for b in bins),'secondary':timing(d)} for d,bins in entries]
        if not lines: lines=['No collection scheduled in next 62 days.' if cfg['schedules'] else 'Configure bin schedules in HomeHub Control Centre.']
        c=dict(id='bins',title='Bin collection',icon='delete_outline',lines=lines)
        url=str(get_setting('BLACKMANS_BINS_MANAGER_URL','') or '')
        if url.startswith('https://'): c['link']=url
        return [c]
    async def scheduled(self,db):
        # Optional single HomeHub notification, no ntfy-specific second send.
        from contextlib import closing
        now=datetime.now(ZoneInfo('Australia/Perth')); cfg=configuration()['config']
        if not cfg['remind'] or not 18<=now.hour<23: return
        entries=list(upcoming(cfg,now.date()+timedelta(days=1),1))
        if not entries: return
        day,bins=entries[0]; key=day.isoformat()
        with closing(state.connect(ID)) as conn, conn:
            conn.execute('CREATE TABLE IF NOT EXISTS reminders (day TEXT PRIMARY KEY)')
            conn.execute('DELETE FROM reminders WHERE day < ?',((now.date()-timedelta(days=90)).isoformat(),))
            # Record attempt before delivery to prevent duplicate sends on restart.
            if conn.execute('INSERT OR IGNORE INTO reminders VALUES(?)',(key,)).rowcount!=1: return
        from app.plugins.api import notify
        await notify(ID,roles=['admin','partner'],title='Bin collection tomorrow',body=', '.join(COLOURS[b] for b in bins))
