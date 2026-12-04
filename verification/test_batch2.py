import asyncio, importlib.util, json, tempfile, time, unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import harness as h
F=h.MODULES['fuelwatch']; H=h.MODULES['health']; client=TestClient(h.APP)
S=importlib.util.spec_from_file_location('host_collector',h.ROOT/'host/collect.py'); C=importlib.util.module_from_spec(S);S.loader.exec_module(C)
D=datetime(2026,12,4,15,0,tzinfo=F.TZ)
def auth(who='admin'):return {'Authorization':'Bearer '+who}
def xml(day,rows):
    from xml.etree.ElementTree import Element, SubElement, tostring
    r=Element('rss');ch=SubElement(r,'channel');SubElement(ch,'title').text='FuelWatch Prices For WA'
    for name,price,lat,lon,restriction in rows:
        i=SubElement(ch,'item')
        for k,v in {'date':day.isoformat(),'trading-name':name,'price':price,'latitude':lat,'longitude':lon,'restrictions':restriction,'address':'Test road','location':'Test suburb'}.items():SubElement(i,k).text=str(v)
    return tostring(r)
ROWS=[('Cheap',170,-32.30,115.73,''),('Near',185,-32.281,115.73,''),('Third',190,-32.31,115.73,''),('Far',100,-33,115.73,''),('Membership',90,-32.28,115.73,'Membership Required;')]
def profile(**kw):return dict(name='Test car',product=1,latitude=-32.28,longitude=115.73,radius=10,litres=60,**kw)
def run(x):return asyncio.run(x)
class TestBatch2(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();h.SETTINGS.data_dir=self.tmp.name; F._attempt.clear();F._errors.clear(); self.p=profile();self.day=F.period(D);self.path=Path(self.tmp.name)/'health.json';self.old=H.PATH;H.PATH=self.path
    def tearDown(self):H.PATH=self.old;self.tmp.cleanup()
    def sample(self,**kw):
        return dict(schema=1,generated=time.time(),cpu=12.3,ram=38,storage={'percent':72,'free_gib':100},backups={'familienhub-backup.service':{'status':'success','finished':time.time()},'ntfy-backup.service':{'status':'failed','finished':time.time()}},docker={'running':12,'unhealthy':1,'starting':0,'stopped':2,'without_healthcheck':3},updates={'count':8,'metadata_epoch':time.time(),'checked':time.time()},reboot_required=False,uptime_seconds=100,**kw)
    def test_health_roles(self):
        self.path.write_text(json.dumps(self.sample(secret='not exposed')))
        p='/api/plugins/blackmans_health/config'
        self.assertEqual(client.get(p).status_code,401)
        for who in ('partner','child'):
            self.assertEqual(client.get(p,headers=auth(who)).status_code,403);self.assertEqual(run(H.HomePlugin().today_cards(h.USERS[who],None)),[])
        r=client.get(p,headers=auth());self.assertEqual(r.status_code,200);self.assertNotIn('secret',r.json());self.assertEqual(r.json()['cpu'],12.3)
        self.assertEqual(len(run(H.HomePlugin().today_cards(h.USERS['admin'],None))[0]['lines']),6)
    def test_health_stale_invalid(self):
        self.assertEqual(H.read()['status'],'unavailable');d=self.sample();d['generated']-=301;self.path.write_text(json.dumps(d));self.assertEqual(H.read()['status'],'stale');d['generated']=time.time();d['cpu']=101;d['reboot_required']='false';self.path.write_text(json.dumps(d));self.assertIsNone(H.read()['cpu']);self.assertIsNone(H.read()['reboot_required'])
    def test_health_backup_age(self):
        self.assertEqual(H.backup_text({'status':'success','finished':time.time()-27*3600}),'Success (overdue)');self.assertEqual(H.backup_text({'status':'failed','finished':None}),'Failed')
    def test_host_docker(self):
        with patch.object(C,'cmd',side_effect=['a\nb\nc\nd\n','running healthy\nrunning none\nrunning unhealthy\nexited none\n']):self.assertEqual(C.docker(),dict(running=3,unhealthy=1,starting=0,stopped=1,without_healthcheck=1))
        with patch.object(C,'cmd',return_value=None):self.assertIsNone(C.docker())
    def test_host_backup(self):
        with patch.object(C,'cmd',side_effect=['LoadState=loaded\nActiveState=inactive\nResult=success\nExecMainStatus=0\nExecMainExitTimestamp=Fri 2026-12-04 00:00:00 UTC\n','1796342400']):self.assertEqual(C.backup('test'),{'status':'success','finished':1796342400})
        with patch.object(C,'cmd',return_value='LoadState=loaded\nActiveState=inactive\nResult=exit-code\nExecMainStatus=1\n'):self.assertEqual(C.backup('test')['status'],'failed')
    def test_host_snapshot_atomic(self):
        if __import__('os').geteuid()!=0:self.skipTest('root-owned test directory required')
        out=Path(self.tmp.name)/'collector';out.mkdir(mode=0o700)
        with patch.object(C,'OUT',out),patch.object(C,'cpu',return_value=12),patch.object(C,'memory',return_value=38),patch.object(C,'storage',return_value={'percent':72,'free_gib':100}),patch.object(C,'backup',return_value={'status':'success','finished':time.time()}),patch.object(C,'docker',return_value={'running':2,'unhealthy':0,'starting':0,'stopped':0,'without_healthcheck':0}),patch.object(C,'updates',return_value={'count':8,'metadata_epoch':time.time(),'checked':time.time()}) as updates:
            C.main();C.main();self.assertEqual(updates.call_count,1)
        self.assertEqual([x.name for x in out.iterdir()],['health.json']);self.assertEqual((out/'health.json').stat().st_mode&0o777,0o644);self.assertEqual(json.loads((out/'health.json').read_text())['cpu'],12)
    def test_tomorrow_advice(self):
        rows=F.parse(xml(self.day,ROWS),self.day,1);F.record(self.p,self.day,rows,D);F.record(self.p,self.day+timedelta(days=1),[{**s,'price':s['price']-10} for s in rows],D);self.assertIn('consider waiting',F.report(self.p,D)['tomorrow_advice'])
    def test_fuel_roles_and_conflict(self):
        p='/api/plugins/blackmans_fuelwatch/config';body={'revision':0,'config':{'profiles':[self.p]}}
        self.assertEqual(client.get(p).status_code,401);self.assertEqual(client.put(p,json=body,headers=auth('child')).status_code,403);self.assertEqual(client.put(p,json=body,headers=auth('partner')).status_code,200);self.assertEqual(client.put(p,json=body,headers=auth()).status_code,409);self.assertEqual(client.get(p,headers=auth('child')).json()['config']['profiles'][0]['name'],'Test car')
    def test_fuel_validation(self):
        for key,val in [('product',3),('latitude',0),('radius',100),('litres',0)]:
            with self.assertRaises(ValueError):F.Profile(**{**self.p,key:val})
    def test_parse_distance_restrictions(self):
        rows=F.parse(xml(self.day,ROWS),self.day,1);near=F.nearby(rows,self.p);self.assertEqual([s['name'] for s in near],['Cheap','Near','Third']);self.assertEqual(min(near,key=lambda x:x['km'])['name'],'Near');self.assertTrue(near[0]['url'].startswith('https://www.google.com/maps/search/'))
    def test_parser_rejects_invalid(self):
        raw=xml(self.day,ROWS)
        for b in [b'<html/>',b'<!DOCTYPE rss><rss/>',raw.replace(b'2026-12-04',b'2026-12-03'),raw.replace(b'<price>170</price>',b'<price>nan</price>'),raw.replace(b'<latitude>-32.3</latitude>',b'<latitude>nan</latitude>')]:
            with self.assertRaises((ValueError,F.ET.ParseError)):F.parse(b,self.day,1)
        with self.assertRaises(ValueError):F.parse(xml(self.day,[ROWS[0],('Cheap',180,-32.30,115.73,'')]),self.day,1)
    def test_observed_metro_feed_contract(self):
        from xml.etree.ElementTree import Element, SubElement, tostring
        for count, day in ((944,self.day),(945,self.day+timedelta(days=1))):
            root=Element('rss'); channel=SubElement(root,'channel');SubElement(channel,'title').text='FuelWatch Prices For All Metro Regions'
            for j in range(count):
                item=SubElement(channel,'item')
                fields={'address':('Synthetic street '+str(j)) if j else '', 'brand':'Synthetic','date':day.isoformat(),'description':'Reported fuel price','latitude':'-32.20504100','location':'OAKFORD','longitude':'115.92611400','phone':'','price':'170.3','restrictions':'','site-features':'','title':'Reported fuel price','trading-name':('Synthetic station '+str(j)) if j else 'Burk Oakford'}
                for k,v in fields.items():SubElement(item,k).text=v
            raw=tostring(root); parsed=F.parse(raw,day,1)
            self.assertEqual(len(parsed),count)
            self.assertEqual(parsed[0]['name'],'Burk Oakford');self.assertEqual(parsed[0]['price'],170.3)
            self.assertEqual(parsed[0]['latitude'],-32.205041);self.assertEqual(parsed[0]['longitude'],115.926114)
            self.assertEqual(F.nearby(parsed,self.p),[])
            self.assertEqual(len(F.nearby(parsed,{**self.p,'radius':30})),count)
            with self.assertRaisesRegex(ValueError,'Incorrect price period'): F.parse(raw,day-timedelta(days=1),1)
    def test_price_period(self):
        self.assertEqual(F.period(D.replace(hour=5,minute=59)),self.day-timedelta(days=1));self.assertEqual(F.period(D.replace(hour=6)),self.day)
    def test_history_and_scope(self):
        rows=F.parse(xml(self.day,ROWS),self.day,1)
        for i in range(7,0,-1):
            d=self.day-timedelta(days=i);F.record(self.p,d,[{**s,'price':185} for s in rows],D-timedelta(days=i))
        F.record(self.p,self.day,rows,D);r=F.report(self.p,D);self.assertEqual(r['average'],185);self.assertEqual(r['saving'],9);self.assertEqual(r['advice'],'Excellent day to refuel');self.assertIsNone(F.report({**self.p,'product':4},D)['average']);self.assertIsNone(F.report({**self.p,'radius':5},D)['today']);self.assertIsNone(F.report(self.p,D+timedelta(hours=5))['today'])
    def test_future_not_history(self):
        rows=F.parse(xml(self.day,ROWS),self.day,1);F.record(self.p,self.day+timedelta(days=1),rows,D);self.assertIsNotNone(F.report(self.p,D)['tomorrow']);self.assertEqual(F.report(self.p,D+timedelta(days=2))['history'],[])
    def test_refresh_and_failure(self):
        F.state.save(F.ID,0,{'profiles':[self.p]})
        with patch.object(F,'now',return_value=D),patch.object(F,'fetch',side_effect=lambda p,d:xml(self.day+(timedelta(days=1) if d=='tomorrow' else timedelta()),ROWS)) as fetch:
            run(F.HomePlugin().scheduled(None));run(F.HomePlugin().scheduled(None));self.assertEqual(fetch.call_count,2);self.assertEqual(F.report(self.p,D)['today']['cheapest'][0]['name'],'Cheap');self.assertEqual(len(run(F.HomePlugin().today_cards(None,None))[0]['lines']),6)
        with patch.object(F,'now',return_value=D+timedelta(hours=3)),patch.object(F,'fetch',side_effect=OSError):run(F.HomePlugin().scheduled(None))
        self.assertIsNone(F.report(self.p,D+timedelta(hours=3))['today'])
if __name__=='__main__':unittest.main()
