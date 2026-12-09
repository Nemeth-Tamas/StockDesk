"""Operational sales/returns reports; dates are Europe/Budapest business dates."""
from datetime import date,datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from decimal import Decimal,ROUND_HALF_UP
import csv,io
import invoices
from counts import csv_safe

def bounds(start,end):
    a=date.fromisoformat(start);b=date.fromisoformat(end)
    if b<a or (b-a).days>366: raise ValueError('Érvénytelen dátumtartomány (legfeljebb 367 nap).')
    tz=ZoneInfo('Europe/Budapest')
    return tuple(datetime.combine(d,datetime.min.time(),tz).astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S') for d in (a,b+timedelta(days=1)))

def report(db,start,end):
    a,b=bounds(start,end)
    rows=[]
    for kind,sign,sql in [
        ('sale',1,'SELECT s.id,s.gtin_key,s.created_at,s.net_cost,s.gross_huf,s.sale_vat FROM stock_sales s WHERE s.created_at>=? AND s.created_at<?'),
        ('return',-1,'SELECT s.id,s.gtin_key,r.created_at,s.net_cost,s.gross_huf,s.sale_vat FROM sale_returns r JOIN stock_sales s ON s.id=r.sale_id WHERE r.created_at>=? AND r.created_at<?')]:
        for sid,key,at,cost,gross,vat in db.execute(sql,(a,b)):
            pid,payload,name=db.execute('SELECT p.id,x.payload,n.name_hu FROM product_ids p JOIN products x ON x.gtin_key=p.gtin_key LEFT JOIN local_names n ON n.gtin_key=p.gtin_key WHERE p.gtin_key=?',(key,)).fetchone()
            import json
            rows.append(dict(kind=kind,delta=sign,sale_id=sid,sku=f'SD-{pid:06d}',name=name or json.loads(payload).get('title'),at_utc=at,net_cost_huf=cost,gross_huf=gross,sale_vat_percent=vat))
    rows.sort(key=lambda r:(r['at_utc'],r['sale_id'],r['kind']!='sale'))
    known_gross=sum(r['delta']*r['gross_huf'] for r in rows if r['gross_huf'] is not None)
    known_cost=sum((r['delta']*Decimal(r['net_cost_huf']) for r in rows if r['net_cost_huf'] is not None),Decimal(0))
    comparable=[r for r in rows if r['net_cost_huf'] is not None and r['gross_huf'] is not None and r['sale_vat_percent'] is not None]
    margin=sum((r['delta']*(Decimal(r['gross_huf'])/(1+Decimal(r['sale_vat_percent'])/100)-Decimal(r['net_cost_huf'])) for r in comparable),Decimal(0))
    return dict(start=start,end=end,sales=sum(r['kind']=='sale' for r in rows),returns=sum(r['kind']=='return' for r in rows),known_gross_huf=known_gross,known_net_cost_huf=invoices.canonical(known_cost),estimated_net_margin_huf=invoices.canonical(margin.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)),unknown_price_events=sum(r['gross_huf'] is None for r in rows),unknown_cost_events=sum(r['net_cost_huf'] is None for r in rows),comparable_events=len(comparable),items=rows)

def export(p):
    out=io.StringIO(newline='');w=csv.writer(out,delimiter=';',lineterminator='\r\n')
    fields=['kind','delta','sale_id','sku','name','at_utc','net_cost_huf','gross_huf','sale_vat_percent']
    w.writerow(fields)
    for r in p['items']: w.writerow([csv_safe(r[k]) if k in ('sku','name') else r[k] for k in fields])
    return '\ufeff'+out.getvalue()
