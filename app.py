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
    return {'barcode':barcode,'title':title,'brand':localized(manufacturer.get('titles')) if isinstance(manufacturer,dict) else None,'categories':categories,'related_brands':[b for b in brands if b],'provider':'EAN-DB'}

def connect():
    db=sqlite3.connect(os.environ.get('STOCKDESK_DB',str(DB)),timeout=10)
    db.execute('CREATE TABLE IF NOT EXISTS products (gtin_key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at TEXT DEFAULT CURRENT_TIMESTAMP)')
    db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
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
                if row: return result(json.loads(row[0]),'cache',balance)
                token=os.environ.get('EANDB_API_TOKEN','').strip()
                if not token: return 503,{'error':'EANDB_API_TOKEN is not configured. Set it in PowerShell and restart.'}
                req=Request(ORIGIN+code,headers={'Accept':'application/json','Authorization':'Bearer '+token,'User-Agent':'StockDesk-POC/0.2'})
                try:
                    with urlopen(req,timeout=12) as res: body=json.load(res)
                except HTTPError as e:
                    try: error=json.load(e)
                    except (ValueError,OSError): error={}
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
                return result(p,'live',balance)
            finally: db.close()
    except (sqlite3.Error,ValueError,OSError):
        return 500,{'error':'Local cache could not be read or saved. Check database permissions before retrying.'}

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed=urlsplit(self.path)
        if parsed.path=='/':
            self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(PAGE.read_bytes()); return
        if parsed.path=='/api/lookup':
            code=parse_qs(parsed.query).get('gtin',[''])[0].strip()
            status,data=lookup(code)
        elif parsed.path=='/health': status,data=200,{'status':'ok','version':'0.2.0','mode':'lookup-only','provider':'EAN-DB'}
        else: status,data=404,{'error':'Not found'}
        self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(json.dumps(data,ensure_ascii=False).encode())

if __name__=='__main__':
    host=os.environ.get('STOCKDESK_HOST','127.0.0.1'); port=int(os.environ.get('STOCKDESK_PORT','18787'))
    server=ThreadingHTTPServer((host,port),Handler)
    print(f'StockDesk M0.2: http://{host}:{port}',flush=True)
    server.serve_forever()
