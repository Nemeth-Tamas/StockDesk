"""Single-operator security boundary for loopback or a private HTTPS proxy backend."""
import os,re,hashlib,hmac,secrets,time,threading,ipaddress
from urllib.parse import urlsplit
from http.cookies import SimpleCookie,CookieError
from getpass import getpass

ROUNDS=600000
TTL=12*60*60
COOKIE='stockdesk_session'
def make_hash(password):
    if not isinstance(password,str) or not 16<=len(password)<=256: raise ValueError('Password must contain 16–256 characters.')
    salt=secrets.token_bytes(16)
    return 'pbkdf2_sha256$600000$'+salt.hex()+'$'+hashlib.pbkdf2_hmac('sha256',password.encode(),salt,ROUNDS).hex()

def parse_hash(value):
    m=re.fullmatch(r'pbkdf2_sha256\$600000\$([0-9a-f]{32})\$([0-9a-f]{64})',value)
    if not m: raise ValueError('Invalid STOCKDESK_PASSWORD_HASH. Generate it with python security.py.')
    return bytes.fromhex(m[1]),bytes.fromhex(m[2])

def loopback(host):
    try: return ipaddress.ip_address(host).is_loopback
    except ValueError: return host=='localhost'

class Config:
    def __init__(self,host,port,env=None):
        env=os.environ if env is None else env
        value=env.get('STOCKDESK_PASSWORD_HASH','').strip()
        self.password=parse_hash(value) if value else None
        self.proxy=env.get('STOCKDESK_PROXY_MODE','0')
        if self.proxy not in ('0','1'): raise ValueError('STOCKDESK_PROXY_MODE must be 0 or 1.')
        self.proxy=self.proxy=='1'
        origin=env.get('STOCKDESK_PUBLIC_ORIGIN','').strip()
        if self.proxy and (not self.password or not origin): raise ValueError('Proxy deployment requires a password hash and public HTTPS origin.')
        if not loopback(host) and not self.proxy: raise ValueError('Non-loopback binding requires explicit private HTTPS proxy mode.')
        if origin and not self.password: raise ValueError('A public origin requires authentication.')
        if not origin: origin='http://127.0.0.1:'+str(port)
        p=urlsplit(origin)
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.path or p.query or p.fragment or origin!=p.scheme+'://'+p.netloc or not re.fullmatch(r'[A-Za-z0-9.:\[\]-]+',p.netloc):
            raise ValueError('Invalid STOCKDESK_PUBLIC_ORIGIN; use exact scheme and host, no trailing slash.')
        if self.proxy and p.scheme!='https': raise ValueError('Proxy mode requires HTTPS public origin.')
        if not self.proxy and (not loopback(p.hostname) or p.scheme!='http' or (p.port or 80)!=port): raise ValueError('Direct mode supports only loopback HTTP on the listening port.')
        self.origin=origin;self.secure=p.scheme=='https'
        self.hosts={p.netloc.lower()} if self.password else {'127.0.0.1:'+str(port),'localhost:'+str(port),'[::1]:'+str(port)}
        if port==80 and not self.password: self.hosts.update(('127.0.0.1','localhost','[::1]'))
        self.lock=threading.Lock();self.sessions={};self.failures=[]

    @property
    def enabled(self): return self.password is not None

    def request_allowed(self,headers,method,path):
        hosts=headers.get_all('Host') or []
        if len(hosts)!=1 or hosts[0].lower() not in self.hosts: return False
        # Reject cross-origin browser subresources/mutations, including sibling sites.
        if headers.get('Sec-Fetch-Site','') in ('cross-site','same-site') and (path.startswith('/api/') or method!='GET'): return False
        origins=headers.get_all('Origin') or []
        expected=self.origin if self.enabled else 'http://'+hosts[0].lower()
        if len(origins)>1 or (origins and origins[0]!=expected): return False
        if self.enabled and (method=='POST' or path.startswith('/api/')) and headers.get('X-StockDesk-Request')!='1': return False
        if self.enabled and method=='POST' and origins!=[self.origin]: return False
        return True

    def token(self,headers):
        try:
            cookie=SimpleCookie();cookie.load(headers.get('Cookie',''))
            value=cookie[COOKIE].value if COOKIE in cookie else ''
            return value if re.fullmatch(r'[A-Za-z0-9_-]{43}',value) else ''
        except (CookieError,ValueError): return ''

    def authenticated(self,headers):
        if not self.enabled: return True
        token=self.token(headers)
        with self.lock:
            now=time.monotonic()
            self.sessions={k:v for k,v in self.sessions.items() if v>now}
            return token in self.sessions

    def login(self,password):
        if not self.enabled: return 403,None
        if not isinstance(password,str) or len(password)>256: return 400,None
        with self.lock:
            now=time.monotonic()
            self.failures=[t for t in self.failures if now-t<60]
            if len(self.failures)>=5: return 429,None
            salt,digest=self.password
            got=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,ROUNDS)
            if not hmac.compare_digest(got,digest):
                self.failures.append(now);return 401,None
            self.failures.clear()
            self.sessions={k:v for k,v in self.sessions.items() if v>now}
            while len(self.sessions)>=64: del self.sessions[min(self.sessions,key=self.sessions.get)]
            token=secrets.token_urlsafe(32);self.sessions[token]=time.monotonic()+TTL
            return 200,token

    def logout(self,headers):
        with self.lock: self.sessions.pop(self.token(headers),None)

    def cookie(self,token=''):
        return COOKIE+'='+token+'; Path=/; HttpOnly; SameSite=Strict; Max-Age='+str(TTL if token else 0)+('; Secure' if self.secure else '')

LOGIN_PAGE="""<!doctype html><html lang="hu"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>StockDesk · Bejelentkezés</title>
<style>body{font:16px system-ui;background:#f2f5f8;color:#182538;margin:0;padding:24px}main{max-width:380px;margin:12vh auto;background:white;border:1px solid #dbe2e9;border-radius:14px;padding:24px}input,button{box-sizing:border-box;width:100%;font:inherit;padding:12px;margin:8px 0;border-radius:8px;border:1px solid #9aacc1}button{background:#234c80;color:white}p{min-height:24px}</style>
<main><h1>StockDesk</h1><p>Bejelentkezés</p><form id="login"><label for="password">Jelszó</label><input id="password" type="password" autocomplete="current-password" maxlength="256" autofocus required><button>Belépés</button></form><p id="status" role="status"></p></main>
<script>document.querySelector('#login').onsubmit=async e=>{e.preventDefault();const p=document.querySelector('#password'),b=e.target.querySelector('button'),s=document.querySelector('#status');b.disabled=true;try{const r=await fetch('/api/session/login',{method:'POST',headers:{'Content-Type':'application/json','X-StockDesk-Request':'1'},body:JSON.stringify({password:p.value})});p.value='';if(r.ok){location.replace('/');return}const data=await r.json();s.textContent=data.error||'Sikertelen bejelentkezés.'}catch(e){s.textContent='Kapcsolati hiba.'}finally{b.disabled=false;p.focus()}};</script></html>"""

if __name__=='__main__':
    try:
        p=getpass('New StockDesk password (at least 16 characters): ')
        if p!=getpass('Repeat password: '): raise ValueError('Passwords do not match.')
        print('STOCKDESK_PASSWORD_HASH='+make_hash(p))
    except (ValueError,KeyboardInterrupt,EOFError) as e:
        print(str(e) or 'Cancelled.');raise SystemExit(1)
