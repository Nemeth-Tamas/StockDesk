#!/usr/bin/env python3
import json, os, re, sqlite3, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from contextlib import closing
import uuid
import html as markup
from labels import label_html
import invoices
import nav_xml
import billingo
import sales
import counts
import opening
import reports
import security
from db_lock import database_lock

ORIGIN = 'https://ean-db.com/api/v2/product/'
PAGE = Path(__file__).with_name('index.html')
DB = Path(__file__).with_name('stockdesk-cache.sqlite3')
LOCK = threading.Lock()

def load_env(path=None):
    """Read local configuration; explicitly set environment variables win."""
    path = Path(path) if path is not None else Path(__file__).with_name('.env')
    if not path.exists(): return
    allowed = {'EANDB_API_TOKEN','STOCKDESK_PORT','STOCKDESK_HOST','STOCKDESK_DB','BILLINGO_API_KEY','STOCKDESK_PASSWORD_HASH','STOCKDESK_PUBLIC_ORIGIN','STOCKDESK_PROXY_MODE'}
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
    overrides=db.execute('SELECT brand,model,mpn,category FROM product_details WHERE gtin_key=?',(key,)).fetchone()
    local=dict(zip(('brand','model','mpn','category_hu'),overrides)) if overrides else {}
    aliases=[r[0] for r in db.execute('SELECT code FROM barcode_aliases WHERE gtin_key=? ORDER BY code',(key,))]
    return {**p,'provider_brand':p.get('brand'),**local,'name_hu':name,'name_hu_state':state,'aliases':aliases,'price':invoices.current_price(db,key),'pricing_policy':invoices.policy(db,key),**stock_info(db,key)}

def save_name(code, name):
    if not scan_code(code) or not isinstance(name,str) or not name.strip() or len(name.strip())>300:
        return 400,{'error':'Adj meg érvényes vonalkódot és 1–300 karakteres nevet.'}
    try:
        with LOCK:
            db=connect()
            try:
                key=resolve_key(db,code)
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
                    haystack=' '.join(str(p.get(k) or '') for k in ('title','name_hu','barcode','brand','sku','model','mpn','category_hu')).casefold()+' '+key+' '+' '.join(p['aliases']).casefold()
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
    db.execute('CREATE TABLE IF NOT EXISTS product_ids (id INTEGER PRIMARY KEY AUTOINCREMENT, gtin_key TEXT NOT NULL UNIQUE REFERENCES products(gtin_key))')
    db.execute('CREATE TABLE IF NOT EXISTS movements (id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, gtin_key TEXT NOT NULL REFERENCES products(gtin_key), delta INTEGER NOT NULL CHECK(delta IN (-1,1)), reversal_of INTEGER UNIQUE REFERENCES movements(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, CHECK((delta=1 AND reversal_of IS NULL) OR (delta=-1 AND reversal_of IS NOT NULL)))')
    db.execute('CREATE INDEX IF NOT EXISTS movement_product ON movements(gtin_key)')
    db.execute('CREATE TABLE IF NOT EXISTS product_details (gtin_key TEXT PRIMARY KEY REFERENCES products(gtin_key), brand TEXT, model TEXT, mpn TEXT, category TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS barcode_aliases (code TEXT PRIMARY KEY, gtin_key TEXT NOT NULL REFERENCES products(gtin_key))')
    db.execute("CREATE TABLE IF NOT EXISTS label_jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, gtin_key TEXT NOT NULL REFERENCES products(gtin_key), movement_id INTEGER UNIQUE REFERENCES movements(id), request_id TEXT UNIQUE, state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','printed','cancelled')), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, finished_at TEXT)")
    db.execute('CREATE INDEX IF NOT EXISTS label_job_state ON label_jobs(state,id)')
    db.execute('INSERT INTO product_ids(gtin_key) SELECT gtin_key FROM products WHERE NOT EXISTS (SELECT 1 FROM product_ids WHERE product_ids.gtin_key=products.gtin_key) ORDER BY fetched_at,gtin_key')
    invoices.init(db)
    sales.init(db)
    counts.init(db)
    opening.init(db)
    db.commit()
    return db

def stock_info(db,key):
    row=db.execute('SELECT id FROM product_ids WHERE gtin_key=?',(key,)).fetchone()
    if not row:
        row=(db.execute('INSERT INTO product_ids(gtin_key) VALUES (?)',(key,)).lastrowid,)
    qty=db.execute('SELECT COALESCE(SUM(delta),0) FROM movements WHERE gtin_key=?',(key,)).fetchone()[0]
    return {'sku':f'SD-{row[0]:06d}','quantity':qty-sales.quantity_sold(db,key)-counts.lost_quantity(db,key)}

def scan_code(code):
    return isinstance(code,str) and bool(re.fullmatch(r'[A-Za-z0-9_.:/+-]{1,80}',code))

def alias_key(code):
    return code.zfill(14) if valid_gtin(code) else code.upper()

