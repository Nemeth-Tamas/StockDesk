"""HTTP acceptance test: real localhost server, temporary DB, simulated EAN-DB."""
import io,json,os,tempfile,threading,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import app

class Acceptance(unittest.TestCase):
    def test_full_workflow(self):
        code='4710268250975'
        payload={'balance':5247,'product':{'barcode':code,'titles':{'en':'Genius Wired Mouse DX-110'}}}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'STOCKDESK_DB':str(Path(tmp)/'test.sqlite3'),'EANDB_API_TOKEN':'mock'},clear=True),patch('app.urlopen',side_effect=lambda *a,**kw:io.BytesIO(json.dumps(payload).encode())) as provider:
            server=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def call(path,data=None):
                # The acceptance server is plain loopback HTTP. Avoid urllib's
                # global opener, which initializes TLS and proxy handlers even
                # for HTTP requests on Windows CI.
                conn=HTTPConnection('127.0.0.1',server.server_port,timeout=10)
                try:
                    conn.request('GET' if data is None else 'POST',path,
                                 body=None if data is None else json.dumps(data).encode('utf-8'),
                                 headers={'Content-Type':'application/json'})
                    with conn.getresponse() as r:
                        raw=r.read().decode('utf-8')
                        return r.status,json.loads(raw) if r.headers.get_content_type()=='application/json' else raw
                finally:
                    conn.close()
            def check(label,condition):
                self.assertTrue(condition,label);print('PASS '+label,flush=True)
            try:
                check('UI and health',call('/')[0]==200 and call('/health')[1]['version']=='8.0.0')
                status,p=call('/api/lookup?gtin='+code);sku=p['sku']
                check('Live lookup',status==200 and p['source']=='live' and p['quantity']==0)
                check('Canonical cache hit',call('/api/lookup?gtin=0'+code)[1]['source']=='cache' and provider.call_count==1)
                check('Invalid GTIN rejected',call('/api/lookup?gtin=4710268250974')[0]==400)
                check('Name correction',call('/api/catalogue/name',{'gtin':sku,'name_hu':'Genius DX-120 vezetékes egér'})[0]==200)
                check('Detail correction',call('/api/catalogue/details',{'code':sku,'brand':'Genius','model':'DX-120','mpn':'31010105106','category':'Egerek'})[0]==200)
                check('Barcode alias',call('/api/catalogue/alias',{'code':sku,'alias':'CELL-123'})[0]==200 and call('/api/lookup?gtin=CELL-123')[1]['sku']==sku)
                event=str(uuid.uuid4())
                status,p=call('/api/receive',{'code':code,'event_id':event});mid=p['movement_id']
                check('Receiving +1',status==201 and p['quantity']==1)
                check('Replay safe',call('/api/receive',{'code':sku,'event_id':event})[1]['quantity']==1)
                check('Distinct scan +1',call('/api/receive',{'code':'CELL-123','event_id':str(uuid.uuid4())})[1]['quantity']==2)
                check('Lookup does not receive',call('/api/lookup?gtin='+sku)[1]['quantity']==2)
                jobs=call('/api/labels')[1];check('One label per unique scan',jobs['pending']==2)
                jid=next(x['id'] for x in jobs['items'] if x['movement_id']==mid)
                status,page=call('/label?id='+str(jid))
                check('Printable Code 128 preview',status==200 and '<svg' in page and 'DX-120' in page)
                check('Undo reverses stock',call('/api/undo',{'movement_id':mid})[1]['quantity']==1)
                check('Undo cancels pending label',call('/api/labels')[1]['pending']==1)
                check('Undo replay safe',call('/api/undo',{'movement_id':mid})[1]['quantity']==1)
                jid=call('/api/labels')[1]['items'][0]['id']
                check('Print confirmation',call('/api/labels/finish',{'id':jid,'state':'printed'})[0]==200 and call('/api/labels')[1]['pending']==0)
                check('Manual product without barcode',call('/api/catalogue/create',{'gtin':'','name_hu':'Teszt kábel'})[0]==201)
                check('Catalogue search',call('/api/catalogue?q=DX-120')[1]['count']==1)
                csv='code;name;quantity;net_unit_huf;vat_percent\n4710268250975;Genius egér;3;1000;27\nUNKNOWN;Teszt kábel;1;100,50;27'
                invoice={'supplier':'Teszt szállító','number':'TEST-001','issued':'2026-12-09','csv':csv}
                s,p=call('/api/invoices/import',invoice);iid=p['id'];lid=p['lines'][0]['id'];unknown=p['lines'][1]['id']
                check('Invoice import and exact matching',s==201 and p['matched']==1 and p['lines'][0]['sku']==sku)
                check('Invoice import replay',call('/api/invoices/import',invoice)[0]==200)
                check('Invoice import does not receive',call('/api/lookup?gtin='+sku)[1]['quantity']==1)
                check('Unmatched line blocked',call('/api/invoices/price',{'line_id':unknown,'markup':'15','step':10})[0]==409)
                check('Gross calculation',call('/api/invoices/view?id='+str(iid)+'&markup=15&step=10')[1]['lines'][0]['suggested_gross_huf']==1470)
                check('Apply price',call('/api/invoices/price',{'line_id':lid,'markup':'15','step':10})[0]==201)
                check('Price replay safe',call('/api/invoices/price',{'line_id':lid,'markup':'15','step':10})[0]==200)
                check('Catalogue price persists',call('/api/lookup?gtin='+sku)[1]['price']['gross_huf']==1470)
                check('Price audit history',len(call('/api/prices/history?code='+sku)[1]['items'])==1)
                allocation_event=str(uuid.uuid4())
                s,p=call('/api/receive',{'code':sku,'event_id':allocation_event,'invoice_id':iid})
                aid=p['movement_id']
                check('Invoice receipt and cost snapshot',s==201 and p['allocation']['net_unit_huf']=='1000' and p['allocation']['approved_gross_huf']==1470 and p['allocation']['received']==1)
                check('Invoice receipt replay',call('/api/receive',{'code':sku,'event_id':allocation_event,'invoice_id':iid})[1]['allocation']['received']==1)
                check('Invoice context replay conflict',call('/api/receive',{'code':sku,'event_id':allocation_event})[0]==409)
                for _ in range(2): check('Invoice receipt remaining unit',call('/api/receive',{'code':code,'event_id':str(uuid.uuid4()),'invoice_id':iid})[0]==201)
                check('Over-receipt prevented',call('/api/receive',{'code':code,'event_id':str(uuid.uuid4()),'invoice_id':iid})[0]==409)
                check('Invoice progress',call('/api/invoices/view?id='+str(iid))[1]['received']==3)
                check('Invoice undo releases allocation',call('/api/undo',{'movement_id':aid})[1]['allocation']['remaining']==1)
                check('Invoice undo replay',call('/api/undo',{'movement_id':aid})[1]['allocation']['remaining']==1)
                check('Automation disabled by default',call('/api/pricing/policy')[1]['enabled'] is False)
                check('Save global pricing policy',call('/api/pricing/save',{'enabled':True,'markup':'15','round_step':10,'sale_vat_percent':'27'})[0]==200)
                auto_invoice={**invoice,'number':'TEST-AUTO','csv':'code;name;quantity;net_unit_huf;vat_percent\n4710268250975;Egér;2;2000;0'}
                s,p=call('/api/invoices/import',auto_invoice);auto_id=p['id']
                check('Automatic policy preview',p['lines'][0]['policy_gross_huf']==2930 and p['lines'][0]['applied_gross_huf'] is None)
                s,p=call('/api/receive',{'code':sku,'event_id':str(uuid.uuid4()),'invoice_id':auto_id})
                check('Automatic price and receipt transaction',s==201 and p['allocation']['approved_gross_huf']==2930 and p['price']['source']=='automatic' and p['price']['vat_percent']=='0' and p['price']['sale_vat_percent']=='27')
                check('Automatic price once per invoice line',call('/api/receive',{'code':sku,'event_id':str(uuid.uuid4()),'invoice_id':auto_id})[0]==201 and len(call('/api/prices/history?code='+sku)[1]['items'])==2)
                xml=(Path(__file__).parent/'examples'/'nav-test.xml').read_text(encoding='utf-8')
                before=len(call('/api/invoices')[1]['items'])
                s,p=call('/api/invoices/nav-preview',{'xml':xml})
                check('NAV XML preview',s==200 and p['rows'][0]['net_unit_huf']=='1000' and p['rows'][0]['quantity']==3)
                check('NAV preview makes no invoice writes',len(call('/api/invoices')[1]['items'])==before)
                check('NAV explicit import',call('/api/invoices/import',p)[0]==201)
                from test_billingo import DETAIL
                with patch('billingo.get_json',return_value=DETAIL):
                    s,p=call('/api/billingo/preview?id=123')
                    check('Billingo detail preview',s==200 and p['rows'][0]['net_unit_huf']=='1000')
                    body={'id':123,'fingerprint':p['fingerprint'],'selection':[{'position':1,'code':code}]}
                    s,p=call('/api/billingo/import',body)
                    check('Billingo explicit import',s==201 and p['matched']==1)
                    check('Billingo import replay',call('/api/billingo/import',body)[0]==200)
                    check('Billingo import leaves stock unchanged',call('/api/invoices/view?id='+str(p['id']))[1]['received']==0)
                import copy
                detail=copy.deepcopy(DETAIL);detail['id']=124;detail['invoice_number']='B-MEM';detail['partner']['id']=17
                with patch('billingo.get_json',return_value=detail):
                    s,p=call('/api/billingo/preview?id=124')
                    check('Stable supplier identity',s==200 and p['can_remember'])
                    body={'id':124,'fingerprint':p['fingerprint'],'selection':[{'position':1,'code':sku,'remember':True}]}
                    s,p=call('/api/billingo/import',body)
                    check('Explicit supplier memory',s==201 and p['lines'][0]['memory_suggestion']['sku']==sku)
                detail['id']=125;detail['invoice_number']='B-NEXT'
                with patch('billingo.get_json',return_value=detail):
                    s,p=call('/api/billingo/preview?id=125')
                    check('Next invoice suggests remembered product',s==200 and p['rows'][0]['memory_suggestion']['sku']==sku)
                before=call('/api/lookup?gtin='+sku)[1]['quantity']
                sale_event=str(uuid.uuid4())
                s,p=call('/api/sell',{'code':sku,'event_id':sale_event})
                sid=p['sale_id'];receipt=p['receipt_id']
                check('Stock out FIFO',s==201 and p['quantity']==before-1 and p['net_cost_huf'] is None)
                check('Sale replay safe',call('/api/sell',{'code':code,'event_id':sale_event})[1]['quantity']==before-1)
                check('Sold receipt cannot be undone',call('/api/undo',{'movement_id':receipt})[0]==409)
                check('Valuation reflects sale',call('/api/valuation')[1]['quantity']==before-1)
                check('Return restores original unit',call('/api/sales/return',{'sale_id':sid})[1]['quantity']==before)
                check('Return replay safe',call('/api/sales/return',{'sale_id':sid})[1]['quantity']==before)
                check('Sale history retained',call('/api/sales')[1]['items'][0]['returned'])
                s,p=call('/api/counts/preview',{'code':sku,'counted':before+2})
                check('Count preview has no stock effect',s==200 and p['difference']==2 and call('/api/lookup?gtin='+sku)[1]['quantity']==before)
                body={'code':sku,'counted':before+2,'snapshot':p['snapshot'],'reason':'Teszt leltár','event_id':str(uuid.uuid4())}
                check('Count adjustment',call('/api/counts/commit',body)[0]==201)
                check('Count replay safe',call('/api/counts/commit',body)[0]==200 and call('/api/lookup?gtin='+sku)[1]['quantity']==before+2)
                check('Inventory CSV export',call('/export/inventory.csv')[0]==200 and sku in call('/export/inventory.csv')[1])
                _,fresh=call('/api/catalogue/create',{'gtin':'','name_hu':'Nyitó teszt'})
                raw='code;quantity;net_unit_huf\n'+fresh['sku']+';2;500'
                s,p=call('/api/opening/preview',{'csv':raw})
                check('Opening preview',s==200 and p['known_net_value_huf']=='1000')
                body={'csv':raw,'fingerprint':p['fingerprint'],'reason':'Teszt migráció','event_id':str(uuid.uuid4())}
                check('Opening import',call('/api/opening/commit',body)[0]==201)
                check('Opening replay safe',call('/api/opening/commit',body)[0]==200)
                s,p=call('/api/sell',{'code':fresh['sku'],'event_id':str(uuid.uuid4())})
                check('Opening FIFO cost',s==201 and p['net_cost_huf']=='500')
                from datetime import date,timedelta
                today=date.today();q='?start='+str(today-timedelta(days=1))+'&end='+str(today+timedelta(days=1))
                check('Sales report',call('/api/reports/sales'+q)[1]['sales']>=2)
                check('Sales CSV',call('/export/sales.csv'+q)[0]==200)
                check('Only one mocked external lookup',provider.call_count==1)
            finally: server.shutdown();server.server_close();thread.join(timeout=5)

if __name__=='__main__': unittest.main(verbosity=2)
