"""Optional real Chromium smoke test against the local fixture API (no live credentials)."""
from datetime import timedelta
import json,time
from pathlib import Path
from unittest.mock import patch
from playwright.sync_api import sync_playwright, expect
import harness as h

health=h.MODULES['health']; fuel=h.MODULES['fuelwatch']; health.PATH=Path(h.SETTINGS.data_dir)/'health.json';health.PATH.write_text(json.dumps(dict(schema=1,generated=time.time(),cpu=12,ram=38,storage={'percent':72,'free_gib':100},backups={},docker={'running':5,'unhealthy':0,'starting':0,'stopped':1,'without_healthcheck':2},updates={'count':8,'metadata_epoch':time.time(),'checked':time.time()},reboot_required=False,uptime_seconds=3600)))
c=h.MODULES['countdowns']; today=c.today(); tomorrow=today+timedelta(days=1)
h.EVENTS[1]=[{'id':1,'title':'Test family event','start':tomorrow.isoformat(),'calendar_id':'hub','calendar':'Family','source':'hub'},{'id':2,'uid':'test-private','title':'Test personal event','start':tomorrow.isoformat(),'calendar_id':'private','calendar':'Personal','source':'caldav'}]
# Chromium's runtime blocks socket navigation in this environment. Use an offline
# fixture bridge: the actual UI runs in Chromium, and requests execute through
# FastAPI's in-process HTTP test client, with no external connections.
from fastapi.testclient import TestClient
client=TestClient(h.APP)
try:
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
        page=browser.new_page(viewport={'width':390,'height':844});errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.on('dialog',lambda dialog:dialog.accept())
        def fixture_request(path,method,headers,body):
            response=client.request(method,path,headers=headers,content=body)
            return {'code':response.status_code,'body':response.text}
        page.expose_function('fixtureRequest',fixture_request)
        page.evaluate("""() => { window.fetch=async (path,options={})=>{const x=await window.fixtureRequest(path,options.method||'GET',options.headers||{},options.body||'');return new Response(x.body,{status:x.code,headers:{'Content-Type':'application/json'}})} }""")
        def login(name):
            page.get_by_label('Username',exact=True).fill(name);page.get_by_label('Password',exact=True).fill('test-only');page.get_by_role('button',name='Sign in',exact=True).click();expect(page.get_by_role('heading',name='Household countdowns',exact=True)).to_be_visible()
        def save():
            page.get_by_role('button',name='Save changes').click();expect(page.locator('#status')).to_contain_text('Saved for the household')
        page.set_content((h.ROOT/'plugins/countdowns/manager.html').read_text());login('admin');page.get_by_label('Test personal event',exact=False).check();page.get_by_role('button',name='Save changes').click();expect(page.locator('#status')).to_have_text('Shared countdowns saved.');expect(page.get_by_label('Test personal event',exact=False)).to_be_checked();print('PASS: browser sign-in, private event selection and migration')
        page.get_by_role('button',name='Vehicles',exact=True).click();expect(page.get_by_role('heading',name='Household vehicles')).to_be_visible();v=page.locator('article').first;v.get_by_label('Enable vehicle').check();v.get_by_label('Nickname').fill('Test car');v.get_by_label('Make / model').fill('Test model');v.get_by_label('Next service date').fill(tomorrow.isoformat());v.get_by_label('Next service kilometre target').fill('90000');v.get_by_label('Registration due date').fill(tomorrow.isoformat());expect(v.locator('.summary')).to_contain_text('1 day remaining');save();expect(page.get_by_label('Nickname').first).to_have_value('Test car');print('PASS: vehicle browser entry, urgency and reload')
        page.get_by_role('button',name='Weather',exact=True).click();expect(page.get_by_role('heading',name='Australian Weather Centre')).to_be_visible();page.get_by_label('Show UV card').uncheck();save();expect(page.get_by_label('Show UV card')).not_to_be_checked();expect(page.get_by_text('Warning feed unavailable or stale.',exact=False)).to_be_visible();expect(page.get_by_role('link',name='Weather data by Open-Meteo')).to_have_attribute('href','https://open-meteo.com/');expect(page.get_by_role('link',name='CC BY 4.0')).to_have_attribute('href','https://creativecommons.org/licenses/by/4.0/');expect(page.get_by_role('link',name='RSS terms')).to_have_attribute('href','https://www.bom.gov.au/rss/');print('PASS: weather card toggles, source attribution links and safe unavailable status')
        page.get_by_role('button',name='Bins',exact=True).click();expect(page.get_by_role('heading',name='Bin collection',exact=True)).to_be_visible();red=page.locator('article').filter(has=page.get_by_role('heading',name='🔴 Red – general waste'));red.get_by_label('Enable bin').check();anchor=today+timedelta(days=(7-today.weekday())%7);red.get_by_label('First known collection date').fill(anchor.isoformat());save();expect(page.get_by_role('heading',name='Upcoming collections')).to_be_visible();expect(page.get_by_text('No collections configured.',exact=True)).not_to_be_visible();print('PASS: bin browser configuration and preview')
        page.get_by_role('button',name='Server health',exact=True).click();expect(page.get_by_role('heading',name='Private server health')).to_be_visible();expect(page.get_by_text('Ubuntu updates (cached package lists): 8',exact=True)).to_be_visible();expect(page.get_by_role('progressbar')).to_have_count(3);print('PASS: administrator health snapshot and metrics')
        page.get_by_role('button',name='FuelWatch',exact=True).click();expect(page.get_by_role('heading',name='FuelWatch WA',exact=True)).to_be_visible();f=page.locator('article').first;f.get_by_label('Enable profile').check();f.get_by_label('Vehicle or area nickname').fill('Test fuel car');f.get_by_label('Reference latitude').fill('-32.28');f.get_by_label('Reference longitude').fill('115.73');save();expect(page.get_by_label('Vehicle or area nickname').first).to_have_value('Test fuel car');expect(page.get_by_text('Price data unavailable or stale.',exact=True)).to_be_visible();print('PASS: fuel profile save, reload and unavailable state')
        profile=fuel.configuration()['config']['profiles'][0];t=fuel.now();fuel.record(profile,fuel.period(t),[dict(name='Test station',address='Test road',suburb='Test suburb',price=170,latitude=-32.29,longitude=115.73)],t);page.get_by_role('button',name='Reload',exact=True).click();expect(page.get_by_role('link',name='170.0 c/L – Test station')).to_be_visible();assert page.get_by_role('link',name='170.0 c/L – Test station').get_attribute('href').startswith('https://www.google.com/maps/search/');print('PASS: fuel prices and station map link')
        page.get_by_role('button',name='Lock Control Centre').click();login('child');expect(page.get_by_label('Test personal event',exact=False)).to_be_checked();page.get_by_label('Test personal event',exact=False).uncheck();page.get_by_role('button',name='Save changes').click();expect(page.locator('#status')).to_have_text('Shared countdowns saved.');page.get_by_role('button',name='Vehicles',exact=True).click();expect(page.get_by_label('Nickname').first).to_have_value('Test car');expect(page.get_by_label('Nickname').first).to_be_disabled();expect(page.get_by_role('button',name='Save changes')).to_have_count(0);print('PASS: cross-account shared edit and restricted settings')
        expect(page.get_by_role('button',name='Server health',exact=True)).to_have_count(0);page.get_by_role('button',name='FuelWatch',exact=True).click();expect(page.get_by_label('Vehicle or area nickname').first).to_be_disabled();expect(page.get_by_role('button',name='Save changes')).to_have_count(0);print('PASS: server tab hidden and fuel settings read-only for child')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Horizontal overflow on mobile'
        assert not errors,errors
        print('PASS: mobile viewport, no JavaScript exceptions')
        browser.close()
finally:
    client.close()
