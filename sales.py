"""Append-only stock-out ledger. One active sale per receipt, FIFO by receipt ID."""
from decimal import Decimal
import invoices

def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS stock_sales(
        id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE,
        receipt_id INTEGER NOT NULL REFERENCES movements(id), gtin_key TEXT NOT NULL REFERENCES products(gtin_key),
        net_cost TEXT, gross_huf INTEGER, sale_vat TEXT, price_line_id INTEGER REFERENCES supplier_lines(id),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TABLE IF NOT EXISTS sale_returns(
        sale_id INTEGER PRIMARY KEY REFERENCES stock_sales(id),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    db.execute('CREATE INDEX IF NOT EXISTS sale_receipt ON stock_sales(receipt_id)')
    db.execute('CREATE INDEX IF NOT EXISTS sale_product ON stock_sales(gtin_key)')
    db.execute('CREATE TABLE IF NOT EXISTS active_sales (receipt_id INTEGER PRIMARY KEY REFERENCES movements(id), sale_id INTEGER NOT NULL UNIQUE REFERENCES stock_sales(id))')

def quantity_sold(db,key):
    return db.execute('SELECT COUNT(*) FROM active_sales a JOIN stock_sales s ON s.id=a.sale_id WHERE s.gtin_key=?',(key,)).fetchone()[0]

def receipt_sold(db,mid):
    return bool(db.execute('SELECT 1 FROM active_sales WHERE receipt_id=?',(mid,)).fetchone())

def available_sql():
    return """FROM movements m LEFT JOIN receipt_allocations a ON a.movement_id=m.id LEFT JOIN opening_units o ON o.receipt_id=m.id
        WHERE m.delta=1 AND NOT EXISTS(SELECT 1 FROM movements r WHERE r.reversal_of=m.id)
        AND NOT EXISTS(SELECT 1 FROM active_sales s WHERE s.receipt_id=m.id)
        AND NOT EXISTS(SELECT 1 FROM count_losses l WHERE l.receipt_id=m.id)"""

def next_receipt(db,key):
    return db.execute('SELECT m.id,COALESCE(a.net_unit,o.net_unit) '+available_sql()+' AND m.gtin_key=? ORDER BY m.id LIMIT 1',(key,)).fetchone()

def sell(db,key,event):
    receipt=next_receipt(db,key)
    if not receipt: return 409,{'error':'Nincs eladható készlet.'}
    mid,cost=receipt
    price=invoices.current_price(db,key)
    sid=db.execute('INSERT INTO stock_sales(event_id,receipt_id,gtin_key,net_cost,gross_huf,sale_vat,price_line_id) VALUES (?,?,?,?,?,?,?)',
        (event,mid,key,cost,price['gross_huf'] if price else None,price['sale_vat_percent'] if price else None,price['line_id'] if price else None)).lastrowid
    db.execute('INSERT INTO active_sales VALUES (?,?)',(mid,sid))
    return 201,result(db,sid)

def result(db,sid):
    row=db.execute("""SELECT s.id,s.event_id,s.receipt_id,s.gtin_key,s.net_cost,s.gross_huf,s.sale_vat,s.price_line_id,s.created_at,r.created_at
        FROM stock_sales s LEFT JOIN sale_returns r ON r.sale_id=s.id WHERE s.id=?""",(sid,)).fetchone()
    if not row: return None
    p=dict(zip(('sale_id','event_id','receipt_id','gtin_key','net_cost_huf','sale_gross_huf','sale_vat_percent','price_line_id','sold_at','returned_at'),row))
    p['returned']=p['returned_at'] is not None
    p['purchase_allocation']=invoices.allocation(db,p['receipt_id'])
    return p

def return_sale(db,sid):
    p=result(db,sid)
    if not p: return 404,{'error':'Az eladás nem található.'}
    if p['returned']: return 200,p
    # Return the exact receipt unit, not a new uncosted receipt.
    db.execute('INSERT INTO sale_returns(sale_id) VALUES (?)',(sid,))
    db.execute('DELETE FROM active_sales WHERE sale_id=?',(sid,))
    return 201,result(db,sid)

def valuation(db):
    by_key={}
    for key,cost in db.execute('SELECT m.gtin_key,COALESCE(a.net_unit,o.net_unit) '+available_sql()+' ORDER BY m.gtin_key,m.id'):
        p=by_key.setdefault(key,{'quantity':0,'known_cost_quantity':0,'unknown_cost_quantity':0,'known_net_value':Decimal(0)})
        p['quantity']+=1
        if cost is None: p['unknown_cost_quantity']+=1
        else:
            p['known_cost_quantity']+=1;p['known_net_value']+=Decimal(cost)
    rows=[]
    for key,p in by_key.items():
        rows.append({'gtin_key':key,**p,'known_net_value_huf':invoices.canonical(p['known_net_value'])})
        del rows[-1]['known_net_value']
    return {'quantity':sum(r['quantity'] for r in rows),'known_cost_quantity':sum(r['known_cost_quantity'] for r in rows),
        'unknown_cost_quantity':sum(r['unknown_cost_quantity'] for r in rows),
        'known_net_value_huf':invoices.canonical(sum((p['known_net_value'] for p in by_key.values()),Decimal(0))),
        'items':rows}
