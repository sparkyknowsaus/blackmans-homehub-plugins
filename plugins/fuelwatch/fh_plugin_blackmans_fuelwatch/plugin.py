"""Official RSS only; date-bound quotes, shared configuration and comparable history."""
import asyncio, hashlib, json, logging, math, re, time, urllib.request, urllib.parse, xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from contextlib import closing
from fastapi import APIRouter, Depends, BackgroundTasks
from pydantic import BaseModel, Field, ConfigDict, field_validator
from app.plugins import Plugin
from app.core.security import get_current_user
from . import state
ID='blackmans_fuelwatch'; TZ=ZoneInfo('Australia/Perth'); LOG=logging.getLogger(__name__)
FEED='https://www.fuelwatch.wa.gov.au/fuelwatch/fuelWatchRSS'; HOME='https://www.fuelwatch.wa.gov.au/'
PRODUCTS={1:'Unleaded 91',2:'Premium 95',4:'Diesel',5:'LPG',6:'Premium 98',10:'E85',11:'Brand diesel'}
router=APIRouter(prefix='/api/plugins/'+ID); _lock=asyncio.Lock(); _attempt={}; _errors=set()
class Profile(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True,allow_inf_nan=False)
    name:str=Field(min_length=1,max_length=40)
    product:int
    latitude:float=Field(ge=-36,le=-13)
    longitude:float=Field(ge=112,le=130)
    radius:float=Field(ge=1,le=50)
    litres:float=Field(default=60,ge=1,le=200)
    @field_validator('product')
    @classmethod
    def product_valid(cls,v):
        if v not in PRODUCTS:raise ValueError('Unsupported fuel type')
        return v
class Config(BaseModel):
    model_config=ConfigDict(extra='forbid')
    profiles:list[Profile]=Field(default_factory=list,max_length=2)
class Update(BaseModel):
    revision:int=Field(ge=0)
    config:Config

def now():return datetime.now(TZ)
def period(t):return (t-timedelta(hours=6)).date()
def scope(p):return hashlib.sha256(json.dumps([int(p['product']),float(p['latitude']),float(p['longitude']),float(p['radius'])],separators=(',',':')).encode()).hexdigest()
def distance(a,b,c,d):
    a,b,c,d=map(math.radians,(a,b,c,d));x=math.sin((c-a)/2)**2+math.cos(a)*math.cos(c)*math.sin((d-b)/2)**2
    return 6371*2*math.asin(math.sqrt(min(1,max(0,x))))
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError('Unexpected FuelWatch redirect')
def fetch(product,day):
    url=FEED+'?'+urllib.parse.urlencode({'Product':product,'Day':day})
    req=urllib.request.Request(url,headers={'User-Agent':'HomeHub personal FuelWatch dashboard/0.1','Accept':'application/rss+xml, application/xml, text/xml'})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=12) as r: raw=r.read(4*1024*1024+1)
    return raw

def parse(raw,expected,product):
    if len(raw)>4*1024*1024 or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Invalid XML envelope')
    root=ET.fromstring(raw); ch=root.find('channel')
    if root.tag!='rss' or ch is None or 'fuelwatch' not in (ch.findtext('title') or '').lower():raise ValueError('Unexpected RSS channel')
    rows=ch.findall('item')
    if len(rows)>5000:raise ValueError('Too many stations')
    result=[]; seen={}
    for item in rows:
        text=lambda k:(item.findtext(k) or '').strip()
        if text('date')!=expected.isoformat():raise ValueError('Incorrect price period')
        if text('product') and text('product')!=str(product):raise ValueError('Incorrect fuel type')
        price=float(text('price')); lat=float(text('latitude')); lon=float(text('longitude'))
        if not (0<price<=1000 and -36<=lat<=-13 and 112<=lon<=130):raise ValueError('Invalid price or coordinates')
        name=text('trading-name'); address=text('address'); suburb=text('location')
        if not name or not suburb:raise ValueError('Station identity missing')
        restrictions=text('restrictions'); availability=' '.join(text(k) for k in ('availability','fuel-availability','fuel-status','status','description')).lower()
        if restrictions.lower().strip('; ') not in ('','none','no restrictions','n/a') or re.search(r'\b(out of stock|out of fuel|unavailable|sold out|no fuel|temporarily closed)\b',availability):continue
        key=(name.casefold(),address.casefold(),suburb.casefold(),lat,lon)
        if key in seen:
            if seen[key]!=price:raise ValueError('Conflicting station prices')
            continue
        seen[key]=price
        result.append(dict(name=name[:120],address=address[:150],suburb=suburb[:80],price=price,latitude=lat,longitude=lon))
    return result

