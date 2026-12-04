"""Official RSS only; date-bound quotes, shared configuration and comparable history."""
import asyncio, hashlib, json, logging, math, re, time, urllib.request, urllib.parse, xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from contextlib import closing
from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
from app.plugins import Plugin
from app.core.security import get_current_user
from . import state, nsw
ID='blackmans_fuelwatch'; TZ=ZoneInfo('Australia/Perth'); LOG=logging.getLogger(__name__)
FEED='https://www.fuelwatch.wa.gov.au/fuelwatch/fuelWatchRSS'; HOME='https://www.fuelwatch.wa.gov.au/'
PRODUCTS={1:'Unleaded 91',2:'Premium 95',4:'Diesel',5:'LPG',6:'Premium 98',10:'E85',11:'Brand diesel',12:'E10'}
router=APIRouter(prefix='/api/plugins/'+ID); _lock=asyncio.Lock(); _attempt={}; _errors=set()
def provider(p):
    lat,lon=p['latitude'],p['longitude']
    if -36<=lat<=-13 and 112<=lon<=130:return 'WA'
    if -39<=lat<=-27 and 140<=lon<=155:return 'NSW'
    raise ValueError('Choose a reference location in WA or the NSW service area')

class Profile(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True,allow_inf_nan=False)
    name:str=Field(min_length=1,max_length=40)
    product:int
    latitude:float=Field(ge=-39,le=-13)
    longitude:float=Field(ge=112,le=155)
    radius:float=Field(ge=1,le=50)
    litres:float=Field(default=60,ge=1,le=200)
    @field_validator('product')
    @classmethod
    def product_valid(cls,v):
        if v not in PRODUCTS:raise ValueError('Unsupported fuel type')
        return v
    @model_validator(mode='after')
    def coverage(self):
        source=provider(self.model_dump())
        if source=='NSW' and self.product not in nsw.CODES:raise ValueError('Fuel type not supported by NSW FuelCheck')
        if source=='WA' and self.product==12:raise ValueError('E10 is only supported by the NSW provider')
        return self
class Config(BaseModel):
    model_config=ConfigDict(extra='forbid')
    profiles:list[Profile]=Field(default_factory=list,max_length=2)
class Update(BaseModel):
    revision:int=Field(ge=0)
    config:Config

def now():return datetime.now(TZ)
def period(t):return (t-timedelta(hours=6)).date()
def scope(p):
    # The original WA hash is deliberately byte-for-byte unchanged.
    parts=[int(p['product']),float(p['latitude']),float(p['longitude']),float(p['radius'])]
    if provider(p)=='NSW':parts.insert(0,'NSW')
    return hashlib.sha256(json.dumps(parts,separators=(',',':')).encode()).hexdigest()
def price_day(p,t):
    return t.astimezone(nsw.TZ).date() if provider(p)=='NSW' else period(t.astimezone(TZ))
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

def station_url(s,region):
    # Search for the named business, not a dropped pin. Keep links within
    # FamilienHub 1.0.1's 500-character card limit, including URL encoding.
    base='https://www.google.com/maps/search/?'
    def url(query):return base+urllib.parse.urlencode({'api':1,'query':query})
    def clean(key):return ' '.join(str(s.get(key) or '').split())
    name,address,suburb=map(clean,('name','address','suburb'))
    suffix=region+', Australia'
    if name and (address or suburb):
        full=url(', '.join(x for x in (name,address,suburb,suffix) if x))
        if len(full)<=500:return full
    # Incomplete or unusually long identity: preserve exact coordinates.
    return url(f"{s['latitude']},{s['longitude']}")

def nearby(rows,p):
    found=[];region=provider(p)
    for s in rows:
        km=distance(p['latitude'],p['longitude'],s['latitude'],s['longitude'])
        if km<=p['radius']:
            found.append({**s,'km':round(km,2),'url':station_url(s,region)})
    return sorted(found,key=lambda x:(x['price'],x['km'],x['name']))
def connect():
    c=state.connect(ID);c.execute('CREATE TABLE IF NOT EXISTS quotes(scope TEXT,day TEXT,payload TEXT,stamp REAL,PRIMARY KEY(scope,day))');return c

def record(p,day,rows,t):
    n=nearby(rows,p);payload={'cheapest':n[:3],'nearest':min(n,key=lambda x:x['km']) if n else None,'count':len(n)}
    with closing(connect()) as c,c:
        c.execute('INSERT OR REPLACE INTO quotes VALUES(?,?,?,?)',(scope(p),day.isoformat(),json.dumps(payload,allow_nan=False),t.timestamp()))
        c.execute('DELETE FROM quotes WHERE day<?',((price_day(p,t)-timedelta(days=45)).isoformat(),))
        # Limit obsolete configuration scopes too.
        c.execute('DELETE FROM quotes WHERE rowid IN (SELECT rowid FROM quotes ORDER BY stamp DESC LIMIT -1 OFFSET 500)')
