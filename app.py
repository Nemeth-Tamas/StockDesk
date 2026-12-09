#!/usr/bin/env python3
import json, os, re, sqlite3, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

ORIGIN = 'https://ean-db.com/api/v2/product/'
PAGE = Path(__file__).with_name('index.html')
DB = Path(__file__).with_name('stockdesk-cache.sqlite3')
LOCK = threading.Lock()

def load_env(path=None):
    """Read local configuration; explicitly set environment variables win."""
    path = Path(path) if path is not None else Path(__file__).with_name('.env')
    if not path.exists(): return
    allowed = {'EANDB_API_TOKEN','STOCKDESK_PORT','STOCKDESK_HOST','STOCKDESK_DB'}
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line: continue
        key, value = (x.strip() for x in line.split('=',1))
        if key not in allowed: continue
        if len(value)>=2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        os.environ.setdefault(key,value)

def suggested_hu(p):
    """Conservative suggestions, never claim unrestricted translation."""
    if p.get('title_hu_provider'): return p['title_hu_provider'], 'provider'
    title = p['title']
    pairs = [('wireless mouse','vezeték nélküli egér'), ('wired mouse','vezetékes egér'),
             ('gaming mouse','gamer egér'), ('USB flash drive','USB pendrive'),
             ('wireless keyboard','vezeték nélküli billentyűzet'),
             ('wired keyboard','vezetékes billentyűzet'), ('mouse','egér'),
             ('keyboard','billentyűzet'), ('headphones','fejhallgató')]
    suggestion = title
    for old,new in pairs:
        suggestion = re.sub(r'\b'+re.escape(old)+r'\b',new,suggestion,flags=re.I)
    return (suggestion,'suggested') if suggestion != title else ('','missing')

def catalogue_product(db, key, p):
    row = db.execute('SELECT name_hu FROM local_names WHERE gtin_key=?',(key,)).fetchone()
    name, state = (row[0],'approved') if row else suggested_hu(p)
    return {**p,'name_hu':name,'name_hu_state':state}

def save_name(code, name):
    if not isinstance(code,str) or not valid_gtin(code) or not isinstance(name,str) or not name.strip() or len(name.strip())>300:
        return 400,{'error':'Adj meg érvényes vonalkódot és 1–300 karakteres nevet.'}
    key=code.zfill(14)
    try:
        with LOCK:
            db=connect()
            try:
                row=db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()
                if not row: return 404,{'error':'A termék nincs a helyi adatbázisban.'}
                db.execute('INSERT INTO local_names(gtin_key,name_hu) VALUES (?,?) ON CONFLICT(gtin_key) DO UPDATE SET name_hu=excluded.name_hu',(key,name.strip()))
                db.commit()
                return 200,catalogue_product(db,key,json.loads(row[0]))
            finally: db.close()
    except (sqlite3.Error,ValueError,OSError): return 500,{'error':'Nem sikerült menteni a terméknevet.'}

def catalogue_search(query=''):
    try:
        with LOCK:
            db=connect()
            try:
                rows=db.execute('SELECT gtin_key,payload FROM products ORDER BY fetched_at DESC,gtin_key').fetchall()
                items=[]
                for key,payload in rows:
                    p=catalogue_product(db,key,json.loads(payload))
                    haystack=' '.join(str(p.get(k) or '') for k in ('title','name_hu','barcode','brand')).casefold()+' '+key
                    if query.strip().casefold() in haystack: items.append(p)
                return 200,{'items':items[:100],'count':len(items),'total':len(rows)}
            finally: db.close()
    except (sqlite3.Error,ValueError,OSError): return 500,{'error':'Nem sikerült betölteni a helyi katalógust.'}


def valid_gtin(code):
    return bool(re.fullmatch(r'(?:[0-9]{8}|[0-9]{12}|[0-9]{13}|[0-9]{14})', code)) and (sum(int(n)*(3 if i%2==0 else 1) for i,n in enumerate(reversed(code[:-1])))+int(code[-1]))%10==0

def localized(values):
    if not isinstance(values, dict): return None
    for lang in ('hu','en','de'):
        if isinstance(values.get(lang),str) and values[lang].strip(): return values[lang].strip()
    return next((v.strip() for v in values.values() if isinstance(v,str) and v.strip()),None)

def normalize(p, code):
    barcode = p.get('barcode')
    if not isinstance(barcode,str) or not valid_gtin(barcode) or barcode.zfill(14)!=code.zfill(14):
        raise ValueError('Provider returned a different or invalid barcode.')
    title=localized(p.get('titles'))
    if not title: raise ValueError('Provider returned no product title.')
    manufacturer=p.get('manufacturer') or {}
    categories=[{'id':c.get('id'),'title':localized(c.get('titles'))} for c in (p.get('categories') or []) if isinstance(c,dict)]
    brands=[localized(b.get('titles')) for b in (p.get('relatedBrands') or []) if isinstance(b,dict)]
    return {'barcode':barcode,'title':title,'brand':localized(manufacturer.get('titles')) if isinstance(manufacturer,dict) else None,'categories':categories,'related_brands':[b for b in brands if b],'provider':'EAN-DB','title_hu_provider':(p.get('titles') or {}).get('hu') or None}

