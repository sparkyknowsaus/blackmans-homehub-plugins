"""User-configured browser-only HTTPS navigation; never fetches shortcut URLs."""
from urllib.parse import urlsplit
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.plugins import Plugin, get_setting
from app.core.security import get_current_user
from . import state
ID='blackmans_shortcuts'
router=APIRouter(prefix='/api/plugins/'+ID)
def safe_url(v):
    if not v or len(v)>500 or any(c.isspace() or ord(c)<32 or c=='\\' for c in v): raise ValueError('Enter a valid HTTPS URL')
    try:
        p=urlsplit(v); port=p.port
        if p.scheme!='https' or not p.hostname or p.username is not None or p.password is not None or p.query or p.fragment: raise ValueError()
        if '%' in p.netloc or not p.hostname.isascii(): raise ValueError()
    except ValueError: raise ValueError('Use HTTPS with no credentials, query or fragment') from None
    return v
class Shortcut(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=50)
    url:str=Field(max_length=500)
    today:bool=False
    @field_validator('name')
    @classmethod
    def name_valid(cls,v):
        if not v.strip() or any(ord(c)<32 for c in v): raise ValueError('Enter a single-line name')
        return v.strip()
    @field_validator('url')
    @classmethod
    def url_valid(cls,v): return safe_url(v)
class Config(BaseModel):
    model_config=ConfigDict(extra='forbid')
    show_control:bool=True
    shortcuts:list[Shortcut]=Field(default_factory=list,max_length=12)
    @field_validator('shortcuts')
    @classmethod
    def validate_cards(cls,values):
        if sum(v.today for v in values)>4: raise ValueError('Pin at most four shortcuts to Today')
        return values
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
    def __init__(self): super().__init__(id=ID,name='Application Shortcuts',version='0.1.0')
    def routers(self): return [router]
    async def today_cards(self,user,db):
        if not user or not getattr(user,'is_active',True): return []
        cfg=configuration()['config']; cards=[]
        if cfg['show_control']:
            c=dict(id='control',title='HomeHub Control Centre',icon='build',lines=['Manage household settings'])
            try: c['link']=safe_url(str(get_setting('BLACKMANS_SHORTCUTS_MANAGER_URL','') or ''))
            except ValueError: c['lines']=['Configure the Control Centre URL in Administration.']
            cards.append(c)
        # Stable IDs based on URL and name, not position; avoid duplicates.
        import hashlib
        seen=set()
        for item in cfg['shortcuts']:
            if not item['today']: continue
            k=hashlib.sha256((item['name']+'\0'+item['url']).encode()).hexdigest()[:24]
            if k in seen: continue
            seen.add(k)
            cards.append(dict(id='app-'+k,title=item['name'],icon='extension',lines=['Open application'],link=item['url']))
        return cards[:5]