def nearby(rows,p):
    found=[]
    for s in rows:
        km=distance(p['latitude'],p['longitude'],s['latitude'],s['longitude'])
        if km<=p['radius']:
            found.append({**s,'km':round(km,2),'url':'https://www.google.com/maps/search/?'+urllib.parse.urlencode({'api':1,'query':f"{s['latitude']},{s['longitude']}"})})
    return sorted(found,key=lambda x:(x['price'],x['km'],x['name']))
def connect():
    c=state.connect(ID);c.execute('CREATE TABLE IF NOT EXISTS quotes(scope TEXT,day TEXT,payload TEXT,stamp REAL,PRIMARY KEY(scope,day))');return c

def record(p,day,rows,t):
    n=nearby(rows,p);payload={'cheapest':n[:3],'nearest':min(n,key=lambda x:x['km']) if n else None,'count':len(n)}
    with closing(connect()) as c,c:
        c.execute('INSERT OR REPLACE INTO quotes VALUES(?,?,?,?)',(scope(p),day.isoformat(),json.dumps(payload,allow_nan=False),t.timestamp()))
        c.execute('DELETE FROM quotes WHERE day<?',((period(t)-timedelta(days=45)).isoformat(),))
        # Limit obsolete configuration scopes too.
        c.execute('DELETE FROM quotes WHERE rowid IN (SELECT rowid FROM quotes ORDER BY stamp DESC LIMIT -1 OFFSET 500)')
def configuration():return state.read(ID,{'profiles':[]})
def report(p,t):
    day=period(t); key=scope(p)
    with closing(connect()) as c:
        rows={d:(json.loads(raw),stamp) for d,raw,stamp in c.execute('SELECT day,payload,stamp FROM quotes WHERE scope=?',(key,))}
    def current(d):
        row=rows.get(d.isoformat());return row[0] if row and 0<=t.timestamp()-row[1]<=4*3600 and (key,d.isoformat()) not in _errors else None
    cur=current(day); tomorrow=current(day+timedelta(days=1)) if t.hour>=14 and (t.hour>14 or t.minute>=30) else None
    history=[]
    for offset in range(7,0,-1):
        d=day-timedelta(days=offset); row=rows.get(d.isoformat())
        if row and row[0]['cheapest']:
            observed=datetime.fromtimestamp(row[1],TZ)
            published=(observed.date()==d-timedelta(days=1) and (observed.hour,observed.minute)>=(14,30))
            if period(observed)==d or published:
                history.append({'day':d.isoformat(),'price':row[0]['cheapest'][0]['price'],'advance_published':published})
    avg=round(sum(x['price'] for x in history)/7,1) if len(history)==7 else None
    price=cur['cheapest'][0]['price'] if cur and cur['cheapest'] else None
    delta=round(avg-price,1) if avg is not None and price is not None else None
    advice='Building 7-day history' if avg is None else 'Current price unavailable' if delta is None else 'Excellent day to refuel' if delta>=10 else 'Good day to refuel' if delta>=5 else 'Expensive day to refuel' if delta<=-10 else 'Consider waiting' if delta<=-5 else 'Normal pricing'
    tomprice=tomorrow['cheapest'][0]['price'] if tomorrow and tomorrow['cheapest'] else None
    tomorrow_advice='Tomorrow is at least 5 c/L cheaper; consider waiting if practical.' if price is not None and tomprice is not None and price-tomprice>=5 else None
    return {'tomorrow_advice':tomorrow_advice,'name':p['name'],'fuel':PRODUCTS[p['product']],'day':day.isoformat(),'today':cur,'tomorrow':tomorrow,'history':history,'average':avg,'advice':advice,'saving':round(delta*p['litres']/100,2) if delta is not None else None}
