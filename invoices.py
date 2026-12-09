"""HUF invoice import, explicit matching, and auditable decimal pricing."""
import csv, io, json, hashlib, re, unicodedata
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from datetime import date

def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS supplier_invoices(
        id INTEGER PRIMARY KEY, supplier TEXT NOT NULL, number TEXT NOT NULL,
        issued TEXT NOT NULL, digest TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(supplier,number))""")
    db.execute("""CREATE TABLE IF NOT EXISTS supplier_lines(
        id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES supplier_invoices(id),
        position INTEGER NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK(quantity>0), net_unit TEXT NOT NULL, vat TEXT NOT NULL,
        gtin_key TEXT REFERENCES products(gtin_key), match_method TEXT,
        UNIQUE(invoice_id,position))""")
    db.execute("""CREATE TABLE IF NOT EXISTS price_history(
        id INTEGER PRIMARY KEY, gtin_key TEXT NOT NULL REFERENCES products(gtin_key),
        line_id INTEGER NOT NULL UNIQUE REFERENCES supplier_lines(id),
        net_unit TEXT NOT NULL, vat TEXT NOT NULL, markup TEXT NOT NULL,
        round_step INTEGER NOT NULL, gross_huf INTEGER NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    db.execute('CREATE INDEX IF NOT EXISTS price_product ON price_history(gtin_key,id)')
    db.execute("""CREATE TABLE IF NOT EXISTS receipt_allocations(
        movement_id INTEGER PRIMARY KEY REFERENCES movements(id),
        line_id INTEGER NOT NULL REFERENCES supplier_lines(id),
        net_unit TEXT NOT NULL, vat TEXT NOT NULL, approved_gross_huf INTEGER)""")
    db.execute('CREATE INDEX IF NOT EXISTS allocation_line ON receipt_allocations(line_id)')
    db.execute("""CREATE TABLE IF NOT EXISTS invoice_supplier_identity(
        invoice_id INTEGER PRIMARY KEY REFERENCES supplier_invoices(id),
        organization_id INTEGER NOT NULL, partner_id INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS supplier_product_memory(
        organization_id INTEGER NOT NULL, partner_id INTEGER NOT NULL,
        description TEXT NOT NULL, gtin_key TEXT NOT NULL REFERENCES products(gtin_key),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(organization_id,partner_id,description))""")
    db.execute("""CREATE TABLE IF NOT EXISTS billingo_imports(
        organization_id INTEGER NOT NULL, spending_id INTEGER NOT NULL,
        invoice_id INTEGER NOT NULL UNIQUE REFERENCES supplier_invoices(id),
        fingerprint TEXT NOT NULL, selection_digest TEXT NOT NULL,
        PRIMARY KEY(organization_id,spending_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS pricing_policies(
        scope TEXT PRIMARY KEY, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
        markup TEXT NOT NULL, round_step INTEGER NOT NULL, sale_vat TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS price_metadata(
        line_id INTEGER PRIMARY KEY REFERENCES price_history(line_id),
        sale_vat TEXT NOT NULL, source TEXT NOT NULL CHECK(source IN ('manual','automatic')))""")

DEFAULT_POLICY={'enabled':False,'markup':'15','round_step':1,'sale_vat_percent':'27'}

def policy(db,key=None):
    if key is not None:
        row=db.execute('SELECT enabled,markup,round_step,sale_vat FROM pricing_policies WHERE scope=?',('product:'+key,)).fetchone()
        if row: return {'enabled':bool(row[0]),'markup':row[1],'round_step':row[2],'sale_vat_percent':row[3],'scope':'product'}
    row=db.execute("SELECT enabled,markup,round_step,sale_vat FROM pricing_policies WHERE scope='global'").fetchone()
    p={'enabled':bool(row[0]),'markup':row[1],'round_step':row[2],'sale_vat_percent':row[3]} if row else dict(DEFAULT_POLICY)
    return {**p,'scope':'global'}

def save_policy(db,key,data):
    if data.get('reset') is True:
        if key is None: raise ValueError('Csak termékszintű szabály törölhető.')
        db.execute('DELETE FROM pricing_policies WHERE scope=?',('product:'+key,))
        return 200,policy(db,key)
    enabled=data.get('enabled');step=data.get('round_step')
    if type(enabled) is not bool: raise ValueError('Érvénytelen automatikus árazási állapot.')
    markup=canonical(decimal_value(data.get('markup'),1000,2))
    vat=canonical(decimal_value(data.get('sale_vat_percent'),100,2))
    calculate('0',vat,markup,step)
    scope='global' if key is None else 'product:'+key
    db.execute('INSERT INTO pricing_policies VALUES (?,?,?,?,?) ON CONFLICT(scope) DO UPDATE SET enabled=excluded.enabled,markup=excluded.markup,round_step=excluded.round_step,sale_vat=excluded.sale_vat',(scope,int(enabled),markup,step,vat))
    return 200,policy(db,key)

def auto_price(db,key,lid):
    rule=policy(db,key)
    if not rule['enabled']: return None
    # Never automatically replace an approval for a more recent invoice date.
    issued=db.execute('SELECT i.issued FROM supplier_lines l JOIN supplier_invoices i ON i.id=l.invoice_id WHERE l.id=?',(lid,)).fetchone()[0]
    latest=db.execute('SELECT MAX(i.issued) FROM price_history h JOIN supplier_lines l ON l.id=h.line_id JOIN supplier_invoices i ON i.id=l.invoice_id WHERE h.gtin_key=?',(key,)).fetchone()[0]
    if latest and issued<latest: return None
    status,p=apply_price(db,lid,rule['markup'],rule['round_step'],rule['sale_vat_percent'],source='automatic')
    if status not in (200,201): raise ValueError('Automatikus árazás sikertelen.')
    return p['gross_huf']


def description_key(name):
    # Preserve case, punctuation, digits and variant identifiers.
    return ' '.join(unicodedata.normalize('NFC',name).split())

def supplier_identity(db,iid):
    return db.execute('SELECT organization_id,partner_id FROM invoice_supplier_identity WHERE invoice_id=?',(iid,)).fetchone()

def memory_suggestion(db,identity,name):
    if not identity: return None
    row=db.execute("""SELECT m.gtin_key,p.id,x.payload,n.name_hu
        FROM supplier_product_memory m JOIN product_ids p ON p.gtin_key=m.gtin_key
        JOIN products x ON x.gtin_key=m.gtin_key LEFT JOIN local_names n ON n.gtin_key=m.gtin_key
        WHERE m.organization_id=? AND m.partner_id=? AND m.description=?""",(*identity,description_key(name))).fetchone()
    if not row: return None
    return {'sku':f'SD-{row[1]:06d}','name':row[3] or json.loads(row[2]).get('title') or row[0]}

def check_memory(db,identity,name,key):
    if not identity: return 409,{'error':'Ehhez a számlához nincs igazolt Billingo szállítóazonosító.'}
    existing=db.execute('SELECT gtin_key FROM supplier_product_memory WHERE organization_id=? AND partner_id=? AND description=?',(*identity,description_key(name))).fetchone()
    if existing and existing[0]!=key: return 409,{'error':'Ehhez a szállítói megnevezéshez más termék van mentve. Töröld a régi párosítást, vagy mentsd csak ezt a számlasort.'}
    return 200,{}

def remember_product(db,identity,name,key):
    db.execute('INSERT OR IGNORE INTO supplier_product_memory(organization_id,partner_id,description,gtin_key) VALUES (?,?,?,?)',(*identity,description_key(name),key))

def forget_memory(db,lid):
    row=db.execute('SELECT invoice_id,name FROM supplier_lines WHERE id=?',(lid,)).fetchone()
    if not row: return 404,{'error':'Nincs ilyen számlasor.'}
    identity=supplier_identity(db,row[0])
    if not identity: return 409,{'error':'Nincs igazolt szállítóazonosító.'}
    db.execute('DELETE FROM supplier_product_memory WHERE organization_id=? AND partner_id=? AND description=?',(*identity,description_key(row[1])))
    return 200,view(db,row[0])

def received_count(db,lid):
    return db.execute("""SELECT COUNT(*) FROM receipt_allocations a
        WHERE a.line_id=? AND NOT EXISTS
        (SELECT 1 FROM movements m WHERE m.reversal_of=a.movement_id)""",(lid,)).fetchone()[0]

def allocation(db,mid):
    row=db.execute("""SELECT a.line_id,l.invoice_id,i.supplier,i.number,l.position,a.net_unit,a.vat,a.approved_gross_huf
        FROM receipt_allocations a JOIN supplier_lines l ON l.id=a.line_id
        JOIN supplier_invoices i ON i.id=l.invoice_id WHERE a.movement_id=?""",(mid,)).fetchone()
    if not row: return None
    p=dict(zip(('line_id','invoice_id','supplier','invoice_number','position','net_unit_huf','vat_percent','approved_gross_huf'),row))
    p['received']=received_count(db,p['line_id'])
    p['expected']=db.execute('SELECT quantity FROM supplier_lines WHERE id=?',(p['line_id'],)).fetchone()[0]
    p['remaining']=p['expected']-p['received']
    return p

def choose_line(db,iid,key,resolve):
    if not db.execute('SELECT 1 FROM supplier_invoices WHERE id=?',(iid,)).fetchone():
        return 404,{'error':'A kiválasztott számla nem található.'}
    # Reconsider unmatched rows only. Newly discovered products can be linked
    # by exact barcode/alias or unique MPN. Never change an existing match.
    for lid,code in db.execute('SELECT id,code FROM supplier_lines WHERE invoice_id=? AND gtin_key IS NULL ORDER BY position',(iid,)).fetchall():
        candidate,method=match_line(db,code,resolve)
        if candidate==key:
            db.execute('UPDATE supplier_lines SET gtin_key=?,match_method=? WHERE id=?',(key,method,lid))
    rows=db.execute('SELECT id,quantity,net_unit,vat FROM supplier_lines WHERE invoice_id=? AND gtin_key=? ORDER BY position',(iid,key)).fetchall()
    if not rows: return 409,{'error':'A termék nincs ehhez a számlához párosítva. Ellenőrizd a számlasorokat.'}
    for lid,qty,net,vat in rows:
        if received_count(db,lid)<qty:
            price=db.execute('SELECT gross_huf FROM price_history WHERE line_id=?',(lid,)).fetchone()
            gross=price[0] if price else auto_price(db,key,lid)
            return 200,(lid,net,vat,gross)
    return 409,{'error':'A számlán szereplő teljes mennyiség már beérkezett. Nincs új készletmozgás.'}

def allocate(db,mid,line):
    db.execute('INSERT INTO receipt_allocations(movement_id,line_id,net_unit,vat,approved_gross_huf) VALUES (?,?,?,?,?)',(mid,*line))


def decimal_value(value, maximum, scale=4):
    if not isinstance(value,(str,int)) or isinstance(value,bool): raise ValueError('Érvénytelen szám.')
    s=str(value).strip().replace(',','.')
    if not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,'+str(scale)+r'})?',s):
        raise ValueError('Érvénytelen számformátum: '+s[:30])
    d=Decimal(s)
    if not 0<=d<=Decimal(maximum): raise ValueError('A szám kívül esik a megengedett tartományon.')
    return d

