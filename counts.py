"""Per-product physical count reconciliation. Explicit preview and commit, no fiscal sales."""
import hashlib,json,csv,io

def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS stock_counts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT NOT NULL UNIQUE,
        gtin_key TEXT NOT NULL REFERENCES products(gtin_key),expected INTEGER NOT NULL,
        counted INTEGER NOT NULL,reason TEXT NOT NULL,snapshot TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TABLE IF NOT EXISTS count_units(
        count_id INTEGER NOT NULL REFERENCES stock_counts(id),
        receipt_id INTEGER NOT NULL UNIQUE REFERENCES movements(id),
        delta INTEGER NOT NULL CHECK(delta IN (-1,1)),
        PRIMARY KEY(count_id,receipt_id))""")
    # A gained unit may later be lost during another count. Separate gains and losses.
    db.execute("""CREATE TABLE IF NOT EXISTS count_losses(
        receipt_id INTEGER PRIMARY KEY REFERENCES movements(id),
        count_id INTEGER NOT NULL REFERENCES stock_counts(id))""")

def available(db,key):
    from sales import available_sql
    return [r[0] for r in db.execute('SELECT m.id '+available_sql()+' AND m.gtin_key=? ORDER BY m.id',(key,))]

def preview(db,key,counted):
    if type(counted) is not int or not 0<=counted<=100000: raise ValueError('Érvénytelen leltári mennyiség.')
    ids=available(db,key)
    if abs(counted-len(ids))>1000: raise ValueError('Egy leltári korrekció legfeljebb 1000 db lehet.')
    # Include ledger activity, not just quantity, to reject a sale and replacement
    # or sale and return that occurred after the count.
    revision=db.execute("""SELECT
        (SELECT COALESCE(MAX(id),0) FROM movements WHERE gtin_key=?),
        (SELECT COALESCE(MAX(id),0) FROM stock_sales WHERE gtin_key=?),
        (SELECT COUNT(*) FROM sale_returns r JOIN stock_sales s ON s.id=r.sale_id WHERE s.gtin_key=?),
        (SELECT COALESCE(MAX(id),0) FROM stock_counts WHERE gtin_key=?)""",(key,key,key,key)).fetchone()
    snapshot=hashlib.sha256(json.dumps([key,ids,revision],separators=(',',':')).encode()).hexdigest()
    return {'expected':len(ids),'counted':counted,'difference':counted-len(ids),'snapshot':snapshot}

def result(db,cid):
    row=db.execute('SELECT id,event_id,gtin_key,expected,counted,reason,snapshot,created_at FROM stock_counts WHERE id=?',(cid,)).fetchone()
    if not row: return None
    p=dict(zip(('count_id','event_id','gtin_key','expected','counted','reason','snapshot','created_at'),row))
    p['difference']=p['counted']-p['expected']
    return p

def commit(db,key,counted,reason,snapshot,event):
    if type(counted) is not int or not 0<=counted<=100000 or not isinstance(reason,str) or not 1<=len(reason.strip())<=300 or not isinstance(snapshot,str):
        raise ValueError('Érvénytelen leltáradat vagy hiányzó indoklás.')
    reason=reason.strip()
    prior=db.execute('SELECT id FROM stock_counts WHERE event_id=?',(event,)).fetchone()
    if prior:
        p=result(db,prior[0])
        if (p['gtin_key'],p['counted'],p['reason'],p['snapshot'])!=(key,counted,reason,snapshot):
            return 409,{'error':'Az eseményazonosító már használatban van.'}
        return 200,{**p,'replayed':True}
    p=preview(db,key,counted)
    if snapshot!=p['snapshot']: return 409,{'error':'A készlet megváltozott. Számold újra és kérj új előnézetet.'}
    cid=db.execute('INSERT INTO stock_counts(event_id,gtin_key,expected,counted,reason,snapshot) VALUES (?,?,?,?,?,?)',(event,key,p['expected'],counted,reason,snapshot)).lastrowid
    if p['difference']>0:
        import uuid
        for _ in range(p['difference']):
            mid=db.execute('INSERT INTO movements(event_id,gtin_key,delta) VALUES (?,?,1)',(str(uuid.uuid4()),key)).lastrowid
            db.execute('INSERT INTO count_units VALUES (?,?,1)',(cid,mid))
    elif p['difference']<0:
        for mid in available(db,key)[: -p['difference']]:
            db.execute('INSERT INTO count_losses VALUES (?,?)',(mid,cid))
            db.execute("UPDATE label_jobs SET state='cancelled',finished_at=CURRENT_TIMESTAMP WHERE movement_id=? AND state='pending'",(mid,))
    return 201,{**result(db,cid),'replayed':False}

def lost_quantity(db,key):
    return db.execute('SELECT COUNT(*) FROM count_losses l JOIN movements m ON m.id=l.receipt_id WHERE m.gtin_key=?',(key,)).fetchone()[0]

def protected(db,mid):
    return bool(db.execute('SELECT 1 FROM count_units WHERE receipt_id=? UNION ALL SELECT 1 FROM count_losses WHERE receipt_id=?',(mid,mid)).fetchone())

def csv_safe(value):
    # Prevent spreadsheet formula evaluation in user/provider text.
    if value is None: return ''
    s=str(value)
    return "'"+s if s.lstrip().startswith(('=','+','-','@')) or s.startswith(('\t','\r','\n')) else s

def export(rows):
    out=io.StringIO(newline='')
    w=csv.writer(out,delimiter=';',lineterminator='\r\n')
    w.writerow(['sku','barcode','name_hu','brand','model','mpn','quantity','known_cost_quantity','unknown_cost_quantity','known_net_value_huf','sale_gross_huf'])
    for p in rows:
        w.writerow([csv_safe(p.get(k)) for k in ('sku','barcode','name_hu','brand','model','mpn')]+[p[k] for k in ('quantity','known_cost_quantity','unknown_cost_quantity','known_net_value_huf')]+[p['price']['gross_huf'] if p.get('price') else ''])
    return '\ufeff'+out.getvalue()
