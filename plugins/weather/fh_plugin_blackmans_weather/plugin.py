import asyncio
import json
import logging
import math
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict, model_validator
from app.plugins import Plugin, get_setting
from app.core.security import get_current_user
from app.config import settings
from . import state

ID='blackmans_weather'
router=APIRouter(prefix='/api/plugins/'+ID)
TZ=ZoneInfo('Australia/Perth')
BOM_FEED='https://www.bom.gov.au/fwo/IDZ00060.warnings_wa.xml'
BOM_LINK_HOSTS=frozenset(('bom.gov.au','www.bom.gov.au','reg.bom.gov.au'))
BOM_PAGE='https://www.bom.gov.au/weather-and-climate/warnings-and-alerts?stateName=Western+Australia'
BOM_FORECAST_PAGE='https://www.bom.gov.au/location/australia'
BOM_LOCATIONS={
    'rockingham':(-32.28,115.73,'https://www.bom.gov.au/location/australia/western-australia/lower-west/bwa_pt055-rockingham'),
    'garden island':(-32.24,115.68,'https://www.bom.gov.au/places/wa/3N5Z/'),
}
FORECAST_CREDIT='Open-Meteo (adapted) · CC BY 4.0 · https://open-meteo.com/'
GEOCODE='https://geocoding-api.open-meteo.com/v1/search'
_location_last=None
LOG=logging.getLogger(__name__)
_cache={}; _lock=asyncio.Lock()
class Config(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True,allow_inf_nan=False)
    name:str=Field(default='',max_length=60)
    latitude:float|None=Field(default=None,ge=-90,le=90)
    longitude:float|None=Field(default=None,ge=-180,le=180)
    weather:bool=True
    uv:bool=True
    warnings:bool=True
    @model_validator(mode='after')
    def coordinates(self):
        if (self.latitude is None)!=(self.longitude is None): raise ValueError('Set both coordinates or leave both blank')
        return self
class Update(BaseModel):
    revision:int=Field(ge=0)
    config:Config

def wa_bounds(lat,lon):
    # Bounding box is a sanity check, not an exact state boundary.
    return -36<=lat<=-13 and 112<=lon<=129.01

