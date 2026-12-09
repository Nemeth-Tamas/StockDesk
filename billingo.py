"""Read-only Billingo spending browser; explicit local imports."""
import csv,io,json,os,re,hashlib
from decimal import Decimal
from datetime import date
from urllib.request import Request,build_opener
from urllib.parse import urlencode
from urllib.error import HTTPError,URLError
from billingo_probe import NoRedirect
import invoices
BASE='https://api.billingo.hu/v3'
UNITS={'db','db.','darab','piece','pieces','pc','pcs','darab (db)'}
def key_configured(): return bool(os.environ.get('BILLINGO_API_KEY','').strip())
def get_json(path):
    key=os.environ.get('BILLINGO_API_KEY','').strip()
    if not key: raise ValueError('BILLINGO_API_KEY nincs beállítva a .env fájlban.')
    if '\r' in key or '\n' in key: raise ValueError('Érvénytelen API kulcs.')
    if not (re.fullmatch(r'/spendings/[1-9][0-9]{0,17}',path) or path.startswith('/spendings?page=')): raise ValueError('Nem támogatott végpont.')
    req=Request(BASE+path,headers={'Accept':'application/json','X-API-KEY':key,'User-Agent':'StockDesk/6.1'},method='GET')
    try:
        with build_opener(NoRedirect()).open(req,timeout=15) as response:
            raw=response.read(2000001)
            if len(raw)>2000000: raise ValueError('Túl nagy Billingo válasz.')
            return json.loads(raw,parse_float=Decimal)
    except HTTPError as e:
        with e: raise ValueError('Billingo HTTP '+str(e.code)+' — ellenőrizd a jogosultságot.') from None
    except (URLError,TimeoutError,OSError): raise ValueError('Billingo kapcsolat sikertelen.') from None
def positive_id(x):
    if type(x) is int and 0<x<10**18: return x
    if isinstance(x,str) and re.fullmatch(r'[1-9][0-9]{0,17}',x): return int(x)
    raise ValueError('Érvénytelen Billingo azonosító.')
def txt(x,maximum=300):
    if not isinstance(x,str) or not 1<=len(x.strip())<=maximum: raise ValueError('Hiányzó vagy túl hosszú szövegmező.')
    return x.strip()
def num(x,maximum=1000000000,scale=4):
    if isinstance(x,Decimal):
        if not x.is_finite(): raise ValueError('Érvénytelen szám.')
        x=format(x,'f')
    return invoices.decimal_value(x,maximum,scale)
def vat_rate(x):
    if not isinstance(x,str): raise ValueError('Nem támogatott ÁFA.')
    s=x.strip().replace(',','.')
    if s.endswith('%'): s=s[:-1].strip()
    elif not re.fullmatch(r'[0-9]{1,3}',s): raise ValueError('Nem támogatott vagy nem egyértelmű ÁFA.')
    return invoices.canonical(num(s,100,2))
def header(d):
    if not isinstance(d,dict) or not isinstance(d.get('partner'),dict): raise ValueError('Hiányos Billingo számlafejléc.')
    return dict(id=positive_id(d.get('id')),organization_id=positive_id(d.get('organization_id')),supplier=txt(d['partner'].get('name'),150),number=txt(d.get('invoice_number'),150),issued=date.fromisoformat(txt(d.get('invoice_date'),10)).isoformat(),currency=txt(d.get('currency'),3))
def list_spendings(page=1,query=''):
    page=positive_id(page)
    if page>100000 or not isinstance(query,str) or len(query)>150: raise ValueError('Érvénytelen keresés.')
    params={'page':page,'per_page':25}
    if query.strip(): params['q']=query.strip()
    data=get_json('/spendings?'+urlencode(params))
    if not isinstance(data,dict) or not isinstance(data.get('data'),list): raise ValueError('Ismeretlen Billingo listaformátum.')
    items=[];skipped=0
    for item in data['data'][:25]:
        try:
            h=header(item);total=item.get('total_gross')
            h['total_gross']=str(total) if isinstance(total,(int,Decimal,str)) and not isinstance(total,bool) else None
            items.append(h)
        except (ValueError,TypeError): skipped+=1
    return {'items':items,'page':page,'last_page':positive_id(data.get('last_page') or 1),'skipped':skipped}
