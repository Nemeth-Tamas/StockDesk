"""Real Chromium smoke acceptance for M10.1; never uses shop data or live providers."""
import io
import json
import os
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer

from playwright.sync_api import sync_playwright, expect
import app
import security

CODE = '4710268250975'
PASSWORD = 'stockdesk-browser-fixture-123'
PAYLOAD = {'balance': 5247, 'product': {'barcode': CODE, 'titles': {'en': 'Genius Wired Mouse DX-110'}}}

def main():
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
        'STOCKDESK_DB': str(Path(tmp) / 'browser.sqlite3'),
        'EANDB_API_TOKEN': 'mock',
    }, clear=True), patch('app.urlopen', side_effect=lambda *a, **kw: io.BytesIO(json.dumps(PAYLOAD).encode())) as provider, patch('billingo.get_json', side_effect=AssertionError('Unexpected Billingo request')):
        server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        server.security = security.Config('127.0.0.1', server.server_port, {
            'STOCKDESK_PASSWORD_HASH': security.make_hash(PASSWORD),
        })
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        origin = 'http://127.0.0.1:' + str(server.server_port)
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                context = browser.new_context(viewport={'width': 1440, 'height': 900}, accept_downloads=True)
                page = context.new_page()
                page.set_default_timeout(10000)
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(origin)
                expect(page.locator('#login')).to_be_visible()
                page.locator('#password').fill(PASSWORD)
                page.locator('#login button').click()
                expect(page.locator('#workspace-title')).to_have_text('Bevételezés', timeout=10000)
                expect(page.locator('#logout')).to_be_visible(timeout=10000)
                expect(page.locator('#lookup-mode')).to_have_attribute('aria-pressed', 'true')

                def nav(key):
                    page.locator('nav [data-route="' + key + '"]').click()

                def scan(code=CODE):
                    page.locator('#code').fill(code)
                    page.locator('#code').press('Enter')

                def stock(n):
                    expect(page.locator('#qty')).to_have_text(str(n) + ' db', timeout=10000)
                    expect(page.locator('#product')).to_be_visible()
                    expect(page.locator('#status')).to_have_class('ok')

                scan()
                stock(0)
                assert provider.call_count == 1
                page.locator('#receive-mode').click()
                scan()
                scan()
                stock(2)
                assert provider.call_count == 1, 'Cached scan spent another provider credit'

                nav('dashboard')
                expect(page.locator('#metric-units')).to_have_text('2', timeout=10000)
                expect(page.locator('#metric-products')).to_have_text('1', timeout=10000)
                expect(page.locator('#metric-labels')).to_have_text('2', timeout=10000)
                for key in ('catalogue', 'invoices', 'labels', 'counts', 'reports', 'settings'):
                    nav(key)
                    expect(page.locator('#view-' + key)).to_be_visible()
                    expect(page.locator('#view-scan')).to_be_hidden()
                    expect(page.locator('nav [data-route="' + key + '"]')).to_have_attribute('aria-current', 'page')

                nav('catalogue')
                page.locator('#search').fill('Genius')
                expect(page.locator('#catalogue .entry')).to_have_count(1, timeout=10000)
                with page.expect_response(lambda r: '/api/lookup?' in r.url and r.request.method == 'GET') as looked_up:
                    page.locator('#catalogue .entry button').click()
                assert looked_up.value.ok
                expect(page.locator('#view-scan')).to_be_visible()
                expect(page.locator('#lookup-mode')).to_have_attribute('aria-pressed', 'true')
                stock(2)

                page.once('dialog', lambda d: d.dismiss())
                nav('sale')
                expect(page.locator('#lookup-mode')).to_have_attribute('aria-pressed', 'true')
                page.once('dialog', lambda d: d.accept())
                nav('sale')
                expect(page.locator('#sale-mode')).to_have_attribute('aria-pressed', 'true')
                expect(page.locator('#sale-log')).to_be_visible()
                scan()
                stock(1)
                nav('dashboard')
                nav('receive')
                expect(page.locator('#lookup-mode')).to_have_attribute('aria-pressed', 'true')
                scan()
                stock(1)

                nav('reports')
                with page.expect_download() as downloaded:
                    page.locator('a[href="/export/inventory.csv"]').click()
                assert downloaded.value.suggested_filename == 'stockdesk-inventory.csv'
                page.once('dialog', lambda d: d.accept())
                page.locator('#logout').click()
                expect(page.locator('#login')).to_be_visible(timeout=10000)
                assert not errors, errors
                assert provider.call_count == 1
                context.close()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=10)
    print('PASS: authenticated Chromium navigation, lookup, rapid receiving, safe modes, sale, dashboard, CSV and logout', flush=True)

if __name__ == '__main__':
    main()