def resolve_key(db, code):
    if not scan_code(code): return None
    match=re.fullmatch(r'SD-([0-9]{6,12})',code.upper())
    if match:
        row=db.execute('SELECT gtin_key FROM product_ids WHERE id=?',(int(match[1]),)).fetchone()
        return row[0] if row else None
    row=db.execute('SELECT gtin_key FROM barcode_aliases WHERE code=?',(alias_key(code),)).fetchone()
    if row: return row[0]
    return code.zfill(14) if valid_gtin(code) else None

def save_details(code,brand,model,mpn,category):
    fields=(brand,model,mpn,category)
    if not scan_code(code) or any(not isinstance(v,str) or len(v.strip())>150 for v in fields):
        return 400,{'error':'Érvénytelen termékadat.'}
    try:
        with LOCK, closing(connect()) as db, db:
            key=resolve_key(db,code)
            row=db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()
            if not row: return 404,{'error':'A termék nem található.'}
            db.execute('INSERT INTO product_details VALUES (?,?,?,?,?) ON CONFLICT(gtin_key) DO UPDATE SET brand=excluded.brand,model=excluded.model,mpn=excluded.mpn,category=excluded.category',(key,*(v.strip() for v in fields)))
            return 200,catalogue_product(db,key,json.loads(row[0]))
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'A termékadatok mentése sikertelen.'}

def add_alias(code,alias):
    if not scan_code(code) or not scan_code(alias) or alias.upper().startswith('SD-') or (alias.isdigit() and len(alias)<4) or (alias.isdigit() and len(alias) in (8,12,13,14) and not valid_gtin(alias)):
        return 400,{'error':'Érvénytelen vagy fenntartott vonalkód.'}
    try:
        with LOCK, closing(connect()) as db, db:
            key=resolve_key(db,code)
            row=db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()
            if not row: return 404,{'error':'A termék nem található.'}
            a=alias_key(alias)
            existing=db.execute('SELECT gtin_key FROM barcode_aliases WHERE code=?',(a,)).fetchone()
            primary=db.execute('SELECT gtin_key FROM products WHERE gtin_key=?',(a,)).fetchone()
            if (existing and existing[0]!=key) or (primary and primary[0]!=key):
                return 409,{'error':'Ez a vonalkód másik termékhez tartozik.'}
            if not primary: db.execute('INSERT OR IGNORE INTO barcode_aliases VALUES (?,?)',(a,key))
            return 200,catalogue_product(db,key,json.loads(row[0]))
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'A vonalkód mentése sikertelen.'}

def label_jobs():
    try:
        with LOCK, closing(connect()) as db:
            rows=db.execute("SELECT id,gtin_key,movement_id,state,created_at FROM label_jobs ORDER BY CASE WHEN state='pending' THEN 0 ELSE 1 END,id DESC LIMIT 100").fetchall()
            items=[]
            for jid,key,mid,state,created in rows:
                p=catalogue_product(db,key,json.loads(db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()[0]))
                items.append({'id':jid,'sku':p['sku'],'name':p['name_hu'] or p['title'],'movement_id':mid,'state':state,'created_at':created})
            pending=db.execute("SELECT COUNT(*) FROM label_jobs WHERE state='pending'").fetchone()[0]
            return 200,{'items':items,'pending':pending}
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'A címkenapló nem tölthető be.'}

def queue_label(code,event):
    if not scan_code(code) or not valid_event(event): return 400,{'error':'Érvénytelen kérés.'}
    try:
        with LOCK, closing(connect()) as db, db:
            key=resolve_key(db,code)
            if not db.execute('SELECT 1 FROM products WHERE gtin_key=?',(key,)).fetchone(): return 404,{'error':'Ismeretlen termék.'}
            row=db.execute('SELECT id,gtin_key,state FROM label_jobs WHERE request_id=?',(event,)).fetchone()
            if row:
                if row[1]!=key: return 409,{'error':'Az eseményazonosító már használatban van.'}
                return 200,{'id':row[0],'state':row[2]}
            jid=db.execute('INSERT INTO label_jobs(gtin_key,request_id) VALUES (?,?)',(key,event)).lastrowid
            return 201,{'id':jid,'state':'pending'}
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'A címke sorba állítása sikertelen.'}

def finish_label(jid,state):
    if type(jid) is not int or jid<=0 or state not in ('printed','cancelled'): return 400,{'error':'Érvénytelen címkeművelet.'}
    try:
        with LOCK, closing(connect()) as db, db:
            row=db.execute('SELECT state FROM label_jobs WHERE id=?',(jid,)).fetchone()
            if not row: return 404,{'error':'A címke nem található.'}
            if row[0]==state: return 200,{'id':jid,'state':state}
            if row[0]!='pending': return 409,{'error':'A címke már lezárt állapotú.'}
            db.execute('UPDATE label_jobs SET state=?,finished_at=CURRENT_TIMESTAMP WHERE id=?',(state,jid))
            return 200,{'id':jid,'state':state}
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'A címke állapota nem menthető.'}

