import os,tempfile,uuid,unittest,io,json
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from app import create_product,receive,undo_movement,invoice_api,lookup,label_jobs,movement_history

CODE='4710268250975'
OTHER='5397184119709'
def event(): return str(uuid.uuid4())

class AllocationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{'STOCKDESK_DB':str(Path(tmp.name)/'test.sqlite3'),'EANDB_API_TOKEN':'mock'},clear=True);env.start();self.addCleanup(env.stop)
        net=patch('app.urlopen',side_effect=AssertionError('Network forbidden'));self.net=net.start();self.addCleanup(net.stop)
        _,p=create_product(CODE,'Teszt egér');self.sku=p['sku']
    def invoice(self,rows,number='INV-1'):
        s,p=invoice_api('/api/invoices/import',dict(supplier='Teszt',number=number,issued='2026-12-09',csv='code;name;quantity;net_unit_huf;vat_percent\n'+rows))
        self.assertEqual(s,201);return p
    def view(self,iid): return invoice_api('/api/invoices/view',{'id':iid})[1]
    def test_scoped_receiving(self):
        p=self.invoice(CODE+';Egér;2;1000;27');iid=p['id']
        _,other=create_product(OTHER,'Másik')
        self.assertEqual(receive(other['sku'],event(),iid)[0],409)
        self.assertEqual(receive(self.sku,event(),999)[0],404)
        self.assertEqual(receive(self.sku,event(),True)[0],400)
        self.assertEqual(len(movement_history()[1]['items']),0)
        self.assertEqual(label_jobs()[1]['pending'],0)
        s,m=receive(self.sku,event(),iid);self.assertEqual(s,201);self.assertEqual(m['allocation']['net_unit_huf'],'1000')
        self.assertIsNone(m['allocation']['approved_gross_huf'])
        self.assertEqual(self.view(iid)['received'],1);self.assertEqual(self.view(iid)['remaining'],1)
        self.assertEqual(receive(self.sku,event())[1]['allocation'],None)
        self.assertEqual(self.view(iid)['received'],1);self.net.assert_not_called()
    def test_duplicate_and_undo(self):
        p=self.invoice(CODE+';Egér;1;1000;27');iid=p['id'];lid=p['lines'][0]['id'];eid=event()
        self.assertEqual(invoice_api('/api/invoices/price',dict(line_id=lid,markup='15',step=10))[0],201)
        s,m=receive(CODE,eid,iid);mid=m['movement_id'];self.assertEqual(s,201);self.assertEqual(m['allocation']['approved_gross_huf'],1470)
        self.assertEqual(receive(self.sku,eid,iid)[0],200)
        self.assertEqual(receive(CODE,eid)[0],409)
        self.assertEqual(receive(CODE,event(),iid)[0],409)
        self.assertEqual(label_jobs()[1]['pending'],1)
        self.assertEqual(undo_movement(mid)[1]['allocation']['remaining'],1)
        self.assertEqual(undo_movement(mid)[1]['allocation']['remaining'],1)
        self.assertEqual(label_jobs()[1]['pending'],0)
        self.assertTrue(receive(CODE,eid,iid)[1]['undone'])
        self.assertEqual(receive(CODE,event(),iid)[0],201)
        self.assertEqual(lookup(self.sku)[1]['quantity'],1)
    def test_multiple_lines_invoice_order(self):
        p=self.invoice(CODE+';Egér A;1;1000;27\n'+CODE+';Egér B;2;1200;27');iid=p['id']
        a=receive(CODE,event(),iid)[1]['allocation'];b=receive(CODE,event(),iid)[1]['allocation']
        self.assertEqual((a['position'],a['net_unit_huf']),(1,'1000'))
        self.assertEqual((b['position'],b['net_unit_huf']),(2,'1200'))
        self.assertEqual(self.view(iid)['remaining'],1)
    def test_relink_blocked_even_after_undo(self):
        p=self.invoice(CODE+';Egér;1;1000;27');lid=p['lines'][0]['id']
        _,other=create_product(OTHER,'Másik')
        mid=receive(CODE,event(),p['id'])[1]['movement_id']
        undo_movement(mid)
        self.assertEqual(invoice_api('/api/invoices/link',{'line_id':lid,'code':other['sku']})[0],409)
    def test_concurrent_capacity(self):
        p=self.invoice(CODE+';Egér;2;1000;27')
        with ThreadPoolExecutor(max_workers=6) as pool:
            result=list(pool.map(lambda _:receive(CODE,event(),p['id'])[0],range(6)))
        self.assertEqual(sorted(result),[201,201,409,409,409,409])
        self.assertEqual(self.view(p['id'])['received'],2);self.assertEqual(label_jobs()[1]['pending'],2)
    def test_new_product_auto_match(self):
        p=self.invoice(OTHER+';Laptop;1;50000;27');iid=p['id'];self.assertEqual(p['matched'],0)
        body={'balance':5000,'product':{'barcode':OTHER,'titles':{'en':'Laptop'}}}
        with patch('app.urlopen',return_value=io.BytesIO(json.dumps(body).encode())) as provider:
            s,m=receive(OTHER,event(),iid);self.assertEqual(s,201);self.assertEqual(m['allocation']['net_unit_huf'],'50000')
            self.assertEqual(self.view(iid)['matched'],1);provider.assert_called_once()
    def test_separate_invoices(self):
        a=self.invoice(CODE+';Egér;1;1000;27','A')
        b=self.invoice(CODE+';Egér;1;1200;27','B')
        e=event();self.assertEqual(receive(CODE,e,a['id'])[0],201)
        self.assertEqual(receive(CODE,e,b['id'])[0],409)
        self.assertEqual(receive(CODE,event(),b['id'])[1]['allocation']['net_unit_huf'],'1200')
        self.assertEqual(self.view(a['id'])['received'],1);self.assertEqual(self.view(b['id'])['received'],1)
