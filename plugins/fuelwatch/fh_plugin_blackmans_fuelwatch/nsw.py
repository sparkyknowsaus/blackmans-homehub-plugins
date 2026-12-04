"""NSW FuelCheck read-only adapter. No credentials in persistent price records."""
import base64, hashlib, json, math, time, uuid, urllib.request, urllib.error
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from app.plugins import get_setting

BASE='https://api.onegov.nsw.gov.au'
HOME='https://www.fuelcheck.nsw.gov.au/'
TZ=ZoneInfo('Australia/Sydney')
CODES={1:'U91',2:'P95',4:'DL',5:'LPG',6:'P98',10:'E85',12:'E10'}
KEY='BLACKMANS_FUELWATCH_NSW_KEY'
SECRET='BLACKMANS_FUELWATCH_NSW_SECRET'
_token=None
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError('Unexpected NSW API redirect')
def credentials():
    return tuple(str(get_setting(k,'') or '').strip() for k in (KEY,SECRET))
def configured():return all(credentials())
def request(path,headers,limit):
    req=urllib.request.Request(BASE+path,headers={'Accept':'application/json','Content-Type':'application/json','User-Agent':'HomeHub-FuelPriceCentre/0.2.0',**headers})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=15) as response:
        raw=response.read(limit+1)
    if len(raw)>limit:raise ValueError('NSW response too large')
    obj=json.loads(raw)
    if not isinstance(obj,dict) or obj.get('errorDetails') or obj.get('fault') or obj.get('error'):
        raise ValueError('NSW API returned an error')
    return obj
def fetch():
    global _token
    key,secret=credentials()
    if not key or not secret:raise ValueError('NSW API credentials not configured')
    fingerprint=hashlib.sha256((key+'\0'+secret).encode()).digest()
    stamp=time.monotonic()
    if not _token or _token[0]!=fingerprint or _token[2]<=stamp:
        auth=base64.b64encode((key+':'+secret).encode()).decode('ascii')
        data=request('/oauth/client_credential/accesstoken?grant_type=client_credentials',{'Authorization':'Basic '+auth},65536)
        token=data.get('access_token'); expiry=int(data.get('expires_in',3600))
        if not isinstance(token,str) or not token or len(token)>8192 or any(c.isspace() for c in token) or expiry<=60:
            raise ValueError('Invalid NSW access token')
        _token=(fingerprint,token,stamp+min(expiry-60,43140))
    try:
        return request('/FuelPriceCheck/v1/fuel/prices',{'Authorization':'Bearer '+_token[1], 'apikey':key,'transactionid':str(uuid.uuid4()),'requesttimestamp':datetime.now(timezone.utc).strftime('%d/%m/%Y %I:%M:%S %p')},12*1024*1024)
    except urllib.error.HTTPError as exc:
        if exc.code in (401,403):_token=None
        raise

def parse(data,product):
    """Join official price records to station codes. Prices are cents/L, not dollars."""
    code=CODES[product]
    stations=data.get('stations'); prices=data.get('prices')
    if not isinstance(stations,list) or not isinstance(prices,list) or not stations or not prices or len(stations)>10000 or len(prices)>100000:
        raise ValueError('Unexpected NSW stations/prices response')
    lookup={}
    for s in stations:
        if not isinstance(s,dict) or s.get('code') is None:raise ValueError('Invalid NSW station record')
        k=str(s['code'])
        if k in lookup:raise ValueError('Duplicate NSW station code')
        lookup[k]=s
    result=[]; seen={}; matched=0
    for p in prices:
        if not isinstance(p,dict):raise ValueError('Invalid NSW price record')
        if p.get('fueltype')!=code:continue
        matched+=1; k=str(p.get('stationcode'));s=lookup.get(k)
        if s is None:raise ValueError('NSW price references unknown station')
        if p.get('isavailable') is False or s.get('isavailable') is False or p.get('isAvailable') is False or s.get('isAvailable') is False:continue
        if any(str(x.get('restrictions') or '').strip().lower() not in ('','none','no restrictions','n/a') for x in (p,s)):continue
        # NSW feed may not carry explicit restriction flags. Exclude known membership-only chains.
        if 'costco' in (str(s.get('brand',''))+' '+str(s.get('name',''))).casefold():continue
        loc=s.get('location') or {};lat=float(loc['latitude']);lon=float(loc['longitude']);price=float(p['price'])
        if not (math.isfinite(price) and 0<price<=1000 and -39<=lat<=-27 and 140<=lon<=155):raise ValueError('Invalid NSW price or station coordinates')
        name=str(s.get('name') or '').strip();address=str(s.get('address') or '').strip()
        if not name or not address:raise ValueError('Missing NSW station identity')
        if k in seen:
            if seen[k]!=price:raise ValueError('Conflicting NSW station prices')
            continue
        seen[k]=price
        result.append(dict(name=name[:120],address=address[:150],suburb='',price=price,latitude=lat,longitude=lon))
    if not matched:raise ValueError('Requested fuel missing from NSW feed')
    return result