def get_label(jid,width,height):
    try:
        if not (25<=width<=110 and 18<=height<=100): return 400,'Érvénytelen címkeméret.'
        with LOCK, closing(connect()) as db:
            row=db.execute('SELECT gtin_key,state FROM label_jobs WHERE id=?',(jid,)).fetchone()
            if not row or row[1]!='pending': return 404,'Nincs nyitott címke.'
            p=catalogue_product(db,row[0],json.loads(db.execute('SELECT payload FROM products WHERE gtin_key=?',(row[0],)).fetchone()[0]))
            return 200,label_html(p['sku'],p['name_hu'] or p['title'],width,height)
    except (sqlite3.Error,OSError,ValueError): return 500,'A címke nem tölthető be.'

def create_product(code,name,brand=''):
    if not isinstance(code,str) or (code and not valid_gtin(code)) or not isinstance(name,str) or not 1<=len(name.strip())<=300 or not isinstance(brand,str) or len(brand.strip())>100:
        return 400,{'error':'Érvényes vagy üres GTIN, 1–300 karakteres név és legfeljebb 100 karakteres márka szükséges.'}
    key=code.zfill(14) if code else 'local:'+str(uuid.uuid4())
    p={'barcode':code or None,'title':name.strip(),'brand':brand.strip() or None,'categories':[],'related_brands':[],'provider':'Manual','title_hu_provider':None}
    try:
        with LOCK, closing(connect()) as db, db:
            if db.execute('SELECT 1 FROM products WHERE gtin_key=?',(key,)).fetchone() or (code and db.execute('SELECT 1 FROM barcode_aliases WHERE code=?',(key,)).fetchone()): return 409,{'error':'Ez a vonalkód már szerepel a katalógusban.'}
            db.execute('INSERT INTO products(gtin_key,payload) VALUES (?,?)',(key,json.dumps(p,ensure_ascii=False)))
            db.execute('INSERT INTO local_names(gtin_key,name_hu) VALUES (?,?)',(key,name.strip()))
            result=catalogue_product(db,key,p)
            return 201,result
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'A termék mentése sikertelen.'}

def valid_event(event):
    try: return isinstance(event,str) and str(uuid.UUID(event))==event
    except (ValueError,TypeError,AttributeError): return False

def movement_result(db,row,replayed=False):
    mid,event,key,delta,rev,created=row
    p=catalogue_product(db,key,json.loads(db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()[0]))
    undone=bool(db.execute('SELECT 1 FROM movements WHERE reversal_of=?',(mid,)).fetchone())
    return {**p,'movement_id':mid,'event_id':event,'delta':delta,'reversal_of':rev,'created_at':created,'replayed':replayed,'undone':undone,'sold':sales.receipt_sold(db,mid) if delta==1 else False,'count_protected':counts.protected(db,mid) or bool(db.execute('SELECT 1 FROM opening_units WHERE receipt_id=?',(mid,)).fetchone()),'allocation':invoices.allocation(db,rev if rev is not None else mid)}

MOVEMENT_FIELDS='id,event_id,gtin_key,delta,reversal_of,created_at'

def receive(code,event,invoice_id=None):
    if invoice_id is not None and (type(invoice_id) is not int or invoice_id<=0): return 400,{'error':'Érvénytelen számlaazonosító.'}
    if not valid_event(event) or not scan_code(code) or (code.isdigit() and len(code) in (8,12,13,14) and not valid_gtin(code)) or (code.isdigit() and len(code)<4):
        return 400,{'error':'Érvénytelen vonalkód vagy eseményazonosító.'}
    try:
        # Check replay before touching the provider. Never hold LOCK across lookup().
        with LOCK, closing(connect()) as db:
            key=resolve_key(db,code)
            if db.execute('SELECT 1 FROM opening_batches WHERE event_id=?',(event,)).fetchone(): return 409,{'error':'Az eseményazonosító már használatban van.'}
            if db.execute('SELECT 1 FROM stock_counts WHERE event_id=?',(event,)).fetchone(): return 409,{'error':'Az eseményazonosító már használatban van.'}
            if db.execute('SELECT 1 FROM stock_sales WHERE event_id=?',(event,)).fetchone(): return 409,{'error':'Az eseményazonosító már használatban van.'}
            row=db.execute('SELECT '+MOVEMENT_FIELDS+' FROM movements WHERE event_id=?',(event,)).fetchone()
            if row:
                prior=invoices.allocation(db,row[0])
                if row[2]!=key or row[3]!=1 or (prior['invoice_id'] if prior else None)!=invoice_id: return 409,{'error':'Az eseményazonosító már használatban van.'}
                return 200,movement_result(db,row,True)
            if invoice_id is not None and not db.execute('SELECT 1 FROM supplier_invoices WHERE id=?',(invoice_id,)).fetchone(): return 404,{'error':'A kiválasztott számla nem található.'}
        status,p=lookup(code)
        if status!=200: return status,p
        with LOCK, closing(connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            key=resolve_key(db,p['sku'])
            if db.execute('SELECT 1 FROM opening_batches WHERE event_id=?',(event,)).fetchone(): return 409,{'error':'Az eseményazonosító már használatban van.'}
            if db.execute('SELECT 1 FROM stock_counts WHERE event_id=?',(event,)).fetchone(): return 409,{'error':'Az eseményazonosító már használatban van.'}
            if db.execute('SELECT 1 FROM stock_sales WHERE event_id=?',(event,)).fetchone(): return 409,{'error':'Az eseményazonosító már használatban van.'}
            row=db.execute('SELECT '+MOVEMENT_FIELDS+' FROM movements WHERE event_id=?',(event,)).fetchone()
            if row:
                prior=invoices.allocation(db,row[0])
                if row[2]!=key or row[3]!=1 or (prior['invoice_id'] if prior else None)!=invoice_id: return 409,{'error':'Az eseményazonosító már használatban van.'}
                return 200,movement_result(db,row,True)
            line=None
            if invoice_id is not None:
                status,line=invoices.choose_line(db,invoice_id,key,resolve_key)
                if status!=200: return status,line
            mid=db.execute('INSERT INTO movements(event_id,gtin_key,delta) VALUES (?,?,1)',(event,key)).lastrowid
            if line is not None: invoices.allocate(db,mid,line)
            db.execute('INSERT INTO label_jobs(gtin_key,movement_id) VALUES (?,?)',(key,mid))
            row=db.execute('SELECT '+MOVEMENT_FIELDS+' FROM movements WHERE id=?',(mid,)).fetchone()
            return 201,{**movement_result(db,row),'source':p['source'],'balance':p['balance'],'balance_is_last_known':p['balance_is_last_known'],'elapsed_ms':p['elapsed_ms'],'scanned_gtin':code}
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'A bevételezés sikertelen. Ellenőrizd a mozgásnaplót, mielőtt újra beolvasod.'}