def canonical(d):
    return format(d.normalize(),'f') if d else '0'

def calculate(net,vat,markup,step):
    net=decimal_value(net,1000000000);vat=decimal_value(vat,100,2);markup=decimal_value(markup,1000,2)
    if type(step) is not int or step not in (1,5,10,50,100,500,1000): raise ValueError('Érvénytelen kerekítési lépés.')
    gross=net*(1+vat/100)*(1+markup/100)
    return int((gross/step).to_integral_value(rounding=ROUND_CEILING)*step)

def parse_csv(raw):
    if not isinstance(raw,str) or len(raw)>500000: raise ValueError('Érvénytelen vagy túl nagy CSV.')
    reader=csv.DictReader(io.StringIO(raw.lstrip('\ufeff')),delimiter=';',strict=True)
    expected=['code','name','quantity','net_unit_huf','vat_percent']
    if reader.fieldnames!=expected: raise ValueError('CSV fejléc: '+';'.join(expected))
    lines=[]
    for row in reader:
        if len(lines)>=1000: raise ValueError('Legfeljebb 1000 számlasor importálható.')
        if None in row or any(v is None for v in row.values()): raise ValueError('Hiányos vagy hibás CSV sor.')
        code=row['code'].strip();name=row['name'].strip();q=row['quantity'].strip()
        if len(code)>150 or not 1<=len(name)<=300 or not re.fullmatch(r'[0-9]{1,7}',q) or not 1<=int(q)<=1000000:
            raise ValueError('Hibás cikkszám, név vagy mennyiség.')
        lines.append((code,name,int(q),canonical(decimal_value(row['net_unit_huf'],1000000000)),canonical(decimal_value(row['vat_percent'],100,2))))
    if not lines: raise ValueError('A számlán nincs termék.')
    return lines

