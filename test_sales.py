import unittest,os,tempfile,uuid
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from app import create_product,receive,undo_movement,sell,return_sale,stock_valuation,sales_history,lookup,invoice_api,label_jobs
CODE='4710268250975'
def event(): return str(uuid.uuid4())
class SaleTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{'STOCKDESK_DB':str(Path(tmp.name)/'test.sqlite3')},clear=True);env.start();self.addCleanup(env.stop)
        net=patch('app.urlopen',side_effect=AssertionError('Network forbidden'));self.net=net.start();self.addCleanup(net.stop)
        _,p=create_product(CODE,'Egér');self.sku=p['sku']
    def inv(self,n,cost):
        s,p=invoice_api('/api/invoices/import',{'supplier':'Teszt','number':n,'issued':'2026-12-09','csv':f'code;name;quantity;net_unit_huf;vat_percent\n{CODE};Egér;1;{cost};27'})
        self.assertEqual(s,201);return p
    def test_fifo_cost(self):
        a=self.inv('A','1000');b=self.inv('B','1200')
        first=receive(CODE,event(),a['id'])[1];second=receive(CODE,event(),b['id'])[1]
        s,p=sell(CODE,event());self.assertEqual(s,201);self.assertEqual(p['receipt_id'],first['movement_id']);self.assertEqual(p['net_cost_huf'],'1000')
        self.assertEqual(sell(self.sku,event())[1]['receipt_id'],second['movement_id'])
        self.assertEqual(sell(CODE,event())[0],409)
        self.assertEqual(lookup(CODE)[1]['quantity'],0)
        self.assertEqual(invoice_api('/api/invoices/view',{'id':a['id']})[1]['received'],1)
        self.assertEqual(label_jobs()[1]['pending'],2)
    def test_replay_and_return(self):
        m=receive(CODE,event())[1];e=event()
        s,p=sell(CODE,e);sid=p['sale_id']
        self.assertEqual(s,201);self.assertEqual(sell(self.sku,e)[0],200);self.assertEqual(p['quantity'],0)
        self.assertEqual(undo_movement(m['movement_id'])[0],409)
        self.assertEqual(return_sale(sid)[1]['quantity'],1)
        self.assertEqual(return_sale(sid)[0],200);self.assertTrue(sell(CODE,e)[1]['returned'])
        s,p=sell(CODE,event());self.assertEqual(s,201);self.assertEqual(p['receipt_id'],m['movement_id'])
        self.assertEqual(return_sale(sid)[1]['quantity'],0)
        self.assertEqual(len(sales_history()[1]['items']),2)
    def test_cross_event_conflict(self):
        e=event();receive(CODE,e)
        self.assertEqual(sell(CODE,e)[0],409)
        e2=event();sell(CODE,e2)
        self.assertEqual(receive(CODE,e2)[0],409)
    def test_no_external_lookup(self):
        self.assertEqual(sell('5397184119709',event())[0],404)
        self.assertEqual(sell(CODE,'bad')[0],400)
        self.assertEqual(sell('4710268250974',event())[0],400)
        self.assertEqual(return_sale(999)[0],404);self.net.assert_not_called()
    def test_concurrent_stock_limit(self):
        receive(CODE,event())
        with ThreadPoolExecutor(max_workers=5) as pool:
            result=list(pool.map(lambda _:sell(CODE,event())[0],range(5)))
        self.assertEqual(sorted(result),[201,409,409,409,409])
    def test_valuation_and_unknown(self):
        a=self.inv('A','1000.25');receive(CODE,event(),a['id']);receive(CODE,event())
        p=stock_valuation()[1];self.assertEqual((p['quantity'],p['unknown_cost_quantity'],p['known_net_value_huf']),(2,1,'1000.25'))
        sale=sell(CODE,event())[1];p=stock_valuation()[1]
        self.assertEqual((p['quantity'],p['unknown_cost_quantity'],p['known_net_value_huf']),(1,1,'0'))
        return_sale(sale['sale_id']);self.assertEqual(stock_valuation()[1]['known_net_value_huf'],'1000.25')
    def test_price_snapshot(self):
        a=self.inv('A','1000');b=self.inv('B','2000')
        invoice_api('/api/invoices/price',{'line_id':a['lines'][0]['id'],'markup':'15','step':10})
        receive(CODE,event(),a['id']);p=sell(CODE,event())[1]
        self.assertEqual(p['sale_gross_huf'],1470)
        invoice_api('/api/invoices/price',{'line_id':b['lines'][0]['id'],'markup':'15','step':10})
        self.assertEqual(sales_history()[1]['items'][0]['sale_gross_huf'],1470)
    def test_return_then_receipt_undo(self):
        m=receive(CODE,event())[1];s=sell(CODE,event())[1]
        return_sale(s['sale_id']);self.assertEqual(undo_movement(m['movement_id'])[0],201)
        self.assertEqual(sell(CODE,event())[0],409)
        self.assertEqual(return_sale(s['sale_id'])[1]['quantity'],0)