def connect():
    db=sqlite3.connect(os.environ.get('STOCKDESK_DB',str(DB)),timeout=10)
    db.execute('CREATE TABLE IF NOT EXISTS products (gtin_key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at TEXT DEFAULT CURRENT_TIMESTAMP)')
    db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS local_names (gtin_key TEXT PRIMARY KEY, name_hu TEXT NOT NULL, FOREIGN KEY(gtin_key) REFERENCES products(gtin_key))')
    return db

def lookup(code):
    start=time.monotonic()
    if not valid_gtin(code): return 400, {'error':'Invalid GTIN length or check digit. Scan the EAN/UPC on the box.'}
    key=code.zfill(14)
    def result(p, source, balance):
        return 200,{**p,'scanned_gtin':code,'source':source,'balance':balance,'balance_is_last_known':source=='cache','elapsed_ms':round((time.monotonic()-start)*1000)}
    # Serialize cache check and paid request, avoiding duplicate charges on simultaneous scans.
    try:
        with LOCK:
            db=connect()
            try:
                row=db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()
                last=db.execute("SELECT value FROM settings WHERE key='balance'").fetchone()
                balance=int(last[0]) if last else None
                if row: return result(catalogue_product(db,key,json.loads(row[0])),'cache',balance)
                token=os.environ.get('EANDB_API_TOKEN','').strip()
                if not token: return 503,{'error':'EANDB_API_TOKEN is not configured. Copy .env.example to .env, set your JWT, and restart.'}
                req=Request(ORIGIN+code,headers={'Accept':'application/json','Authorization':'Bearer '+token,'User-Agent':'StockDesk-POC/0.2'})
                try:
                    with urlopen(req,timeout=12) as res: body=json.load(res)
                except HTTPError as e:
                    try: error=json.load(e)
                    except (ValueError,OSError): error={}
                    finally: e.close()
                    desc=(error.get('error') or {}).get('description','') if isinstance(error,dict) and isinstance(error.get('error'),dict) else ''
                    # Never echo credentials, even if an upstream error contains them.
                    desc=str(desc).replace(token,'[redacted]')
                    if e.code==404: return 404,{'error':'Product not found in EAN-DB. No lookup credit charged.'}
                    if e.code in (401,403): return 403,{'error':desc or 'EAN-DB access denied. Check JWT and account balance.'}
                    if e.code==429: return 429,{'error':'EAN-DB rate limit reached. Try again later.'}
                    return 502,{'error':f'EAN-DB HTTP {e.code}: '+(desc or 'Request failed.')}
                except (URLError,TimeoutError,OSError,ValueError): return 502,{'error':'EAN-DB connection failed, timed out or returned invalid JSON. No automatic retry.'}
                try:
                    p=normalize(body['product'],code)
                except (KeyError,TypeError,AttributeError,ValueError) as e:
                    return 502,{'error':'EAN-DB returned unusable product information. Check the barcode.'}
                if type(body.get('balance')) is int:
                    balance=body['balance']
                    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES ('balance',?)",(str(balance),))
                db.execute('INSERT INTO products(gtin_key,payload) VALUES (?,?)',(key,json.dumps(p,ensure_ascii=False)))
                db.commit()
                return result(catalogue_product(db,key,p),'live',balance)
            finally: db.close()
    except (sqlite3.Error,ValueError,OSError):
        return 500,{'error':'Local cache could not be read or saved. Check database permissions before retrying.'}

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed=urlsplit(self.path)
        if parsed.path=='/':
            self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(PAGE.read_bytes()); return
        if parsed.path=='/favicon.ico':
            self.send_response(204); self.end_headers(); return
        if parsed.path=='/api/lookup':
            code=parse_qs(parsed.query).get('gtin',[''])[0].strip()
            status,data=lookup(code)
        elif parsed.path=='/api/catalogue': status,data=catalogue_search(parse_qs(parsed.query).get('q',[''])[0])
        elif parsed.path=='/health': status,data=200,{'status':'ok','version':'1.1.1','mode':'catalogue-only','provider':'EAN-DB'}
        else: status,data=404,{'error':'Not found'}
        self.send_json(status,data)

    def send_json(self,status,data):
        self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(json.dumps(data,ensure_ascii=False).encode())

    def do_POST(self):
        if urlsplit(self.path).path!='/api/catalogue/name':
            return self.send_json(404,{'error':'Not found'})
        if self.headers.get_content_type()!='application/json':
            return self.send_json(415,{'error':'JSON required'})
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=4096: raise ValueError()
            data=json.loads(self.rfile.read(length))
            if not isinstance(data,dict): raise ValueError()
        except (ValueError,TypeError):
            return self.send_json(400,{'error':'Invalid request'})
        status,p=save_name(data.get('gtin'),data.get('name_hu'))
        self.send_json(status,p)

if __name__=='__main__':
    load_env()

    host=os.environ.get('STOCKDESK_HOST','127.0.0.1'); port=int(os.environ.get('STOCKDESK_PORT','18787'))
    server=ThreadingHTTPServer((host,port),Handler)
    print(f'StockDesk M1.1.1: http://{host}:{port}',flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStockDesk stopped.',flush=True)
    finally:
        server.server_close()
