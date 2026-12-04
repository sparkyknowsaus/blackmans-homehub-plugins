import asyncio, hashlib, json, sqlite3, re, tomllib, unittest, tempfile
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from pydantic import ValidationError
import harness as h

C,W,V,B=[h.MODULES[n] for n in ('countdowns','weather','vehicles','bins')]
client=TestClient(h.APP)
def auth(who='admin'):return {'Authorization':'Bearer '+who}
def api(n,endpoint='config'):return '/api/plugins/blackmans_'+n+'/'+endpoint
def event(id,title,day,source='hub',calendar='hub',recurring=False):return dict(id=id,uid=str(id),title=title,start=day.isoformat(),source=source,calendar_id=calendar,calendar=calendar,recurring=recurring)
def run(coro):return asyncio.run(coro)
class BatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();h.SETTINGS.data_dir=self.tmp.name
        h.EVENTS.update({1:[],2:[],3:[]});h.HUB.clear();h.FAIL.clear();h.NOTIFICATIONS.clear();h.DIRECT.clear();W._cache.clear()
        self.day=C.today(); self.tom=self.day+timedelta(days=1)
    def tearDown(self):self.tmp.cleanup()
    def test_manifests_and_entrypoints(self):
        for name,m in h.MODULES.items():
            p=h.ROOT/'plugins'/name;mf=json.loads((p/'familienhub-plugin.json').read_text()); py=tomllib.loads((p/'pyproject.toml').read_text())['project']; cls=getattr(m,mf['entry_point'].split(':')[1]);obj=cls()
            self.assertRegex(mf['id'],r'^[a-z][a-z0-9_]{1,30}$');self.assertEqual(mf['id'],obj.id);self.assertEqual(mf['version'],obj.version);self.assertEqual(py['version'],obj.version);self.assertEqual(py['entry-points']['familienhub.plugins'][obj.id],mf['entry_point']);self.assertEqual(mf['min_hub_version'],'1.0.1');self.assertTrue(all(r.path.startswith('/api/plugins/'+obj.id+'/') for r in obj.routers()[0].routes))
    def test_authentication(self):
        for name in ('weather','vehicles','bins','countdowns'):
            self.assertEqual(client.get(api(name,'events' if name=='countdowns' else 'config')).status_code,401)
    def test_config_roles(self):
        for name in ('weather','vehicles','bins'):
            path=api(name);d=client.get(path,headers=auth('child')).json();self.assertFalse(d['editable']);self.assertEqual(client.put(path,headers=auth('child'),json={'revision':0,'config':d['config']}).status_code,403)
            self.assertEqual(client.put(path,headers=auth('partner'),json={'revision':0,'config':d['config']}).status_code,200)
            self.assertEqual(client.put(path,headers=auth(),json={'revision':0,'config':d['config']}).status_code,409)
    def test_vehicle_shared(self):
        data={'vehicles':[{'nickname':'Car A','model':'Test','service':self.tom.isoformat(),'km':90000,'rego':self.tom.isoformat()}]}
        self.assertEqual(client.put(api('vehicles'),headers=auth(),json={'revision':0,'config':data}).status_code,200)
        self.assertEqual(client.get(api('vehicles'),headers=auth('partner')).json()['config'],data)
        cards=run(V.HomePlugin().today_cards(h.USERS['child'],None));self.assertIn('90,000 km',cards[0]['lines'][0]);self.assertIn('🔴',cards[0]['lines'][1]);self.assertEqual(len(cards),1)
    def test_vehicle_dates(self):
        self.assertEqual(V.remaining('2027-02-28',date(2027,1,31)),'🟠 1 month remaining')
        self.assertIn('Due today',V.remaining('2027-01-31',date(2027,1,31)));self.assertIn('Overdue by 1 day',V.remaining('2027-01-30',date(2027,1,31)));self.assertIn('🟢',V.remaining('2027-04-15',date(2027,1,31)));self.assertEqual(V.display_date('2027-02-28'),'28/02/2027')
        for n,emoji in [(7,'🔴'),(8,'🟠'),(30,'🟠'),(31,'🟡'),(60,'🟡'),(61,'🟢')]: self.assertTrue(V.remaining((self.day+timedelta(days=n)).isoformat(),self.day).startswith(emoji))
    def test_vehicle_validation(self):
        for payload in ({'vehicles':[{'nickname':'a','km':-1}]},{'vehicles':[{'nickname':'a','rego':'not a date'}]},{'vehicles':[{'nickname':'x'}]*3},{'vehicles':[{'nickname':'a','odometer':4}]}):
            self.assertEqual(client.put(api('vehicles'),headers=auth(),json={'revision':0,'config':payload}).status_code,422)
    def test_bins_cycles(self):
        a=date(2026,12,7)
        self.assertTrue(B.occurs(date(2026,12,21),a,'fortnightly'));self.assertFalse(B.occurs(date(2026,12,14),a,'fortnightly'));self.assertTrue(B.occurs(date(2027,1,4),a,'4weekly'));self.assertTrue(B.occurs(date(2027,1,4),a,'monthly'));self.assertTrue(B.occurs(date(2027,2,22),date(2027,1,25),'monthly'));self.assertTrue(B.occurs(date(2027,3,22),date(2027,1,25),'monthly'));self.assertFalse(B.occurs(date(2027,3,29),date(2027,1,25),'monthly'));self.assertTrue(B.occurs(date(2027,4,26),date(2027,3,29),'monthly'))
    def test_bins_exceptions(self):
        a=date(2026,12,7);cfg={'weekday':0,'schedules':[{'colour':'red','anchor':str(a),'frequency':'weekly'}],'exceptions':[{'colour':'red','original':str(a),'replacement':'2026-12-08'},{'colour':'red','original':'2026-12-14','replacement':None}]}
        self.assertEqual(list(B.upcoming(cfg,a,15)),[(date(2026,12,8),['red']),(date(2026,12,21),['red'])]);self.assertEqual(client.put(api('bins'),headers=auth(),json={'revision':0,'config':cfg}).status_code,200)
        cfg['weekday']=2;self.assertEqual(client.put(api('bins'),headers=auth(),json={'revision':1,'config':cfg}).status_code,422)
    def test_bin_reminder_dedup(self):
        fixed=datetime(2026,12,6,19,0,tzinfo=B.ZoneInfo('Australia/Perth'));cfg={'weekday':0,'schedules':[{'colour':'red','anchor':'2026-12-07','frequency':'weekly'}],'exceptions':[],'remind':True};client.put(api('bins'),headers=auth(),json={'revision':0,'config':cfg})
        with patch.object(B,'datetime') as dt:
            dt.now.return_value=fixed;run(B.HomePlugin().scheduled(None));run(B.HomePlugin().scheduled(None))
        self.assertEqual(len(h.NOTIFICATIONS),1)
    def test_weather_values(self):
        for value,expected in [(0,'No rain forecast'),(10,'Very unlikely'),(20,'Low'),(50,'Moderate'),(80,'High'),(99,'Very likely'),(100,'Rain forecast as certain')]:self.assertEqual(W.rain(value),expected)
        for uv,expected in [(0,'Low'),(3,'Moderate'),(6,'High'),(8,'Very high'),(11,'Extreme')]:self.assertEqual(W.uv_risk(uv)[0],expected)
        self.assertEqual(W.location(W.configuration()['config']),(-32.2,115.7));self.assertEqual(client.put(api('weather'),headers=auth(),json={'revision':0,'config':{'latitude':1}}).status_code,422)
    def test_warning_parser(self):
        raw=b'<rss version="2.0"><channel><title>Weather Warnings for Western Australia</title><item><title>Marine warning</title><link>http://www.bom.gov.au/wa/warnings/test</link></item></channel></rss>'
        self.assertEqual(W.parse_warnings(raw),[{'title':'Marine warning','url':'https://www.bom.gov.au/wa/warnings/test'}]);self.assertEqual(W.parse_warnings(b'<rss><channel><title>Weather Warnings for Western Australia</title></channel></rss>'),[])
        for bad in (b'<html/>',b'<!DOCTYPE rss><rss/>',raw.replace(b'Western Australia',b'Victoria'),raw.replace(b'www.bom.gov.au',b'evil.example')):
            with self.assertRaises((ValueError,W.ET.ParseError)):W.parse_warnings(bad)
    def test_weather_refresh_and_failure(self):
        fixture={'current':{'temperature_2m':25,'apparent_temperature':26,'relative_humidity_2m':50,'weather_code':1,'wind_speed_10m':15,'wind_direction_10m':180},'daily':{'time':[W.datetime.now(W.TZ).date().isoformat()],'temperature_2m_max':[29],'temperature_2m_min':[18],'uv_index_max':[9],'precipitation_probability_max':[25]}}
        with patch.object(W,'fetch',return_value=fixture),patch.object(W,'fetch_warnings',return_value=[{'title':'Marine warning','url':'https://www.bom.gov.au/wa/test'}]):run(W.HomePlugin().scheduled(None))
        cards=run(W.HomePlugin().today_cards(h.USERS['admin'],None));self.assertEqual([c['id'] for c in cards],['weather','uv','warnings']);self.assertIn('25% – Low',cards[0]['lines'][2]);self.assertIn('Very high',cards[1]['lines'][0]);self.assertEqual(cards[2]['link'],'https://www.bom.gov.au/wa/test')
        with patch.object(W,'fetch_warnings',side_effect=OSError):run(W.HomePlugin().scheduled(None))
        self.assertEqual(W.warning_view()['status'],'unavailable');self.assertIn('unavailable',run(W.HomePlugin().today_cards(None,None))[2]['lines'][0]);W._cache['forecast']['stamp']-=3601;self.assertIn('stale',run(W.HomePlugin().today_cards(None,None))[0]['lines'][0])
    def test_weather_partial_null(self):
        data={'current':{'temperature_2m':None},'daily':{'time':[W.datetime.now(W.TZ).date().isoformat()],'uv_index_max':[None]}};W._cache['forecast']={'data':data,'stamp':W.time.time(),'location':(-32.2,115.7)};cards=run(W.HomePlugin().today_cards(None,None));self.assertEqual(len(cards),3);self.assertIn('unavailable',cards[1]['lines'][0])
    def test_countdown_legacy_migration_shared_private(self):
        e=event(4,'Personal trip',self.tom,'caldav','private');h.EVENTS[1]=[e];key=C.normalize([e],self.day)[0]['key']
        with closing(C.connection()) as conn,conn:conn.execute('INSERT INTO selections VALUES(?,?)',('1',json.dumps([key])))
        d=client.get(api('countdowns','events'),headers=auth()).json();self.assertTrue(d['migration']);self.assertEqual(d['selected'],[key]);self.assertEqual(client.put(api('countdowns','selection'),headers=auth(),json={'revision':0,'keys':[key]}).status_code,200)
        other=client.get(api('countdowns','events'),headers=auth('child')).json();self.assertEqual(other['selected'],[key]);self.assertEqual(other['events'][0]['title'],'Personal trip');self.assertNotIn('owner',other['events'][0]);self.assertNotIn('uid',other['events'][0]);self.assertEqual(C.legacy_keys(h.USERS['admin']),[key]);self.assertEqual(run(C.CountdownPlugin().today_cards(h.USERS['admin'],None)),run(C.CountdownPlugin().today_cards(h.USERS['child'],None)))
        h.EVENTS[1]=[event(4,'Changed trip',self.tom+timedelta(days=1),'caldav','private')];run(C.CountdownPlugin().scheduled(h.DB_INSTANCE));self.assertEqual(C.read_shared()[1][0]['title'],'Changed trip');h.FAIL.add(1);run(C.CountdownPlugin().scheduled(h.DB_INSTANCE));self.assertTrue(C.read_shared()[1][0]['unverified']);self.assertEqual(client.put(api('countdowns','selection'),headers=auth('child'),json={'revision':1,'keys':[]}).status_code,200);self.assertEqual(C.read_shared()[1],[])
    def test_countdown_hub_deletion_and_conflict(self):
        e=event(4,'Household trip',self.tom);h.EVENTS[1]=[e];h.HUB.add(4);key=C.normalize([e],self.day)[0]['key'];path=api('countdowns','selection');self.assertEqual(client.put(path,headers=auth(),json={'revision':0,'keys':[key]}).status_code,200);self.assertEqual(client.put(path,headers=auth('partner'),json={'revision':0,'keys':[]}).status_code,409);self.assertEqual(client.put(path,headers=auth('partner'),json={'revision':1,'keys':['a'*64]}).status_code,400);self.assertEqual(client.put(path,headers=auth(),json={'revision':1,'keys':['a'*64]*6}).status_code,422)
        h.EVENTS[1]=[];h.HUB.clear();run(C.CountdownPlugin().scheduled(h.DB_INSTANCE));self.assertEqual(C.read_shared(),(2,[]))
    def test_countdown_caldav_direct_deletion_and_expiration(self):
        e=event(4,'Private event',self.tom,'caldav','private');h.EVENTS[1]=[e];key=C.normalize([e],self.day)[0]['key'];path=api('countdowns','selection');self.assertEqual(client.put(path,headers=auth(),json={'revision':0,'keys':[key]}).status_code,200)
        h.EVENTS[1]=[];h.DIRECT[(1,'private')]=OSError();run(C.CountdownPlugin().scheduled(h.DB_INSTANCE));self.assertTrue(C.read_shared()[1][0]['unverified'])
        h.DIRECT[(1,'private')]=None;run(C.CountdownPlugin().scheduled(h.DB_INSTANCE));self.assertEqual(C.read_shared(),(2,[]))
        h.EVENTS[1]=[e];self.assertEqual(client.put(path,headers=auth(),json={'revision':2,'keys':[key]}).status_code,200);h.EVENTS[1]=[];h.DIRECT[(1,'private')]=dict(title='Expired',start=(self.day-timedelta(days=1)).isoformat(),recurrence='none');run(C.CountdownPlugin().scheduled(h.DB_INSTANCE));self.assertEqual(C.read_shared(),(4,[]))
    def test_countdown_recurring_and_stale_cas(self):
        items=[event(7,'Recurring',self.tom+timedelta(days=n),recurring=True) for n in (5,1)];result=C.normalize(items,self.day);self.assertEqual(len(result),1);self.assertEqual(result[0]['start'][:10],(self.tom+timedelta(days=1)).isoformat());item={**result[0],'owner':'1'};self.assertTrue(C.write_shared([item],0));self.assertTrue(C.write_shared([],1));self.assertFalse(C.write_shared([item],1,expected=[item],refresh=True));self.assertEqual(C.read_shared()[1],[])
if __name__=='__main__':unittest.main(verbosity=2)
