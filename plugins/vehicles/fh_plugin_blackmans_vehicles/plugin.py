import calendar
from datetime import date, datetime
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, ConfigDict
from app.plugins import Plugin, get_setting
from app.core.security import get_current_user
from . import state

ID='blackmans_vehicles'
router=APIRouter(prefix='/api/plugins/'+ID)
class Vehicle(BaseModel):
    model_config=ConfigDict(extra='forbid', str_strip_whitespace=True)
    nickname: str = Field(min_length=1,max_length=40)
    model: str = Field(default='',max_length=60)
    service: date|None = None
    km: int|None = Field(default=None,ge=1,le=10_000_000)
    rego: date|None = None
class Config(BaseModel):
    model_config=ConfigDict(extra='forbid')
    vehicles: list[Vehicle] = Field(default_factory=list,max_length=2)
class Update(BaseModel):
    revision: int = Field(ge=0)
    config: Config

def today(): return datetime.now(ZoneInfo('Australia/Perth')).date()
def display_date(raw): return date.fromisoformat(raw).strftime('%d/%m/%Y') if raw else 'Not set'
def remaining(raw, now=None):
    if not raw: return 'Not set'
    due=date.fromisoformat(raw); now=now or today(); n=(due-now).days
    if n<0: return f'🔴 Overdue by {-n} day'+('s' if n!=-1 else '')
    if n==0: return '🔴 Due today'
    months=(due.year-now.year)*12+due.month-now.month
    def add(m):
        y,mo=divmod(now.year*12+now.month-1+m,12); mo+=1
        return date(y,mo,min(now.day,calendar.monthrange(y,mo)[1]))
    if add(months)>due: months-=1
    days=(due-add(months)).days
    icon='🟢' if n>60 else '🟡' if n>30 else '🟠' if n>7 else '🔴'
    parts=[]
    if months: parts.append(f'{months} month'+('s' if months!=1 else ''))
    if days: parts.append(f'{days} day'+('s' if days!=1 else ''))
    return f'{icon} '+', '.join(parts)+' remaining'
def configuration(): return state.read(ID,{'vehicles':[]})
@router.get('/config')
async def get_config(user=Depends(get_current_user)):
    return {**configuration(),'editable':state.can_edit(user)}
@router.put('/config')
async def put_config(data:Update,user=Depends(state.edit_user)):
    return state.save(ID,data.revision,data.config.model_dump(mode='json'))
class HomePlugin(Plugin):
    def __init__(self): super().__init__(id=ID,name='Household Vehicles',version='0.1.0')
    def routers(self): return [router]
    async def today_cards(self,user,db):
        cards=[]
        for i,v in enumerate(configuration()['config']['vehicles'],1):
            service=v['service']; km=v['km']; rego=v['rego']
            target=' or '.join(filter(None,[display_date(service) if service else '',f'{km:,} km' if km else ''])) or 'Not set'
            cards.append(dict(id=f'vehicle{i}',title=' – '.join(filter(None,[v['nickname'],v['model']]))[:60],icon='directions_car',lines=[f'Next service: {target}',remaining(service) if service else 'No date countdown set',f'Rego due: {display_date(rego)}',remaining(rego)]))
        cards=cards or [dict(id='setup',title='Household vehicles',icon='directions_car',lines=['Configure vehicles in HomeHub Control Centre.'])]
        url=str(get_setting('BLACKMANS_VEHICLES_MANAGER_URL','') or '')
        if url.startswith('https://'):
            for card in cards: card['link']=url
        return cards
