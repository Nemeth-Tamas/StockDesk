import json,os,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import app,security

PASSWORD='test-password-only-123'
class SecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hash=security.make_hash(PASSWORD)
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{'STOCKDESK_DB':str(Path(tmp.name)/'test.sqlite3')},clear=True);env.start();self.addCleanup(env.stop)
        net=patch('app.urlopen',side_effect=AssertionError('Network forbidden'));net.start();self.addCleanup(net.stop)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        self.port=self.server.server_port;self.origin='http://127.0.0.1:'+str(self.port)
        self.server.security=security.Config('127.0.0.1',self.port,{'STOCKDESK_PASSWORD_HASH':self.hash})
        t=threading.Thread(target=self.server.serve_forever,daemon=True);t.start()
        self.addCleanup(lambda:(self.server.shutdown(),self.server.server_close(),t.join(timeout=5)))
    def call(self,path,data=None,cookie=None,headers=None):
        h={'X-StockDesk-Request':'1','Origin':self.origin,'Content-Type':'application/json'}
        if cookie: h['Cookie']=cookie
        if headers: h.update(headers)
        c=HTTPConnection('127.0.0.1',self.port,timeout=10)
        try:
            c.request('GET' if data is None else 'POST',path,body=None if data is None else json.dumps(data).encode(),headers=h)
            with c.getresponse() as r:
                body=r.read().decode();return r.status,body,dict(r.getheaders())
        finally:c.close()
    def login(self):
        s,b,h=self.call('/api/session/login',{'password':PASSWORD});self.assertEqual(s,200)
        return h['Set-Cookie'].split(';')[0]
    def test_authentication_boundary(self):
        self.assertIn('Bejelentkezés',self.call('/')[1])
        for path in ('/api/catalogue','/api/lookup?gtin=4710268250975','/api/billingo/list','/api/valuation','/export/inventory.csv','/label?id=1'):
            self.assertEqual(self.call(path)[0],401)
        self.assertEqual(self.call('/api/receive',{})[0],401)
        self.assertEqual(self.call('/health')[0],200)
    def test_rejected_post_body_is_drained(self):
        for size in (1,1000,3900):
            s,b,h=self.call('/api/receive',{'padding':'x'*size})
            self.assertEqual(s,401);self.assertEqual(int(h['Content-Length']),len(b.encode('utf-8')))
        c=self.login()
        s,b,h=self.call('/api/session/logout',{'padding':'x'*1000},c,{'Origin':'https://evil.invalid'})
        self.assertEqual(s,403);self.assertEqual(int(h['Content-Length']),len(b.encode('utf-8')))
        self.assertEqual(self.call('/api/catalogue',cookie=c)[0],200)
    def test_wrong_content_type_rejected_without_reset(self):
        c=self.login()
        s,b,h=self.call('/api/receive',{'padding':'x'*1000},c,{'Content-Type':'text/plain'})
        self.assertEqual(s,415)
        self.assertEqual(int(h['Content-Length']),len(b.encode('utf-8')))
    def test_login_logout(self):
        cookie=self.login()
        self.assertIn('StockDesk',self.call('/',cookie=cookie)[1])
        self.assertEqual(self.call('/api/catalogue',cookie=cookie)[0],200)
        self.assertEqual(self.call('/api/session/logout',{},cookie)[0],200)
        self.assertEqual(self.call('/api/catalogue',cookie=cookie)[0],401)
    def test_wrong_password_and_throttle(self):
        for _ in range(5): self.assertEqual(self.call('/api/session/login',{'password':'wrong'})[0],401)
        self.assertEqual(self.call('/api/session/login',{'password':PASSWORD})[0],429)
    def test_origin_and_host(self):
        c=self.login()
        for h in ({'Origin':'https://evil.invalid'},{'Host':'evil.invalid'},{'Sec-Fetch-Site':'same-site'},{'X-StockDesk-Request':'0'}):
            self.assertEqual(self.call('/api/catalogue',cookie=c,headers=h)[0],403)
        self.assertEqual(self.call('/api/session/logout',{},c,{'Origin':'null'})[0],403)
    def test_session_expiry(self):
        c=self.login();cfg=self.server.security
        with cfg.lock:
            for k in cfg.sessions: cfg.sessions[k]=0
        self.assertEqual(self.call('/api/catalogue',cookie=c)[0],401)
    def test_cookie_and_security_headers(self):
        s,b,h=self.call('/api/session/login',{'password':PASSWORD})
        self.assertEqual(s,200);self.assertIn('HttpOnly',h['Set-Cookie']);self.assertIn('SameSite=Strict',h['Set-Cookie'])
        self.assertEqual(h['Cache-Control'],'no-store');self.assertEqual(h['X-Frame-Options'],'DENY')
        self.assertIn("frame-ancestors 'none'",h['Content-Security-Policy'])
    def test_network_config(self):
        for e in ({},{'STOCKDESK_PASSWORD_HASH':self.hash},{'STOCKDESK_PROXY_MODE':'1','STOCKDESK_PASSWORD_HASH':self.hash,'STOCKDESK_PUBLIC_ORIGIN':'http://shop.example'}):
            with self.assertRaises(ValueError): security.Config('0.0.0.0',18787,e)
        c=security.Config('0.0.0.0',18787,{'STOCKDESK_PROXY_MODE':'1','STOCKDESK_PASSWORD_HASH':self.hash,'STOCKDESK_PUBLIC_ORIGIN':'https://stock.example'})
        self.assertIn('Secure',c.cookie('token'));self.assertEqual(c.hosts,{'stock.example'})
    def test_local_development(self):
        self.server.security=security.Config('127.0.0.1',self.port,{})
        self.assertEqual(self.call('/api/catalogue')[0],200)
        self.assertEqual(self.call('/api/catalogue',headers={'Host':'evil.invalid'})[0],403)
        self.assertEqual(self.call('/api/receive',{},headers={'Origin':'https://evil.invalid'})[0],403)