@router.get('/config')
async def get_config(user=Depends(get_current_user)):
    d=configuration();return {**d,'editable':state.can_edit(user),'reports':[report(p,now()) for p in d['config']['profiles']]}
@router.put('/config')
async def put_config(data:Update,background_tasks:BackgroundTasks,user=Depends(state.edit_user)):
    saved=state.save(ID,data.revision,data.config.model_dump(mode='json'))
    background_tasks.add_task(refresh)
    return saved
def advice_marker(advice):
    return {'Excellent day to refuel':'🟢','Good day to refuel':'🟢','Normal pricing':'🟡','Consider waiting':'🟠','Expensive day to refuel':'🔴'}.get(advice,'⚪')
async def refresh():
    async with _lock:
        t=now();profiles=configuration()['config']['profiles']; day=period(t)
        targets=[('yesterday' if t.hour<6 else 'today',day)]
        if (t.hour,t.minute)>=(14,30):targets.append(('tomorrow',day+timedelta(days=1)))
        for product in sorted({p['product'] for p in profiles}):
            for label,d in targets:
                relevant=[p for p in profiles if p['product']==product]; keys=tuple(sorted(scope(p) for p in relevant)); k=(product,label,d.isoformat(),keys); last=_attempt.get(k)
                if last and t.timestamp()-last[0]<(3*3600 if last[1] else 900):continue
                try:
                    raw=await asyncio.to_thread(fetch,product,label);rows=parse(raw,d,product)
                    if not rows:raise ValueError('No usable feed quotes')
                    for p in relevant:
                        record(p,d,rows,t);_errors.discard((scope(p),d.isoformat()))
                    _attempt[k]=(t.timestamp(),True)
                    LOG.info('FuelWatch refreshed product %s / %s: %s usable stations',product,label,len(rows))
                except Exception as e:
                    _attempt[k]=(t.timestamp(),False)
                    for p in relevant:_errors.add((scope(p),d.isoformat()))
                    LOG.warning('FuelWatch refresh failed for product %s / %s: %s',product,label,type(e).__name__)
        for k in list(_attempt):
            if t.timestamp()-_attempt[k][0]>86400:del _attempt[k]
        _errors.intersection_update({(scope(p),d.isoformat()) for p in profiles for _,d in targets})

class HomePlugin(Plugin):
    schedule_minutes=5
    def __init__(self):super().__init__(id=ID,name='FuelWatch WA',version='0.1.1')
    def routers(self):return [router]
    async def scheduled(self,db):
        if not _lock.locked():
            await refresh()
    async def today_cards(self,user,db):
        profiles=configuration()['config']['profiles'];cards=[]
        for i,p in enumerate(profiles,1):
            r=report(p,now()); cur=r['today'];link=HOME
            lines=['Price data unavailable or stale.']
            if cur and not cur['cheapest']:lines=['No unrestricted reported stations in radius.']
            if cur and cur['cheapest']:
                s=cur['cheapest'][0];link=s['url']; n=cur['nearest'];tom=r['tomorrow']; lines=[f"{r['fuel']} · {s['price']:.1f} c/L",f"{s['name']} · {s['km']:.1f} km straight-line",f"Closest: {n['name']} · {n['price']:.1f} c/L",f"Tomorrow: {tom['cheapest'][0]['price']:.1f} c/L" if tom and tom['cheapest'] else 'Tomorrow: not available',f"{advice_marker(r['advice'])} {r['advice']} · Avg {r['average']:.1f} c/L" if r['average'] is not None else f"⚪ History {len(r['history'])}/7 days · building average",'FuelWatch WA · reported prices, check availability']
            cards.append(dict(id=f'fuel{i}',title=('FuelWatch – '+p['name'])[:60],icon='local_shipping',lines=[x[:160] for x in lines],link=link))
        return cards or [dict(id='setup',title='FuelWatch WA',icon='local_shipping',lines=['Configure fuel preferences in HomeHub Control Centre.'],link=HOME)]