def match_line(db,code,resolve):
    if not code: return None,None
    key=resolve(db,code)
    if key and db.execute('SELECT 1 FROM products WHERE gtin_key=?',(key,)).fetchone():
        return key,'code'
    # Exact MPN only, unique across the local catalogue. No fuzzy guessing.
    matches=db.execute("SELECT gtin_key FROM product_details WHERE mpn<>'' AND mpn=? COLLATE NOCASE",(code,)).fetchall()
    return (matches[0][0],'mpn') if len(matches)==1 else (None,None)

def view(db,iid,markup='15',step=1,sale_vat=None):
    header=db.execute('SELECT id,supplier,number,issued FROM supplier_invoices WHERE id=?',(iid,)).fetchone()
    if not header: return None
    data=dict(zip(('id','supplier','number','issued'),header));data['lines']=[]
    for row in db.execute("""SELECT l.id,l.position,l.code,l.name,l.quantity,l.net_unit,l.vat,l.gtin_key,l.match_method,p.id,h.gross_huf,h.markup,h.round_step
        FROM supplier_lines l LEFT JOIN product_ids p ON p.gtin_key=l.gtin_key
        LEFT JOIN price_history h ON h.line_id=l.id WHERE l.invoice_id=? ORDER BY l.position""",(iid,)):
        lid,pos,code,name,qty,net,vat,key,method,pid,applied,applied_markup,applied_step=row
        rule=policy(db,key)
        meta=db.execute('SELECT sale_vat,source FROM price_metadata WHERE line_id=?',(lid,)).fetchone()
        data['lines'].append(dict(id=lid,position=pos,code=code,name=name,quantity=qty,net_unit_huf=net,vat_percent=vat,sku=f'SD-{pid:06d}' if pid else None,match_method=method,suggested_gross_huf=calculate(net,vat if sale_vat is None else sale_vat,markup,step),applied_gross_huf=applied,applied_markup=applied_markup,applied_round_step=applied_step,applied_sale_vat_percent=meta[0] if meta else vat if applied is not None else None,price_source=meta[1] if meta else 'manual' if applied is not None else None,policy=rule,policy_gross_huf=calculate(net,rule['sale_vat_percent'],rule['markup'],rule['round_step'])))
    identity=supplier_identity(db,iid)
    data['can_remember']=identity is not None
    for l in data['lines']:
        l['memory_suggestion']=memory_suggestion(db,identity,l['name'])
        l['received']=received_count(db,l['id']);l['remaining']=l['quantity']-l['received']
    data['expected']=sum(l['quantity'] for l in data['lines'])
    data['received']=sum(l['received'] for l in data['lines'])
    data['remaining']=data['expected']-data['received']
    data['matched']=sum(bool(l['sku']) for l in data['lines'])
    data['net_total_huf']=canonical(sum(Decimal(l['net_unit_huf'])*l['quantity'] for l in data['lines']))
    return data