def undo_movement(mid):
    if type(mid) is not int or mid<=0: return 400,{'error':'Érvénytelen mozgásazonosító.'}
    try:
        with LOCK, closing(connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT '+MOVEMENT_FIELDS+' FROM movements WHERE id=?',(mid,)).fetchone()
            if not row or row[3]!=1: return 404,{'error':'A bevételezés nem található.'}
            reversal=db.execute('SELECT '+MOVEMENT_FIELDS+' FROM movements WHERE reversal_of=?',(mid,)).fetchone()
            if reversal: return 200,movement_result(db,reversal,True)
            if db.execute('SELECT 1 FROM opening_units WHERE receipt_id=?',(mid,)).fetchone(): return 409,{'error':'Nyitókészlet csak új leltárral korrigálható.'}
            if counts.protected(db,mid): return 409,{'error':'Leltári korrekcióhoz tartozó tétel. Új leltárral korrigálható.'}
            if sales.receipt_sold(db,mid): return 409,{'error':'A termék már eladva. Előbb az eladást vond vissza.'}
            new_id=db.execute('INSERT INTO movements(event_id,gtin_key,delta,reversal_of) VALUES (?,?,-1,?)',(str(uuid.uuid4()),row[2],mid)).lastrowid
            db.execute("UPDATE label_jobs SET state='cancelled',finished_at=CURRENT_TIMESTAMP WHERE movement_id=? AND state='pending'",(mid,))
            reversal=db.execute('SELECT '+MOVEMENT_FIELDS+' FROM movements WHERE id=?',(new_id,)).fetchone()
            return 201,movement_result(db,reversal)
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'A visszavonás sikertelen.'}

def sale_result(db,p,replayed=False):
    key=p['gtin_key']
    product=catalogue_product(db,key,json.loads(db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()[0]))
    return {**product,**p,'replayed':replayed}

def sell(code,event):
    if not valid_event(event) or not scan_code(code) or (code.isdigit() and len(code) in (8,12,13,14) and not valid_gtin(code)) or (code.isdigit() and len(code)<4):
        return 400,{'error':'Érvénytelen vonalkód vagy eseményazonosító.'}
    try:
        with LOCK, closing(connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            key=resolve_key(db,code)
            if db.execute('SELECT 1 FROM opening_batches WHERE event_id=?',(event,)).fetchone(): return 409,{'error':'Az eseményazonosító már használatban van.'}
            if db.execute('SELECT 1 FROM stock_counts WHERE event_id=?',(event,)).fetchone(): return 409,{'error':'Az eseményazonosító már használatban van.'}
            if db.execute('SELECT 1 FROM movements WHERE event_id=?',(event,)).fetchone(): return 409,{'error':'Az eseményazonosító már használatban van.'}
            row=db.execute('SELECT id,gtin_key FROM stock_sales WHERE event_id=?',(event,)).fetchone()
            if row:
                if row[1]!=key: return 409,{'error':'Az eseményazonosító már használatban van.'}
                return 200,sale_result(db,sales.result(db,row[0]),True)
            if not key or not db.execute('SELECT 1 FROM products WHERE gtin_key=?',(key,)).fetchone(): return 404,{'error':'Ismeretlen helyi termék. Eladáskor nincs külső keresés.'}
            status,p=sales.sell(db,key,event)
            return (status,sale_result(db,p)) if status==201 else (status,p)
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'Készletkiadás sikertelen. Ellenőrizd az eladási naplót.'}

