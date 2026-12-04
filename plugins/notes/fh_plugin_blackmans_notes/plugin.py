"""Shared household notes; plain text only, no notifications or external calls."""
from urllib.parse import urlsplit
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.plugins import Plugin, get_setting
from app.core.security import get_current_user
from . import state
ID='blackmans_notes'
router=APIRouter(prefix='/api/plugins/'+ID)
class Note(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:str=Field(min_length=1,max_length=60)
    body:str=Field(default='',max_length=2000)
    pinned:bool=True
    @field_validator('title','body')
    @classmethod
    def clean(cls,v):
        if any(ord(c)<32 and c not in '\n\t\r' for c in v): raise ValueError('Invalid text')
        return v.strip()
    @field_validator('title')
    @classmethod
    def title_required(cls,v):
        if not v or any(c in v for c in '\n\r\t'): raise ValueError('Enter a single-line title')
        return v
class Config(BaseModel):
    model_config=ConfigDict(extra='forbid')
    notes:list[Note]=Field(default_factory=list,max_length=20)
class Update(BaseModel):
    model_config=ConfigDict(extra='forbid')
    revision:int=Field(ge=0)
    config:Config
def configuration(): return state.read(ID,Config().model_dump(mode='json'))
@router.get('/config')
async def get_config(user=Depends(get_current_user)):
    d=configuration(); d['editable']=state.can_edit(user); return d
@router.put('/config')
async def put_config(data:Update,user=Depends(state.edit_user)):
    return state.save(ID,data.revision,data.config.model_dump(mode='json'))
class HomePlugin(Plugin):
    def __init__(self): super().__init__(id=ID,name='Household Notes',version='0.1.0')
    def routers(self): return [router]
    async def today_cards(self,user,db):
        if not user or not getattr(user,'is_active',True): return []
        pinned=[n for n in configuration()['config']['notes'] if n['pinned']]
        lines=[]
        for n in pinned[:5]:
            body=' '.join(n['body'].split()); text=n['title']+(' — '+body if body else '')
            lines.append(text[:157]+'…' if len(text)>160 else text)
        if len(pinned)>5: lines.append(f'{len(pinned)-5} more pinned notes in Control Centre')
        if not lines: lines=['No pinned household notes.']
        c=dict(id='notes',title='Household notes',icon='book',lines=lines)
        url=str(get_setting('BLACKMANS_NOTES_MANAGER_URL','') or '')
        try:
            u=urlsplit(url)
            if (u.scheme=='https' and u.hostname and u.hostname.isascii() and '%' not in u.netloc
                and u.username is None and u.password is None and not u.query and not u.fragment
                and len(url)<=500 and not any(ch.isspace() or ord(ch)<32 or ch=='\\' for ch in url)):
                _=u.port
                c['link']=url
        except ValueError: pass
        return [c]