class LocationQuery(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    query:str=Field(min_length=3,max_length=80)

def search_locations(query):
    # Permit the common "Rockingham, WA" form as well as bare names/postcodes.
    query=query.strip()
    for suffix in (', western australia', ', wa', ' western australia', ' wa'):
        if query.casefold().endswith(suffix):
            query=query[:-len(suffix)].strip(); break
    if len(query)<3: return []
    url=GEOCODE+'?'+urllib.parse.urlencode(dict(name=query,countryCode='AU',count=100,language='en',format='json'))
    obj=json.loads(download(url,262144))
    if not isinstance(obj,dict) or obj.get('error'): raise ValueError('Invalid location response')
    rows=obj.get('results',[])
    if not isinstance(rows,list) or len(rows)>100: raise ValueError('Invalid location results')
    result=[]; seen=set()
    for row in rows:
        if not isinstance(row,dict) or row.get('country_code')!='AU' or row.get('admin1')!='Western Australia': continue
        label=row.get('name')
        lat=row.get('latitude'); lon=row.get('longitude')
        if not isinstance(label,str) or not label.strip() or any(ord(c)<32 for c in label): continue
        if number(lat) is None or number(lon) is None or not wa_bounds(lat,lon): continue
        key=(label.casefold(),lat,lon)
        if key in seen: continue
        seen.add(key)
        postcodes=row.get('postcodes',[])
        postcode=', '.join(dict.fromkeys(x for x in postcodes[:10] if isinstance(x,str) and len(x)==4 and x.isascii() and x.isdigit())) if isinstance(postcodes,list) else ''
        result.append(dict(name=label.strip()[:60],region='WA',latitude=lat,longitude=lon,postcodes=postcode))
        if len(result)>=20: break
    return result

@router.post('/locations')
async def locations(data:LocationQuery,user=Depends(state.edit_user)):
    global _location_last
    t=time.monotonic()
    if _location_last is not None and t-_location_last<3: raise HTTPException(429,'Please wait a moment before another suburb search.')
    _location_last=t
    try: return {'locations':await asyncio.to_thread(search_locations,data.query)}
    except Exception: raise HTTPException(502,'Location search unavailable. Enter WA coordinates manually.') from None

def configuration(): return state.read(ID,Config().model_dump(mode='json'))
def location(cfg):
    lat=cfg['latitude']; lon=cfg['longitude']
    if lat is None:
        lat=get_setting('WEATHER_LATITUDE',getattr(settings,'weather_latitude',None)); lon=get_setting('WEATHER_LONGITUDE',getattr(settings,'weather_longitude',None))
    lat,lon=float(lat),float(lon)
    if not wa_bounds(lat,lon): raise ValueError('Weather location outside WA coverage')
    return lat,lon

def name(cfg): return cfg['name'] or str(get_setting('WEATHER_LOCATION_NAME',getattr(settings,'weather_location_name','Weather')) or 'Weather')
def bom_location_page(cfg):
    # Only link to verified local pages; do not guess BOM's location identifiers.
    key=' '.join(name(cfg).casefold().split())
    known=BOM_LOCATIONS.get(key)
    if known:
        try:
            lat,lon=location(cfg)
            if abs(lat-known[0])<=0.10 and abs(lon-known[1])<=0.10:
                return known[2]
        except (ValueError,TypeError,KeyError): pass
    return BOM_FORECAST_PAGE

class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        old=urllib.parse.urlparse(req.full_url); new=urllib.parse.urlparse(newurl)
        if new.scheme!='https' or new.hostname!=old.hostname or new.port not in (None,443) or new.username or new.password: raise ValueError('Unexpected feed redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)
def download(url,max_bytes=1_000_000):
    opener=urllib.request.build_opener(SafeRedirect())
    req=urllib.request.Request(url,headers={'User-Agent':'HomeHub personal weather dashboard/0.1','Accept':'application/json, application/rss+xml, application/xml, text/xml'})
    with opener.open(req,timeout=8) as response: data=response.read(max_bytes+1)
    if len(data)>max_bytes: raise ValueError('Feed too large')
    return data

def fetch(lat,lon):
    q=urllib.parse.urlencode(dict(latitude=lat,longitude=lon,timezone='Australia/Perth',forecast_days=1,current='temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,wind_direction_10m',daily='temperature_2m_max,temperature_2m_min,precipitation_probability_max,uv_index_max'))
    data=json.loads(download('https://api.open-meteo.com/v1/forecast?'+q))
    if not isinstance(data.get('current'),dict) or not isinstance(data.get('daily'),dict) or data.get('error'): raise ValueError('Unexpected forecast response')
    if not data['daily'].get('time') or data['daily']['time'][0]!=datetime.now(TZ).date().isoformat(): raise ValueError('Forecast is not for today')
    return data

def safe_bom_link(raw):
    try:
        p=urllib.parse.urlsplit(raw.strip())
        if p.scheme not in ('http','https') or p.hostname not in BOM_LINK_HOSTS or p.username or p.password or p.port not in (None,80,443): return None
        return urllib.parse.urlunsplit(('https',p.hostname,p.path,p.query,''))
    except (ValueError,AttributeError): return None

def parse_warnings(raw):
    if b'\x00' in raw or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper(): raise ValueError('Unexpected XML declaration')
    root=ET.fromstring(raw)
    if root.tag!='rss': raise ValueError('Not RSS')
    channel=root.find('channel')
    title=channel.findtext('title','') if channel is not None else ''
    if 'warning' not in title.lower() or ('western australia' not in title.lower() and 'west australia' not in title.lower()): raise ValueError('Unexpected warning feed')
    results=[]; seen=set()
    for item in channel.findall('item'):
        title=' '.join(item.findtext('title','').split()); link=safe_bom_link(item.findtext('link',''))
        if not title or not link: raise ValueError('Warning without direct official link')
        if (title,link) not in seen: results.append({'title':title[:400],'url':link}); seen.add((title,link))
    if len(results)>250: raise ValueError('Too many warnings')
    return results

def fetch_warnings(): return parse_warnings(download(BOM_FEED))
def condition(code):
    if code==0:return 'Clear','wb_sunny'
    if code in (1,2,3):return ('Partly cloudy' if code<3 else 'Overcast'),'cloud'
    if code in (45,48):return 'Fog','cloud'
    if code in (95,96,99):return 'Thunderstorms','warning'
    if code in (71,73,75,77,85,86):return 'Snow','cloud'
    if code in (51,53,55,56,57,61,63,65,66,67,80,81,82):return 'Rain or showers','water_drop'
    return 'Conditions unavailable','cloud'
def rain(p): return 'No rain forecast' if p==0 else 'Very unlikely' if p<=10 else 'Low' if p<=30 else 'Moderate' if p<=60 else 'High' if p<=85 else 'Very likely' if p<100 else 'Rain forecast as certain'
def uv_risk(uv):
    return ('Low','Protection generally not needed for brief exposure; protect during prolonged exposure.') if uv<3 else ('Moderate' if uv<6 else 'High' if uv<8 else 'Very high' if uv<11 else 'Extreme','SPF 50+, hat, clothing, sunglasses and shade.' if uv<8 else 'Full sun protection; minimise midday exposure.')
def number(value,lo=-math.inf,hi=math.inf):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not lo<=value<=hi: return None
    return value

def stamp(ts): return datetime.fromtimestamp(ts,TZ).strftime('%d/%m %I:%M %p')
def fresh(key,age):
    item=_cache.get(key)
    return item if item and 0<=time.time()-item['stamp']<=age else None

def card(id,title,icon,lines,link): return dict(id=id,title=title[:60],icon=icon,lines=lines,link=link)
def warning_view():
    item=fresh('warnings',900)
    if not item or _cache.get('warnings_error'): return {'status':'unavailable','items':[],'last_checked':None,'link':BOM_PAGE}
    return {'status':'available','items':item['data'],'last_checked':stamp(item['stamp']),'link':BOM_PAGE}

@router.get('/config')
async def get_config(user=Depends(get_current_user)):
    d=configuration(); d['editable']=state.can_edit(user); d['effective_name']=name(d['config']); d['warnings']=warning_view(); d['forecast_link']=bom_location_page(d['config'])
    try: d['effective_coordinates']=location(d['config'])
    except (ValueError,TypeError): d['effective_coordinates']=None
    return d
@router.put('/config')
async def put_config(data:Update,user=Depends(state.edit_user)):
    if data.config.latitude is not None and not wa_bounds(data.config.latitude,data.config.longitude):
        raise HTTPException(422,'Enter coordinates within Western Australia.')
    return state.save(ID,data.revision,data.config.model_dump(mode='json'))
class HomePlugin(Plugin):
    schedule_minutes=5
    def __init__(self): super().__init__(id=ID,name='Australian Weather Centre',version='0.1.3')
    def routers(self): return [router]
    async def scheduled(self,db):
        cfg=configuration()['config']
        async with _lock:
            if cfg['weather'] or cfg['uv']:
                try:
                    coords=location(cfg); prev=_cache.get('forecast'); attempt=_cache.get('forecast_attempt')
                    if not attempt or attempt[0]!=coords or time.time()-attempt[1]>=900 or (prev and prev['data']['daily']['time'][0]!=datetime.now(TZ).date().isoformat()):
                        _cache['forecast_attempt']=(coords,time.time())
                        data=await asyncio.to_thread(fetch,*coords)
                        _cache['forecast']=dict(data=data,stamp=time.time(),location=coords)
                except Exception as exc: LOG.warning('HomeHub forecast refresh failed: %s',type(exc).__name__)
            if cfg['warnings']:
                try:
                    data=await asyncio.to_thread(fetch_warnings); _cache['warnings']=dict(data=data,stamp=time.time()); _cache.pop('warnings_error',None)
                except Exception as exc:
                    _cache['warnings_error']=True
                    # Report our own validation reasons, without logging arbitrary response data.
                    reasons={'Unexpected feed redirect','Feed too large','Unexpected XML declaration','Not RSS','Unexpected warning feed','Warning without direct official link','Too many warnings'}
                    reason=str(exc) if isinstance(exc,ValueError) and str(exc) in reasons else type(exc).__name__
                    LOG.warning('HomeHub BOM refresh failed: %s',reason)
    async def today_cards(self,user,db):
        cfg=configuration()['config']; cards=[]; item=fresh('forecast',3600); local_page=bom_location_page(cfg)
        try:
            if not item or item['location']!=location(cfg) or item['data']['daily']['time'][0]!=datetime.now(TZ).date().isoformat(): item=None
        except (ValueError,TypeError,KeyError,IndexError): item=None
        if cfg['weather']:
            lines=['Forecast unavailable or stale; awaiting refresh.']; icon='cloud'
            if item:
                c=item['data']['current']; d=item['data']['daily']; daily=lambda k: (d.get(k) or [None])[0]
                desc,icon=condition(c.get('weather_code')); t=number(c.get('temperature_2m')); feels=number(c.get('apparent_temperature')); hi=number(daily('temperature_2m_max')); low=number(daily('temperature_2m_min')); p=number(daily('precipitation_probability_max'),0,100); wind=number(c.get('wind_speed_10m'),0); direction=number(c.get('wind_direction_10m'),0,360); humidity=number(c.get('relative_humidity_2m'),0,100)
                fmt=lambda v,suffix: f'{v:g}{suffix}' if v is not None else 'Unavailable'
                lines=[f'{fmt(t,"°C")} · {desc} · feels {fmt(feels,"°C")}',f'High {fmt(hi,"°")} / Low {fmt(low,"°")}',f'Peak hourly rain chance: {p:g}% – {rain(p)}' if p is not None else 'Rain chance unavailable',f'Wind {fmt(wind," km/h")} '+(['N','NE','E','SE','S','SW','W','NW'][round(direction/45)%8] if direction is not None else ''),f'Humidity {fmt(humidity,"%")}']
            if item: lines.append(FORECAST_CREDIT)
            cards.append(card('weather','Weather – '+name(cfg),icon,lines,local_page))
        if cfg['uv']:
            uv=number((item['data']['daily'].get('uv_index_max') or [None])[0],0) if item else None
            if uv is None: lines=['UV forecast unavailable']
            else:
                risk,advice=uv_risk(uv); lines=[f'Peak UV {uv:g} – {risk}',advice]
            if uv is not None: lines.append(FORECAST_CREDIT)
            cards.append(card('uv','UV forecast','wb_sunny',lines,local_page))
        if cfg['warnings']:
            w=warning_view(); items=w['items']
            if w['status']!='available': lines=['Warning feed unavailable or stale. Check official BOM warnings.']
            elif not items: lines=['No items in the WA feed; check official warnings.']
            else:
                lines=[f'{len(items)} item(s) in WA feed',items[0]['title'][:160], 'Source: Bureau of Meteorology. All warnings in Control Centre.']
            cards.append(card('warnings','WA weather warnings','warning',lines,items[0]['url'] if w['status']=='available' and items else BOM_PAGE))
        return cards