def return_sale(sid):
    if type(sid) is not int or sid<=0: return 400,{'error':'Érvénytelen eladásazonosító.'}
    try:
        with LOCK, closing(connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            status,p=sales.return_sale(db,sid)
            return (status,sale_result(db,p,status==200)) if status in (200,201) else (status,p)
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'Eladás visszavonása sikertelen.'}

def sales_history():
    try:
        with LOCK, closing(connect()) as db:
            ids=db.execute('SELECT id FROM stock_sales ORDER BY id DESC LIMIT 100').fetchall()
            return 200,{'items':[sale_result(db,sales.result(db,r[0])) for r in ids]}
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'Eladási napló nem tölthető be.'}

def stock_valuation():
    try:
        with LOCK, closing(connect()) as db:
            p=sales.valuation(db)
            for item in p['items']:
                key=item['gtin_key']
                product=catalogue_product(db,key,json.loads(db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()[0]))
                item.update(sku=product['sku'],name=product['name_hu'] or product['title'])
            return 200,p
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'Készletérték nem számítható.'}

def count_api(path,data):
    try:
        with LOCK, closing(connect()) as db, db:
            if path=='/api/counts':
                items=[]
                for (cid,) in db.execute('SELECT id FROM stock_counts ORDER BY id DESC LIMIT 100'):
                    p=counts.result(db,cid);key=p['gtin_key']
                    product=catalogue_product(db,key,json.loads(db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()[0]))
                    items.append({**p,'sku':product['sku'],'name':product['name_hu'] or product['title']})
                return 200,{'items':items}
            db.execute('BEGIN IMMEDIATE')
            key=resolve_key(db,data.get('code'))
            row=db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()
            if not row: return 404,{'error':'Ismeretlen helyi termék.'}
            if path=='/api/counts/preview':
                p=counts.preview(db,key,data.get('counted'))
                product=catalogue_product(db,key,json.loads(row[0]))
                return 200,{**p,'sku':product['sku'],'name':product['name_hu'] or product['title']}
            event=data.get('event_id')
            if not valid_event(event): return 400,{'error':'Érvénytelen eseményazonosító.'}
            if db.execute('SELECT 1 FROM movements WHERE event_id=? UNION ALL SELECT 1 FROM stock_sales WHERE event_id=? UNION ALL SELECT 1 FROM opening_batches WHERE event_id=?',(event,event,event)).fetchone():
                return 409,{'error':'Az eseményazonosító már használatban van.'}
            return counts.commit(db,key,data.get('counted'),data.get('reason'),data.get('snapshot'),event)
    except (ValueError,TypeError) as e: return 400,{'error':str(e)}
    except (sqlite3.Error,OSError): return 500,{'error':'Leltár művelet sikertelen.'}

def opening_api(path,data):
    try:
        with LOCK, closing(connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if path=='/api/opening/preview': return 200,opening.preview(db,data.get('csv'),resolve_key)
            event=data.get('event_id')
            if not valid_event(event): return 400,{'error':'Érvénytelen eseményazonosító.'}
            if db.execute('SELECT 1 FROM movements WHERE event_id=? UNION ALL SELECT 1 FROM stock_sales WHERE event_id=? UNION ALL SELECT 1 FROM stock_counts WHERE event_id=?',(event,event,event)).fetchone():
                return 409,{'error':'Az eseményazonosító már használatban van.'}
            return opening.commit(db,data.get('csv'),data.get('fingerprint'),data.get('reason'),event,resolve_key)
    except (ValueError,TypeError,invoices.csv.Error) as e: return 400,{'error':str(e)}
    except (sqlite3.Error,OSError): return 500,{'error':'Nyitókészlet import sikertelen.'}

def sales_report(data,export=False):
    try:
        with LOCK, closing(connect()) as db:
            p=reports.report(db,data.get('start'),data.get('end'))
            return 200,reports.export(p) if export else p
    except (ValueError,TypeError,OverflowError): return 400,{'error':'Érvénytelen dátumtartomány.'}
    except (sqlite3.Error,OSError,KeyError): return 500,{'error':'Riport nem készíthető. Ellenőrizd az időzónaadatokat.'}

def export_inventory():
    try:
        with LOCK, closing(connect()) as db:
            values={p['gtin_key']:p for p in sales.valuation(db)['items']}
            rows=[]
            for key,raw in db.execute('SELECT gtin_key,payload FROM products ORDER BY gtin_key'):
                p=catalogue_product(db,key,json.loads(raw))
                rows.append({**p,**values.get(key,{'known_cost_quantity':0,'unknown_cost_quantity':0,'known_net_value_huf':'0'})})
            return 200,counts.export(rows)
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'Export sikertelen.'}

def movement_history():
    try:
        with LOCK, closing(connect()) as db:
            rows=db.execute('SELECT '+MOVEMENT_FIELDS+' FROM movements ORDER BY id DESC LIMIT 100').fetchall()
            return 200,{'items':[movement_result(db,r) for r in rows]}
    except (sqlite3.Error,OSError,ValueError): return 500,{'error':'A mozgásnapló nem tölthető be.'}

