"""Browser regression with synthetic fixture, never connects to production."""
import json
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import cloud
from server import _content_security_policy
data=json.loads((ROOT/'data/demo.json').read_text())
data['exemplo']=False
html=cloud.panel_html(data,'testnonce')
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
    for width in (320,360,393,430,768,1440):
        context=browser.new_context(viewport={'width':width,'height':850},service_workers='block',accept_downloads=True)
        page=context.new_page()
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        def route(r):
            path=r.request.url.split('test.invalid',1)[1].split('?')[0]
            if path=='/':r.fulfill(body=html,content_type='text/html',headers={'Content-Security-Policy':_content_security_policy('testnonce')})
            elif path=='/api/data':r.fulfill(json=data)
            elif path in ('/api/sync','/api/auto-sync','/api/rules','/api/categories'):r.fulfill(json={'ok':True})
            elif path=='/api/export':r.fulfill(body=json.dumps(data),content_type='application/json',headers={'Content-Disposition':'attachment; filename="backup.json"'})
            else:r.fulfill(status=503,json={'error':'Fixture offline'})
        page.route('https://test.invalid/**',route)
        page.goto('https://test.invalid/')
        page.locator('#boot').wait_for(state='detached')
        page.locator('#cloud-sync').click()
        page.wait_for_function("document.querySelector('#cloud-status').dataset.state === 'ok'")
        page.locator('#af-settings-open').click()
        assert page.locator('#af-settings').is_visible()
        page.locator('#cloud-privacy').click()
        assert page.locator('body').evaluate("(el)=>el.classList.contains('ocultar')")
        page.locator('#cloud-privacy').click()
        old=page.locator('html').get_attribute('data-tema')
        page.locator('#af-theme-toggle').click()
        assert page.locator('html').get_attribute('data-tema')!=old
        page.locator('#af-theme-toggle').click()
        with page.expect_download() as download:page.locator('#cloud-export').click()
        assert download.value.suggested_filename=='backup.json'
        page.locator('#af-notification-settings').click()
        assert not page.locator('#af-settings').is_visible()
        assert page.locator('body').get_attribute('data-pg')=='alertas'
        assert page.locator('#af-push-panel').get_attribute('open') is not None
        if width<=760:
            bar=page.locator('.af-mobile-nav')
            assert bar.is_visible() and not page.locator('.side').is_visible()
            for nav in ('geral','lanc','patrimonio','crypto'):
                bar.locator(f'[data-nav="{nav}"]').click()
                assert page.locator('body').get_attribute('data-pg')==nav
                assert bar.locator(f'[data-nav="{nav}"]').get_attribute('aria-current')=='page'
            for nav in ('entradas','avisos','analise','relatorios','alertas'):
                page.locator('#af-more-open').click()
                page.locator(f'#af-more [data-nav="{nav}"]').click()
                assert page.locator('body').get_attribute('data-pg')==nav
                assert not page.locator('#af-more').is_visible()
            bar.locator('[data-nav="geral"]').click()
            navboxes=bar.locator('button').evaluate_all("(els)=>els.map(e=>({w:e.clientWidth,sw:e.scrollWidth}))")
            assert all(x['sw']<=x['w']+1 for x in navboxes),navboxes
            header=page.locator('.af-appbar').bounding_box()
            assert header['x']>=0 and header['x']+header['width']<=width+1,header
            assert page.locator('#top').evaluate("(e)=>e.scrollWidth<=e.clientWidth+2"),'month header overflow'
            if width==393:page.screenshot(path='/tmp/af-v14-mobile.png')
        else:
            assert page.locator('.side').is_visible() and not page.locator('.af-mobile-nav').is_visible()
            page.locator('.side [data-nav="geral"]').click()
        assert not errors,errors
        print(f'{width}px: navigation, theme, privacy, backup link, notifications and sync UI OK')
        context.close()
    browser.close()
