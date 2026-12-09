"""Atomic opening-stock migration for existing local catalogue products."""
import csv,io,json,hashlib,re,uuid
from decimal import Decimal
import invoices

def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS opening_batches(
        id INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT NOT NULL UNIQUE,
        fingerprint TEXT NOT NULL,reason TEXT NOT NULL,units INTEGER NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TABLE IF NOT EXISTS opening_units(
        receipt_id INTEGER PRIMARY KEY REFERENCES movements(id),
        batch_id INTEGER NOT NULL REFERENCES opening_batches(id),
        net_unit TEXT)""")

def parse(raw):
    if not isinstance(raw,str) or not 1<=len(raw)<=500000: raise ValueError('Érvénytelen CSV.')
    reader=csv.DictReader(io.StringIO(raw.lstrip('\ufeff')),delimiter=';',strict=True)
    if reader.fieldnames!=['code','quantity','net_unit_huf']: raise ValueError('CSV fejléc: code;quantity;net_unit_huf')
    rows=[];units=0
    for r in reader:
        if None in r or any(v is None for v in r.values()): raise ValueError('Hiányos CSV sor.')
        code=r['code'].strip();q=r['quantity'].strip()
        if not code or len(code)>80 or not re.fullmatch(r'[0-9]{1,5}',q) or not 1<=int(q)<=10000:
            raise ValueError('Érvénytelen vonalkód vagy mennyiség.')
        cost=r['net_unit_huf'].strip()
        cost=invoices.canonical(invoices.decimal_value(cost,1000000000)) if cost else None
        units+=int(q)
        if units>10000 or len(rows)>=1000: raise ValueError('Egy import legfeljebb 10000 db és 1000 sor lehet.')
        rows.append((code,int(q),cost))
    if not rows: raise ValueError('Nincs importálható sor.')
    return rows

def preview(db,raw,resolve):
    rows=[];keys=set();seen=set()
    for code,qty,cost in parse(raw):
        key=resolve(db,code)
        row=db.execute('SELECT p.id,x.payload,n.name_hu FROM product_ids p JOIN products x ON x.gtin_key=p.gtin_key LEFT JOIN local_names n ON n.gtin_key=p.gtin_key WHERE p.gtin_key=?',(key,)).fetchone()
        if not row: raise ValueError('Ismeretlen helyi termék: '+code)
        # Multiple cost lots per product are allowed, in CSV order.
        if (key,cost) in seen: raise ValueError('Ismételt termék és egységár; vond össze a sorokat: '+code)
        seen.add((key,cost));keys.add(key)
        rows.append(dict(key=key,sku=f'SD-{row[0]:06d}',name=row[2] or json.loads(row[1]).get('title'),quantity=qty,net_unit_huf=cost))
    for key in keys:
        if db.execute('SELECT 1 FROM movements WHERE gtin_key=? UNION ALL SELECT 1 FROM stock_counts WHERE gtin_key=?',(key,key)).fetchone():
            raise ValueError('A terméknek már van készlettörténete. Nyitókészlet nem importálható: '+next(r['sku'] for r in rows if r['key']==key))
    fingerprint=digest(raw)
    return dict(rows=rows,fingerprint=fingerprint,units=sum(r['quantity'] for r in rows),unknown_cost_quantity=sum(r['quantity'] for r in rows if r['net_unit_huf'] is None),known_net_value_huf=invoices.canonical(sum((Decimal(r['net_unit_huf'])*r['quantity'] for r in rows if r['net_unit_huf'] is not None),Decimal(0))))

def digest(raw):
    return hashlib.sha256(json.dumps(parse(raw),ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def commit(db,raw,fingerprint,reason,event,resolve):
    if not isinstance(reason,str) or not 1<=len(reason.strip())<=300: raise ValueError('Indoklás szükséges.')
    reason=reason.strip()
    if digest(raw)!=fingerprint: return 409,{'error':'A CSV megváltozott. Kérj új előnézetet.'}
    existing=db.execute('SELECT id,fingerprint,reason,units FROM opening_batches WHERE event_id=?',(event,)).fetchone()
    if existing:
        if existing[1:3]!=(fingerprint,reason): return 409,{'error':'Az eseményazonosító már használatban van.'}
        return 200,{'id':existing[0],'units':existing[3],'replayed':True}
    p=preview(db,raw,resolve)
    bid=db.execute('INSERT INTO opening_batches(event_id,fingerprint,reason,units) VALUES (?,?,?,?)',(event,fingerprint,reason,p['units'])).lastrowid
    for r in p['rows']:
        for _ in range(r['quantity']):
            mid=db.execute('INSERT INTO movements(event_id,gtin_key,delta) VALUES (?,?,1)',(str(uuid.uuid4()),r['key'])).lastrowid
            db.execute('INSERT INTO opening_units VALUES (?,?,?)',(mid,bid,r['net_unit_huf']))
    return 201,{'id':bid,'units':p['units'],'replayed':False}