def lookup(code):
    start=time.monotonic()
    if not scan_code(code) or (code.isdigit() and len(code) in (8,12,13,14) and not valid_gtin(code)) or (code.isdigit() and len(code)<4): return 400, {'error':'Érvénytelen GTIN vagy belső cikkszám.'}
    def result(p, source, balance):
        return 200,{**p,'scanned_gtin':code,'source':source,'balance':balance,'balance_is_last_known':source=='cache','elapsed_ms':round((time.monotonic()-start)*1000)}
    # Serialize cache check and paid request, avoiding duplicate charges on simultaneous scans.
    try:
        with LOCK:
            db=connect()
            try:
                key=resolve_key(db,code)
                if key is None: return 404,{'error':'Ismeretlen belső cikkszám.'}
                row=db.execute('SELECT payload FROM products WHERE gtin_key=?',(key,)).fetchone()
                last=db.execute("SELECT value FROM settings WHERE key='balance'").fetchone()
                balance=int(last[0]) if last else None
                if row: return result(catalogue_product(db,key,json.loads(row[0])),'cache',balance)
                if not valid_gtin(code): return 404,{'error':'Ismeretlen helyi vonalkód.'}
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
                product=catalogue_product(db,key,p)
                db.commit()
                return result(product,'live',balance)
            finally: db.close()
    except (sqlite3.Error,ValueError,OSError):
        return 500,{'error':'Local cache could not be read or saved. Check database permissions before retrying.'}

def invoice_api(path,data):
    try:
        with LOCK, closing(connect()) as db, db:
            if path=='/api/invoices': return 200,{'items':invoices.list_invoices(db)}
            if path=='/api/invoices/view':
                iid=int(data.get('id',0))
                p=invoices.view(db,iid,data.get('markup','15'),int(data.get('step',1)),data.get('sale_vat'))
                return (200,p) if p else (404,{'error':'Nincs ilyen számla.'})
            if path=='/api/invoices/import':
                return invoices.import_invoice(db,data.get('supplier'),data.get('number'),data.get('issued'),data.get('csv'),resolve_key)
            if path=='/api/invoices/rematch': return invoices.rematch(db,int(data.get('id',0)),resolve_key)
            if path=='/api/invoices/link': return invoices.link(db,int(data.get('line_id',0)),data.get('code'),resolve_key,data.get('remember',False))
            if path=='/api/invoices/forget-memory': return invoices.forget_memory(db,int(data.get('line_id',0)))
            if path=='/api/invoices/price': return invoices.apply_price(db,int(data.get('line_id',0)),data.get('markup'),data.get('step'),data.get('sale_vat'))
            if path in ('/api/pricing/policy','/api/pricing/save'):
                key=None
                if data.get('code') is not None:
                    key=resolve_key(db,data.get('code'))
                    if not key or not db.execute('SELECT 1 FROM products WHERE gtin_key=?',(key,)).fetchone(): return 404,{'error':'Nincs ilyen termék.'}
                if path=='/api/pricing/policy': return 200,invoices.policy(db,key)
                return invoices.save_policy(db,key,data)
            if path=='/api/prices/history':
                key=resolve_key(db,data.get('code'))
                if not key or not db.execute('SELECT 1 FROM products WHERE gtin_key=?',(key,)).fetchone(): return 404,{'error':'Nincs ilyen termék.'}
                return 200,{'items':invoices.history(db,key)}
            return 404,{'error':'Not found'}
    except (ValueError,TypeError,OverflowError, invoices.InvalidOperation,invoices.csv.Error) as e:
        return 400,{'error':'Érvénytelen számlaadat: '+str(e)[:200]}
    except (sqlite3.Error,OSError): return 500,{'error':'A számlaművelet sikertelen.'}