def preview(iid):
    iid=positive_id(iid);data=get_json('/spendings/'+str(iid));p=header(data)
    if p['id']!=iid: raise ValueError('A Billingo számlaazonosító eltér.')
    if p['currency']!='HUF': raise ValueError('Jelenleg csak HUF számla importálható.')
    items=data.get('items')
    if not isinstance(items,list) or not 1<=len(items)<=1000: raise ValueError('Nincs tétel vagy túl sok Billingo tétel.')
    rows=[]
    for pos,item in enumerate(items,1):
        if not isinstance(item,dict): raise ValueError('Érvénytelen számlasor.')
        name=item.get('name')
        row={'position':pos,'name':name[:300] if isinstance(name,str) else '(hiányzó név)','unit':str(item.get('unit',''))[:60],'eligible':False}
        try:
            row['name']=txt(name)
            if txt(item.get('unit'),60).casefold() not in UNITS: raise ValueError('Nem darab alapú egység.')
            q=num(item.get('quantity'),1000000,6)
            if q<=0 or q!=q.to_integral_value(): raise ValueError('Nem pozitív egész darabszám.')
            net=num(item.get('net_price'))
            if net<=0: raise ValueError('Nem pozitív nettó tételösszeg.')
            cost=net/q
            if cost!=cost.quantize(Decimal('0.0001')): raise ValueError('Nettó egységár nem adható meg pontosan négy tizedessel.')
            vat=vat_rate(item.get('vat'))
            row.update(eligible=True,quantity=int(q),net_unit_huf=invoices.canonical(cost),net_total_huf=invoices.canonical(net),vat_percent=vat)
        except (ValueError,ArithmeticError) as e: row['reason']=str(e)
        rows.append(row)
    p['rows']=rows
    p['warnings']=['Csak a tényleges készletárukat jelöld ki. Szolgáltatás is lehet darab alapú. Ellenőrizd az eredeti számlát.','A tételekben nincs igazolt EAN. Csak ellenőrzött vonalkódot adj meg. Sztornó, jóváírás és deviza nem támogatott; a szállítási költséget nem osztjuk szét.']
    p['fingerprint']=hashlib.sha256(json.dumps({k:v for k,v in p.items() if k!='warnings'},sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    # Keep M6.1 fingerprints compatible; use a stable partner ID only if present.
    try: p['partner_id']=positive_id(data['partner'].get('id'))
    except ValueError: p['partner_id']=None
    return p
def prepare_import(p,selection):
    if not isinstance(selection,list) or not 1<=len(selection)<=1000: raise ValueError('Válassz legalább egy készlettételt.')
    chosen={}
    for e in selection:
        if not isinstance(e,dict) or type(e.get('position')) is not int or e['position'] in chosen: raise ValueError('Érvénytelen vagy ismételt tétel.')
        code=e.get('code','')
        if not isinstance(code,str) or len(code.strip())>150: raise ValueError('Érvénytelen cikkszám.')
        chosen[e['position']]=code.strip()
    out=io.StringIO(newline='');w=csv.writer(out,delimiter=';',lineterminator='\n')
    w.writerow(['code','name','quantity','net_unit_huf','vat_percent'])
    found=set()
    for r in p['rows']:
        if r['position'] not in chosen: continue
        if not r['eligible']: raise ValueError('Nem támogatott tétel: '+str(r['position']))
        found.add(r['position']);w.writerow([chosen[r['position']],r['name'],r['quantity'],r['net_unit_huf'],r['vat_percent']])
    if found!=set(chosen): raise ValueError('Ismeretlen számlasor.')
    raw=out.getvalue();invoices.parse_csv(raw)
    # Include original positions, so otherwise identical lines cannot be swapped.
    digest=hashlib.sha256(json.dumps([raw,sorted(chosen)],ensure_ascii=False).encode()).hexdigest()
    return raw,digest
def import_local(db,p,selection,resolve):
    raw,digest=prepare_import(p,selection)
    org,iid=p['organization_id'],p['id']
    previous=db.execute('SELECT invoice_id,fingerprint,selection_digest FROM billingo_imports WHERE organization_id=? AND spending_id=?',(org,iid)).fetchone()
    if previous:
        if previous[1:]!=(p['fingerprint'],digest): return 409,{'error':'A Billingo számla már importálva van; eltérő tartalom vagy kijelölés.'}
        return 200,invoices.view(db,previous[0])
    # Explicit memory opt-in; validate every requested association before any write.
    identity=(org,p['partner_id']) if p.get('partner_id') else None
    requested={}
    row_by_pos={r['position']:r for r in p['rows']}
    for entry in selection:
        remember=entry.get('remember',False)
        if type(remember) is not bool: raise ValueError('Érvénytelen megjegyzési beállítás.')
        if not remember: continue
        name=row_by_pos[entry['position']]['name']
        code=entry.get('code','').strip()
        key=resolve(db,code)
        if not key or not db.execute('SELECT 1 FROM products WHERE gtin_key=?',(key,)).fetchone():
            return 409,{'error':'Megjegyzéshez előbb azonosítsd a terméket a helyi katalógusban.'}
        status,error=invoices.check_memory(db,identity,name,key)
        if status!=200: return status,error
        normalized=invoices.description_key(name)
        if normalized in requested and requested[normalized][1]!=key:
            return 409,{'error':'Azonos szállítói megnevezéshez eltérő termékeket választottál.'}
        requested[normalized]=(name,key)
    status,result=invoices.import_invoice(db,p['supplier'],p['number'],p['issued'],raw,resolve)
    if status not in (200,201): return status,result
    existing=db.execute('SELECT organization_id,spending_id FROM billingo_imports WHERE invoice_id=?',(result['id'],)).fetchone()
    if existing: return 409,{'error':'A helyi számla már más Billingo dokumentumhoz kapcsolódik.'}
    db.execute('INSERT INTO billingo_imports VALUES (?,?,?,?,?)',(org,iid,result['id'],p['fingerprint'],digest))
    if identity:
        db.execute('INSERT INTO invoice_supplier_identity VALUES (?,?,?)',(result['id'],*identity))
        for name,key in requested.values(): invoices.remember_product(db,identity,name,key)
    return status,invoices.view(db,result['id'])
