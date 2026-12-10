"""CI-only container smoke test; synthetic credentials/data, no external calls.
Direct loopback requests simulate the proxy's preserved Host/Origin.
Not a TLS or browser test.
"""
import json,sys,time,uuid
from http.client import HTTPConnection

ORIGIN='https://stockdesk.test'
PASSWORD='container-test-password-123'
def call(path,data=None,cookie=None):
    c=HTTPConnection('127.0.0.1',18787,timeout=10)
    headers={'Host':'stockdesk.test','X-StockDesk-Request':'1','Origin':ORIGIN,'Content-Type':'application/json'}
    if cookie: headers['Cookie']=cookie
    try:
        c.request('GET' if data is None else 'POST',path,body=None if data is None else json.dumps(data).encode(),headers=headers)
        with c.getresponse() as r:
            raw=r.read().decode('utf-8')
            return r.status,json.loads(raw) if r.headers.get_content_type()=='application/json' else raw,dict(r.getheaders())
    finally:c.close()
def check(condition,label):
    if not condition: raise AssertionError(label)
    print('PASS '+label,flush=True)
def main():
    for _ in range(30):
        try:
            if call('/health')[0]==200: break
        except (OSError,ValueError): pass
        time.sleep(1)
    else: raise RuntimeError('Container health failed')
    check(call('/health')[1]['version']=='8.2.0','Container health')
    check(call('/api/catalogue')[0]==401,'Unauthenticated catalogue denied')
    check(call('/export/inventory.csv')[0]==401,'Unauthenticated export denied')
    status,_,headers=call('/api/session/login',{'password':PASSWORD})
    check(status==200 and 'Secure' in headers['Set-Cookie'],'Authenticated proxy-mode secure cookie')
    cookie=headers['Set-Cookie'].split(';')[0]
    if sys.argv[1]=='seed':
        status,p,_=call('/api/catalogue/create',{'gtin':'','name_hu':'Container smoke product'},cookie)
        check(status==201,'Local product creation')
        sku=p['sku']
        status,p,_=call('/api/receive',{'code':sku,'event_id':str(uuid.uuid4())},cookie)
        check(status==201 and p['quantity']==1,'Receive into persistent volume')
        print('Seeded '+sku,flush=True)
    elif sys.argv[1]=='verify':
        status,p,_=call('/api/catalogue?q=Container%20smoke%20product',cookie=cookie)
        check(status==200 and len(p['items'])==1 and p['items'][0]['quantity']==1,'Stock survives container recreation')
        check(call('/api/labels',cookie=cookie)[1]['pending']==1,'Label queue survives recreation')
    else: raise ValueError('Expected seed or verify')
    check(call('/api/session/logout',{},cookie)[0]==200,'Logout')
    check(call('/api/catalogue',cookie=cookie)[0]==401,'Session revoked')
if __name__=='__main__': main()