def billingo_api(path,data):
    try:
        if path=='/api/billingo/status': return 200,{'configured':billingo.key_configured()}
        if path=='/api/billingo/list':
            result=billingo.list_spendings(data.get('page','1'),data.get('q',''))
            with LOCK, closing(connect()) as db:
                for item in result['items']:
                    row=db.execute('SELECT invoice_id FROM billingo_imports WHERE organization_id=? AND spending_id=?',(item['organization_id'],item['id'])).fetchone()
                    item['local_invoice_id']=row[0] if row else None
            return 200,result
        if path in ('/api/billingo/preview','/api/billingo/import'):
            p=billingo.preview(data.get('id'))
            if path=='/api/billingo/preview':
                with LOCK, closing(connect()) as db:
                    row=db.execute('SELECT invoice_id FROM billingo_imports WHERE organization_id=? AND spending_id=?',(p['organization_id'],p['id'])).fetchone()
                    p['local_invoice_id']=row[0] if row else None
                    identity=(p['organization_id'],p['partner_id']) if p.get('partner_id') else None
                    p['can_remember']=identity is not None
                    for line in p['rows']: line['memory_suggestion']=invoices.memory_suggestion(db,identity,line['name']) if line['eligible'] else None
                return 200,p
            if data.get('fingerprint')!=p['fingerprint']: return 409,{'error':'A számla megváltozott. Kérj új előnézetet.'}
            with LOCK, closing(connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                return billingo.import_local(db,p,data.get('selection'),resolve_key)
        return 404,{'error':'Not found'}
    except (ValueError,TypeError,ArithmeticError) as e: return 400,{'error':str(e)[:250]}
    except (sqlite3.Error,OSError): return 500,{'error':'Billingo művelet sikertelen.'}

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def config(self):
        # Main constructs a validated configuration before accepting requests.
        # Test servers without a configuration are restricted to loopback.
        cfg=getattr(self.server,'security',None)
        if cfg is None:
            cfg=security.Config(self.server.server_address[0],self.server.server_port,{})
        return cfg

    def end_headers(self):
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        super().end_headers()

    def log_message(self,format,*args):
        # Do not log request query strings, which contain business identifiers.
        if format=='"%s" %s %s' and len(args)==3:
            method=str(args[0]).split(' ',1)[0]
            super().log_message('%s %s',method,args[1])
        else: super().log_message(format,*args)

    def guard(self,method,path):
        cfg=self.config()
        if not cfg.request_allowed(self.headers,method,path):
            self.send_json(403,{'error':'Tiltott kérés vagy hibás Host/Origin.'});return False
        if path in ('/health','/favicon.ico') or (method=='POST' and path=='/api/session/login'): return True
        if cfg.authenticated(self.headers): return True
        if method=='GET' and path=='/':
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(security.LOGIN_PAGE.encode('utf-8'));return False
        self.send_json(401,{'error':'Bejelentkezés szükséges. Nyisd meg a StockDesket egy másik lapon, jelentkezz be, majd próbáld újra.'});return False

    def do_GET(self):
        parsed=urlsplit(self.path)
        if not self.guard('GET',parsed.path): return
        if parsed.path=='/api/session': return self.send_json(200,{'enabled':self.config().enabled})
        if parsed.path=='/':
            self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(PAGE.read_bytes()); return
        if parsed.path=='/favicon.ico':
            self.send_response(204); self.end_headers(); return
        if parsed.path=='/api/lookup':
            code=parse_qs(parsed.query).get('gtin',[''])[0].strip()
            status,data=lookup(code)
        elif parsed.path=='/api/catalogue': status,data=catalogue_search(parse_qs(parsed.query).get('q',[''])[0])
        elif parsed.path=='/api/movements': status,data=movement_history()
        elif parsed.path=='/api/sales': status,data=sales_history()
        elif parsed.path=='/api/valuation': status,data=stock_valuation()
        elif parsed.path=='/api/counts': status,data=count_api(parsed.path,{})
        elif parsed.path=='/api/reports/sales': status,data=sales_report({k:v[0] for k,v in parse_qs(parsed.query).items()})
        elif parsed.path=='/export/sales.csv':
            status,data=sales_report({k:v[0] for k,v in parse_qs(parsed.query).items()},True)
            if status!=200: return self.send_json(status,data)
            self.send_response(200);self.send_header('Content-Type','text/csv; charset=utf-8');self.send_header('Content-Disposition','attachment; filename="stockdesk-sales.csv"');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(data.encode('utf-8'));return
        elif parsed.path=='/export/inventory.csv':
            status,data=export_inventory()
            if status!=200: return self.send_json(status,data)
            self.send_response(200);self.send_header('Content-Type','text/csv; charset=utf-8');self.send_header('Content-Disposition','attachment; filename="stockdesk-inventory.csv"');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(data.encode('utf-8'));return
        elif parsed.path=='/api/labels': status,data=label_jobs()
        elif parsed.path=='/label':
            args=parse_qs(parsed.query)
            try:
                status,page=get_label(int(args['id'][0]),int(args.get('width',['50'])[0]),int(args.get('height',['30'])[0]))
            except (KeyError,ValueError,IndexError): status,page=400,'Érvénytelen címke.'
            self.send_response(status);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write((page if status==200 else markup.escape(page)).encode());return
        elif parsed.path in ('/api/invoices','/api/invoices/view','/api/prices/history','/api/pricing/policy'): status,data=invoice_api(parsed.path,{k:v[0] for k,v in parse_qs(parsed.query).items()})
        elif parsed.path in ('/api/billingo/status','/api/billingo/list','/api/billingo/preview'): status,data=billingo_api(parsed.path,{k:v[0] for k,v in parse_qs(parsed.query).items()})
        elif parsed.path=='/health': status,data=200,{'status':'ok','version':'8.2.1','mode':'catalogue-receiving-labels-invoices','provider':'EAN-DB'}
        else: status,data=404,{'error':'Not found'}
        self.send_json(status,data)

    def send_json(self,status,data,cookie=None):
        body=json.dumps(data,ensure_ascii=False).encode('utf-8')
        self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(body)))
        if cookie is not None: self.send_header('Set-Cookie',cookie)
        self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        path=urlsplit(self.path).path
        # Drain only a bounded, well-framed body before rejecting access.
        # Closing a TCP socket with unread POST data can reset the response
        # on Windows. Do not decode JSON or dispatch until guard succeeds.
        limit=2100000 if path in ('/api/invoices/import','/api/invoices/nav-preview','/api/billingo/import','/api/opening/preview','/api/opening/commit') else 4096
        lengths=self.headers.get_all('Content-Length') or []
        if self.headers.get_all('Transfer-Encoding') or len(lengths)!=1 or not re.fullmatch(r'[0-9]{1,10}',lengths[0]):
            return self.send_json(400,{'error':'Invalid request framing'})
        length=int(lengths[0])
        if length>limit: return self.send_json(413,{'error':'Request too large'})
        self.connection.settimeout(10)
        try:
            raw=self.rfile.read(length)
        except (TimeoutError,OSError):
            self.close_connection=True
            return
        if len(raw)!=length: return self.send_json(400,{'error':'Incomplete request'})
        if not self.guard('POST',path): return
        if path not in ('/api/session/login','/api/session/logout','/api/catalogue/name','/api/catalogue/create','/api/catalogue/details','/api/catalogue/alias','/api/receive','/api/undo','/api/labels/queue','/api/labels/finish','/api/invoices/import','/api/invoices/rematch','/api/invoices/link','/api/invoices/price','/api/pricing/save','/api/invoices/nav-preview','/api/billingo/import','/api/invoices/forget-memory','/api/sell','/api/sales/return','/api/counts/preview','/api/counts/commit','/api/opening/preview','/api/opening/commit'):
            return self.send_json(404,{'error':'Not found'})
        if self.headers.get_content_type()!='application/json':
            return self.send_json(415,{'error':'JSON required'})
        try:
            if not raw: raise ValueError()
            data=json.loads(raw)
            if not isinstance(data,dict): raise ValueError()
        except (ValueError,TypeError):
            return self.send_json(400,{'error':'Invalid request'})
        if path=='/api/session/login':
            cfg=self.config();status,token=cfg.login(data.get('password'))
            if status==200: return self.send_json(200,{'ok':True},cfg.cookie(token))
            return self.send_json(status,{'error':'Túl sok sikertelen próbálkozás. Próbáld később.' if status==429 else 'Sikertelen bejelentkezés.'})
        if path=='/api/session/logout':
            cfg=self.config();cfg.logout(self.headers)
            return self.send_json(200,{'ok':True},cfg.cookie())
        if path=='/api/billingo/import': status,p=billingo_api(path,data)
        elif path=='/api/invoices/nav-preview':
            try: status,p=200,nav_xml.preview(data.get('xml'))
            except ValueError as e: status,p=400,{'error':str(e)}
        elif path=='/api/catalogue/name': status,p=save_name(data.get('gtin'),data.get('name_hu'))
        elif path=='/api/catalogue/create': status,p=create_product(data.get('gtin'),data.get('name_hu'),data.get('brand',''))
        elif path=='/api/receive': status,p=receive(data.get('code'),data.get('event_id'),data.get('invoice_id'))
        elif path=='/api/undo': status,p=undo_movement(data.get('movement_id'))
        elif path in ('/api/opening/preview','/api/opening/commit'): status,p=opening_api(path,data)
        elif path in ('/api/counts/preview','/api/counts/commit'): status,p=count_api(path,data)
        elif path=='/api/sell': status,p=sell(data.get('code'),data.get('event_id'))
        elif path=='/api/sales/return': status,p=return_sale(data.get('sale_id'))
        elif path=='/api/catalogue/details': status,p=save_details(data.get('code'),data.get('brand'),data.get('model'),data.get('mpn'),data.get('category'))
        elif path=='/api/catalogue/alias': status,p=add_alias(data.get('code'),data.get('alias'))
        elif path=='/api/labels/queue': status,p=queue_label(data.get('code'),data.get('event_id'))
        elif path=='/api/labels/finish': status,p=finish_label(data.get('id'),data.get('state'))
        else: status,p=invoice_api(path,data)
        self.send_json(status,p)

if __name__=='__main__':
    load_env()

    host=os.environ.get('STOCKDESK_HOST','127.0.0.1'); port=int(os.environ.get('STOCKDESK_PORT','18787'))
    try:
        if not 1<=port<=65535: raise ValueError('Invalid port.')
        cfg=security.Config(host,port)
    except ValueError as e: raise SystemExit('StockDesk startup refused: '+str(e))
    try:
        with database_lock(os.environ.get('STOCKDESK_DB',str(DB))):
            # Initialize before advertising readiness or taking a first backup.
            with closing(connect()): pass
            server=ThreadingHTTPServer((host,port),Handler)
            server.daemon_threads=False
            server.security=cfg
            print(f'StockDesk M8.2.1: {cfg.origin} (authentication {"enabled" if cfg.enabled else "local development only"})',flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print('\nStockDesk stopped.',flush=True)
            finally:
                server.server_close()
    except RuntimeError as e: raise SystemExit(str(e))
