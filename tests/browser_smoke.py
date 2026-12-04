"""Optional real Chromium smoke test against the local fixture API (no live credentials)."""
from datetime import timedelta
from playwright.sync_api import sync_playwright, expect
import harness as h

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
        page.get_by_role('button',name='Weather',exact=True).click();expect(page.get_by_role('heading',name='Australian Weather Centre')).to_be_visible();page.get_by_label('Show UV card').uncheck();save();expect(page.get_by_label('Show UV card')).not_to_be_checked();expect(page.get_by_text('Warning feed unavailable or stale.',exact=False)).to_be_visible();print('PASS: weather card toggles and safe unavailable status')
        page.get_by_role('button',name='Bins',exact=True).click();expect(page.get_by_role('heading',name='Bin collection',exact=True)).to_be_visible();red=page.locator('article').filter(has=page.get_by_role('heading',name='🔴 Red – general waste'));red.get_by_label('Enable bin').check();anchor=today+timedelta(days=(7-today.weekday())%7);red.get_by_label('First known collection date').fill(anchor.isoformat());save();expect(page.get_by_role('heading',name='Upcoming collections')).to_be_visible();expect(page.get_by_text('No collections configured.',exact=True)).not_to_be_visible();print('PASS: bin browser configuration and preview')
        page.get_by_role('button',name='Lock Control Centre').click();login('child');expect(page.get_by_label('Test personal event',exact=False)).to_be_checked();page.get_by_label('Test personal event',exact=False).uncheck();page.get_by_role('button',name='Save changes').click();expect(page.locator('#status')).to_have_text('Shared countdowns saved.');page.get_by_role('button',name='Vehicles',exact=True).click();expect(page.get_by_label('Nickname').first).to_have_value('Test car');expect(page.get_by_label('Nickname').first).to_be_disabled();expect(page.get_by_role('button',name='Save changes')).to_have_count(0);print('PASS: cross-account shared edit and restricted settings')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Horizontal overflow on mobile'
        assert not errors,errors
        print('PASS: mobile viewport, no JavaScript exceptions')
        browser.close()
finally:
    client.close()