def configuration():return state.read(ID,{'profiles':[]})
def report(p,t):
    source=provider(p); day=price_day(p,t); key=scope(p)
    t=t.astimezone(TZ) if source=='WA' else t.astimezone(nsw.TZ)
    with closing(connect()) as c:
        rows={d:(json.loads(raw),stamp) for d,raw,stamp in c.execute('SELECT day,payload,stamp FROM quotes WHERE scope=?',(key,))}
    def current(d):
        row=rows.get(d.isoformat())
        if not (row and 0<=t.timestamp()-row[1]<=(4*3600 if source=='WA' else 2*3600) and (key,d.isoformat()) not in _errors):return None
        # Refresh links in cached snapshots on read; no migration or API call.
        payload=row[0]
        return {**payload,'cheapest':[{**s,'url':station_url(s,source)} for s in payload['cheapest']],
                'nearest':{**payload['nearest'],'url':station_url(payload['nearest'],source)} if payload['nearest'] else None}
    cur=current(day); tomorrow=current(day+timedelta(days=1)) if source=='WA' and (t.hour,t.minute)>=(14,30) else None
    history=[]
    for offset in range(7,0,-1):
        d=day-timedelta(days=offset); row=rows.get(d.isoformat())
        if row and row[0]['cheapest']:
            observed=datetime.fromtimestamp(row[1],TZ if source=='WA' else nsw.TZ)
            published=(source=='WA' and observed.date()==d-timedelta(days=1) and (observed.hour,observed.minute)>=(14,30))
            if price_day(p,observed)==d or published:
                history.append({'day':d.isoformat(),'price':row[0]['cheapest'][0]['price'],'advance_published':published})
    avg=round(sum(x['price'] for x in history)/7,1) if len(history)==7 else None
    price=cur['cheapest'][0]['price'] if cur and cur['cheapest'] else None
    delta=round(avg-price,1) if avg is not None and price is not None else None
    advice='Building 7-day history' if avg is None else 'Current price unavailable' if delta is None else 'Excellent day to refuel' if delta>=10 else 'Good day to refuel' if delta>=5 else 'Expensive day to refuel' if delta<=-10 else 'Consider waiting' if delta<=-5 else 'Normal pricing'
    tomprice=tomorrow['cheapest'][0]['price'] if tomorrow and tomorrow['cheapest'] else None
    tomorrow_advice='Tomorrow is at least 5 c/L cheaper; consider waiting if practical.' if price is not None and tomprice is not None and price-tomprice>=5 else None
    return {'provider':source,'credentials_required':source=='NSW' and not nsw.configured(),'tomorrow_advice':tomorrow_advice,'name':p['name'],'fuel':PRODUCTS[p['product']],'day':day.isoformat(),'today':cur,'tomorrow':tomorrow,'history':history,'average':avg,'advice':advice,'saving':round(delta*p['litres']/100,2) if delta is not None else None}
class LocationQuery(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    query:str=Field(min_length=3,max_length=80)

_location_last=None

def search_locations(query):
    url='https://geocoding-api.open-meteo.com/v1/search?'+urllib.parse.urlencode({'name':query,'countryCode':'AU','count':20,'language':'en','format':'json'})
    req=urllib.request.Request(url,headers={'Accept':'application/json','User-Agent':'HomeHub personal location lookup/0.2'})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=10) as response:
        raw=response.read(262145)
    if len(raw)>262144:raise ValueError('Location response too large')
    obj=json.loads(raw)
    if not isinstance(obj,dict) or obj.get('error'):raise ValueError('Location service error')
    results=obj.get('results',[])
    if not isinstance(results,list) or len(results)>20:raise ValueError('Invalid location results')
    locations=[]
    for row in results:
        try:
            if row.get('country_code')!='AU':continue
            region={'Western Australia':'WA','New South Wales':'NSW'}.get(row.get('admin1'))
            if not region:continue
            lat=float(row['latitude']);lon=float(row['longitude']);name=str(row['name']).strip()
            if not name or provider({'latitude':lat,'longitude':lon})!=region:continue
            postcodes=row.get('postcodes') or []
            postcode=', '.join(str(x)[:10] for x in postcodes[:3]) if isinstance(postcodes,list) else ''
            locations.append({'name':name[:100],'region':region,'latitude':lat,'longitude':lon,'postcodes':postcode})
        except (KeyError,TypeError,ValueError,AttributeError):continue
    return locations

