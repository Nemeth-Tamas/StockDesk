import unittest,os,tempfile,uuid
from pathlib import Path
from unittest.mock import patch
from app import create_product,receive,sell,return_sale,undo_movement,count_api,stock_valuation,lookup,label_jobs,export_inventory,invoice_api
CODE='4710268250975'
def event(): return str(uuid.uuid4())
class CountTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{'STOCKDESK_DB':str(Path(tmp.name)/'test.sqlite3')},clear=True);env.start();self.addCleanup(env.stop)
        net=patch('app.urlopen',side_effect=AssertionError('Network forbidden'));net.start();self.addCleanup(net.stop)
        _,p=create_product(CODE,'=TEST');self.sku=p['sku']
    def draft(self,n):
        s,p=count_api('/api/counts/preview',{'code':self.sku,'counted':n});self.assertEqual(s,200)
        return {'code':self.sku,'counted':n,'snapshot':p['snapshot'],'reason':'Teszt','event_id':event()}
    def commit(self,d): return count_api('/api/counts/commit',d)
    def qty(self): return lookup(self.sku)[1]['quantity']
    def test_gain_and_replay(self):
        d=self.draft(3);self.assertEqual(self.qty(),0)
        self.assertEqual(self.commit(d)[0],201);self.assertEqual(self.commit(d)[0],200)
        self.assertEqual(self.qty(),3);self.assertEqual(label_jobs()[1]['pending'],0)
        self.assertEqual(stock_valuation()[1]['unknown_cost_quantity'],3)
        p=sell(CODE,event())[1];self.assertEqual(p['quantity'],2);self.assertEqual(return_sale(p['sale_id'])[1]['quantity'],3)
        self.assertEqual(undo_movement(p['receipt_id'])[0],409)
    def test_loss_fifo_and_invoice(self):
        s,p=invoice_api('/api/invoices/import',{'supplier':'Teszt','number':'A','issued':'2026-12-09','csv':'code;name;quantity;net_unit_huf;vat_percent\n'+CODE+';Egér;2;1000;27'})
        a=receive(CODE,event(),p['id'])[1];receive(CODE,event(),p['id'])
        self.assertEqual(self.commit(self.draft(1))[0],201)
        self.assertEqual(self.qty(),1);self.assertEqual(stock_valuation()[1]['known_net_value_huf'],'1000')
        self.assertEqual(invoice_api('/api/invoices/view',{'id':p['id']})[1]['received'],2)
        self.assertEqual(label_jobs()[1]['pending'],1);self.assertEqual(undo_movement(a['movement_id'])[0],409)
        self.assertEqual(sell(CODE,event())[1]['quantity'],0)
    def test_stale_preview(self):
        d=self.draft(2);receive(CODE,event())
        self.assertEqual(self.commit(d)[0],409);self.assertEqual(self.qty(),1)
        d=self.draft(1);p=sell(CODE,event())[1];return_sale(p['sale_id'])
        self.assertEqual(self.commit(d)[0],409)
    def test_loss_of_gain(self):
        self.commit(self.draft(2));self.assertEqual(self.commit(self.draft(0))[0],201)
        self.assertEqual(self.qty(),0);self.assertEqual(sell(CODE,event())[0],409)
        self.assertEqual(stock_valuation()[1]['quantity'],0)
    def test_validation(self):
        for n in (-1,True,100001,1001):
            self.assertEqual(count_api('/api/counts/preview',{'code':self.sku,'counted':n})[0],400)
        d=self.draft(1);self.assertEqual(self.commit({**d,'reason':''})[0],400)
        self.assertEqual(self.qty(),0)
    def test_event_conflict(self):
        d=self.draft(1);self.commit(d)
        self.assertEqual(receive(CODE,d['event_id'])[0],409);self.assertEqual(sell(CODE,d['event_id'])[0],409)
        self.assertEqual(self.commit({**d,'reason':'Different'})[0],409)
    def test_export_and_zero_stock(self):
        s,raw=export_inventory();self.assertEqual(s,200);self.assertIn(self.sku,raw);self.assertIn("'=TEST",raw);self.assertTrue(raw.startswith('\ufeff'))
    def test_no_difference_audit(self):
        d=self.draft(0);self.assertEqual(self.commit(d)[0],201)
        self.assertEqual(count_api('/api/counts',{})[1]['items'][0]['difference'],0)
        self.assertEqual(self.qty(),0)