def import_invoice(db,supplier,number,issued,raw,resolve):
    if any(not isinstance(x,str) or not 1<=len(x.strip())<=150 for x in (supplier,number,issued)):
        raise ValueError('Szállító, számlaszám és dátum szükséges.')
    supplier,number,issued=(x.strip() for x in (supplier,number,issued))
    issued=date.fromisoformat(issued).isoformat()
    lines=parse_csv(raw)
    digest=hashlib.sha256(json.dumps([issued,lines],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    existing=db.execute('SELECT id,digest FROM supplier_invoices WHERE supplier=? AND number=?',(supplier,number)).fetchone()
    if existing:
        if existing[1]!=digest: return 409,{'error':'A számlaszám már létezik eltérő tartalommal.'}
        return 200,view(db,existing[0])
    iid=db.execute('INSERT INTO supplier_invoices(supplier,number,issued,digest) VALUES (?,?,?,?)',(supplier,number,issued,digest)).lastrowid
    for pos,(code,name,qty,net,vat) in enumerate(lines,1):
        key,method=match_line(db,code,resolve)
        db.execute('INSERT INTO supplier_lines(invoice_id,position,code,name,quantity,net_unit,vat,gtin_key,match_method) VALUES (?,?,?,?,?,?,?,?,?)',(iid,pos,code,name,qty,net,vat,key,method))
    return 201,view(db,iid)

def rematch(db,iid,resolve):
    if not db.execute('SELECT 1 FROM supplier_invoices WHERE id=?',(iid,)).fetchone(): return 404,{'error':'Nincs ilyen számla.'}
    for lid,code in db.execute('SELECT id,code FROM supplier_lines WHERE invoice_id=? AND gtin_key IS NULL',(iid,)).fetchall():
        key,method=match_line(db,code,resolve)
        if key: db.execute('UPDATE supplier_lines SET gtin_key=?,match_method=? WHERE id=?',(key,method,lid))
    return 200,view(db,iid)

def link(db,lid,code,resolve,remember=False):
    if type(remember) is not bool: raise ValueError('Érvénytelen megjegyzési beállítás.')
    row=db.execute('SELECT invoice_id,name FROM supplier_lines WHERE id=?',(lid,)).fetchone()
    if not row: return 404,{'error':'Nincs ilyen számlasor.'}
    if db.execute('SELECT 1 FROM price_history WHERE line_id=?',(lid,)).fetchone() or db.execute('SELECT 1 FROM receipt_allocations WHERE line_id=?',(lid,)).fetchone(): return 409,{'error':'Az árazott vagy már bevételezett sor nem kapcsolható át.'}
    key=resolve(db,code)
    if not key or not db.execute('SELECT 1 FROM products WHERE gtin_key=?',(key,)).fetchone(): return 404,{'error':'A helyi termék nem található.'}
    if remember:
        identity=supplier_identity(db,row[0])
        status,error=check_memory(db,identity,row[1],key)
        if status!=200: return status,error
        remember_product(db,identity,row[1],key)
    db.execute("UPDATE supplier_lines SET gtin_key=?,match_method='manual' WHERE id=?",(key,lid))
    return 200,view(db,row[0])

def apply_price(db,lid,markup,step,sale_vat=None,source='manual'):
    markup=canonical(decimal_value(markup,1000,2))
    row=db.execute('SELECT gtin_key,net_unit,vat FROM supplier_lines WHERE id=?',(lid,)).fetchone()
    if not row: return 404,{'error':'Nincs ilyen számlasor.'}
    key,net,vat=row
    if not key: return 409,{'error':'Először rendelj terméket a számlasorhoz.'}
    output_vat=canonical(decimal_value(vat if sale_vat is None else sale_vat,100,2))
    gross=calculate(net,output_vat,markup,step)
    existing=db.execute('SELECT markup,round_step,gross_huf FROM price_history WHERE line_id=?',(lid,)).fetchone()
    if existing:
        meta=db.execute('SELECT sale_vat FROM price_metadata WHERE line_id=?',(lid,)).fetchone()
        if existing!=(markup,step,gross) or (meta[0] if meta else vat)!=output_vat: return 409,{'error':'Ez a számlasor már más szabállyal lett árazva.'}
        return 200,{'gross_huf':gross,'replayed':True}
    db.execute('INSERT INTO price_history(gtin_key,line_id,net_unit,vat,markup,round_step,gross_huf) VALUES (?,?,?,?,?,?,?)',(key,lid,net,vat,markup,step,gross))
    db.execute('INSERT INTO price_metadata VALUES (?,?,?)',(lid,output_vat,source))
    return 201,{'gross_huf':gross,'replayed':False}

def current_price(db,key):
    row=db.execute('SELECT net_unit,vat,gross_huf,markup,round_step,line_id FROM price_history WHERE gtin_key=? ORDER BY id DESC LIMIT 1',(key,)).fetchone()
    if not row: return None
    p=dict(zip(('net_unit_huf','vat_percent','gross_huf','markup','round_step','line_id'),row))
    meta=db.execute('SELECT sale_vat,source FROM price_metadata WHERE line_id=?',(p['line_id'],)).fetchone()
    return {**p,'sale_vat_percent':meta[0] if meta else p['vat_percent'],'source':meta[1] if meta else 'manual'}

def list_invoices(db):
    result=[]
    for iid,supplier,number,issued in db.execute('SELECT id,supplier,number,issued FROM supplier_invoices ORDER BY id DESC LIMIT 100'):
        rows=db.execute('SELECT id,quantity FROM supplier_lines WHERE invoice_id=?',(iid,)).fetchall()
        expected=sum(q for _,q in rows);received=sum(received_count(db,lid) for lid,_ in rows)
        result.append(dict(id=iid,supplier=supplier,number=number,issued=issued,expected=expected,received=received,remaining=expected-received))
    return result

def history(db,key):
    return [dict(zip(('id','net_unit_huf','vat_percent','gross_huf','markup','round_step','line_id','created_at','sale_vat_percent','source'),r)) for r in db.execute("""SELECT h.id,h.net_unit,h.vat,h.gross_huf,h.markup,h.round_step,h.line_id,h.created_at,COALESCE(m.sale_vat,h.vat),COALESCE(m.source,'manual')
        FROM price_history h LEFT JOIN price_metadata m ON m.line_id=h.line_id WHERE h.gtin_key=? ORDER BY h.id DESC LIMIT 100""",(key,))]