@router.post('/locations')
async def locations(data:LocationQuery,user=Depends(state.edit_user)):
    global _location_last
    t=time.monotonic()
    if _location_last is not None and t-_location_last<3:raise HTTPException(429,'Please wait a moment before another suburb search.')
    _location_last=t
    try:return {'locations':await asyncio.to_thread(search_locations,data.query)}
    except Exception:raise HTTPException(502,'Location search unavailable. Enter reference coordinates manually.') from None

@router.get('/config')
async def get_config(user=Depends(get_current_user)):
    d=configuration();return {**d,'editable':state.can_edit(user),'nsw_configured':nsw.configured(),'reports':[report(p,now()) for p in d['config']['profiles']]}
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
        wa=[p for p in profiles if provider(p)=='WA']
        for product in sorted({p['product'] for p in wa}):
            for label,d in targets:
                relevant=[p for p in wa if p['product']==product]; keys=tuple(sorted(scope(p) for p in relevant)); k=(product,label,d.isoformat(),keys); last=_attempt.get(k)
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
        await refresh_nsw([p for p in profiles if provider(p)=='NSW'],t)
        _errors.intersection_update({(scope(p),d.isoformat()) for p in wa for _,d in targets}|{(scope(p),price_day(p,t).isoformat()) for p in profiles if provider(p)=='NSW'})

def reserve_nsw(t):
    # Persist the throttle across restarts. At most one attempt/hour; even if every
    # attempt requires a new token, 2*744 calls/month is within the 2500 free quota.
    stamp=t.timestamp()
    with closing(connect()) as c,c:
        c.execute('CREATE TABLE IF NOT EXISTS nsw_attempt (id INTEGER PRIMARY KEY CHECK(id=1), stamp REAL NOT NULL)')
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT stamp FROM nsw_attempt WHERE id=1').fetchone()
        if old and stamp-old[0]<3600:return False
        c.execute('INSERT OR REPLACE INTO nsw_attempt VALUES(1,?)',(stamp,))
    return True

async def refresh_nsw(profiles,t):
    if not profiles or not nsw.configured():return
    if not reserve_nsw(t):return
    try:
        data=await asyncio.to_thread(nsw.fetch)
    except Exception as e:
        LOG.warning('NSW FuelCheck request failed: %s',type(e).__name__)
        for p in profiles:_errors.add((scope(p),price_day(p,t).isoformat()))
        return
    observed=now()
    for product in sorted({p['product'] for p in profiles}):
        relevant=[p for p in profiles if p['product']==product]
        try:
            rows=nsw.parse(data,product)
            for p in relevant:
                day=price_day(p,observed);record(p,day,rows,observed);_errors.discard((scope(p),day.isoformat()))
            LOG.info('NSW FuelCheck refreshed product %s: %s usable stations',product,len(rows))
        except Exception as e:
            for p in relevant:_errors.add((scope(p),price_day(p,observed).isoformat()))
            LOG.warning('NSW FuelCheck parse failed for product %s: %s',product,type(e).__name__)

class HomePlugin(Plugin):
    schedule_minutes=5
    def __init__(self):super().__init__(id=ID,name='Fuel Price Centre',version='0.2.2')
    def routers(self):return [router]
    async def scheduled(self,db):
        if not _lock.locked():
            await refresh()
    async def today_cards(self,user,db):
        profiles=configuration()['config']['profiles'];cards=[]
        for i,p in enumerate(profiles,1):
            r=report(p,now()); cur=r['today'];source=r['provider'];link=HOME if source=='WA' else nsw.HOME
            lines=['NSW FuelCheck: API credentials required.' if r['credentials_required'] else 'Price data unavailable or stale.']
            if cur and not cur['cheapest']:lines=['No unrestricted reported stations in radius.']
            if cur and cur['cheapest']:
                s=cur['cheapest'][0];link=s['url']; n=cur['nearest'];tom=r['tomorrow']; lines=[f"{r['fuel']} · {s['price']:.1f} c/L",f"{s['name']} · {s['km']:.1f} km straight-line",f"Closest: {n['name']} · {n['price']:.1f} c/L",f"Tomorrow: {tom['cheapest'][0]['price']:.1f} c/L" if tom and tom['cheapest'] else ('Tomorrow: not available' if source=='WA' else 'NSW prices may change during the day'),f"{advice_marker(r['advice'])} {r['advice']} · Avg {r['average']:.1f} c/L" if r['average'] is not None else f"⚪ History {len(r['history'])}/7 days · building average",('FuelWatch WA' if source=='WA' else 'NSW FuelCheck')+' · reported prices, check availability']
            cards.append(dict(id=f'fuel{i}',title=(('FuelWatch' if source=='WA' else 'FuelCheck')+' – '+p['name'])[:60],icon='local_shipping',lines=[x[:160] for x in lines],link=link))
        return cards or [dict(id='setup',title='Fuel Price Centre',icon='local_shipping',lines=['Configure fuel preferences in HomeHub Control Centre.'],link=HOME)]
