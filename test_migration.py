import unittest,os,tempfile,uuid
from pathlib import Path
from unittest.mock import patch
from datetime import date,timedelta
from app import create_product,receive,sell,return_sale,undo_movement,opening_api,sales_report,lookup,stock_valuation,label_jobs
from reports import bounds
CODE='4710268250975'
def event(): return str(uuid.uuid4())
class MigrationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{'STOCKDESK_DB':str(Path(tmp.name)/'test.sqlite3')},clear=True);env.start();self.addCleanup(env.stop)
        net=patch('app.urlopen',side_effect=AssertionError('Network forbidden'));net.start();self.addCleanup(net.stop)
        _,p=create_product(CODE,'Egér');self.sku=p['sku']
    def draft(self,rows=None):
        raw='code;quantity;net_unit_huf\n'+(rows or self.sku+';2;1000')
        s,p=opening_api('/api/opening/preview',{'csv':raw});self.assertEqual(s,200)
        return {'csv':raw,'fingerprint':p['fingerprint'],'reason':'Migráció','event_id':event()}
    def commit(self,d): return opening_api('/api/opening/commit',d)
    def test_opening_cost_fifo(self):
        d=self.draft(self.sku+';2;1000\n'+self.sku+';1;1200')
        self.assertEqual(lookup(CODE)[1]['quantity'],0);self.assertEqual(self.commit(d)[0],201)
        self.assertEqual(self.commit(d)[0],200)
        self.assertEqual(stock_valuation()[1]['known_net_value_huf'],'3200')
        self.assertEqual(label_jobs()[1]['pending'],0)
        a=sell(CODE,event())[1];self.assertEqual(a['net_cost_huf'],'1000')
        self.assertEqual(undo_movement(a['receipt_id'])[0],409)
        self.assertEqual(sell(CODE,event())[1]['net_cost_huf'],'1000')
        self.assertEqual(sell(CODE,event())[1]['net_cost_huf'],'1200')
        return_sale(a['sale_id']);self.assertEqual(stock_valuation()[1]['known_net_value_huf'],'1000')
    def test_no_double_import(self):
        d=self.draft();self.commit(d)
        self.assertEqual(self.commit({**d,'event_id':event()})[0],400)
        self.assertEqual(lookup(CODE)[1]['quantity'],2)
    def test_stale_and_atomic(self):
        _,p=create_product('5397184119709','Laptop')
        d=self.draft(self.sku+';2;1000\n'+p['sku']+';1;2000')
        receive(p['sku'],event())
        self.assertEqual(self.commit(d)[0],400);self.assertEqual(lookup(CODE)[1]['quantity'],0)
    def test_unknown_cost(self):
        self.commit(self.draft(self.sku+';1;'))
        self.assertEqual(stock_valuation()[1]['unknown_cost_quantity'],1)
        self.assertIsNone(sell(CODE,event())[1]['net_cost_huf'])
    def test_invalid_input(self):
        for row in ('SD-999999;1;10',self.sku+';0;10',self.sku+';1;NaN',self.sku+';1;10\n'+self.sku+';1;10'):
            self.assertEqual(opening_api('/api/opening/preview',{'csv':'code;quantity;net_unit_huf\n'+row})[0],400)
    def test_event_conflict(self):
        d=self.draft();self.commit(d)
        self.assertEqual(sell(CODE,d['event_id'])[0],409)
        self.assertEqual(receive(CODE,d['event_id'])[0],409)
    def test_report_and_returns(self):
        self.commit(self.draft());p=sell(CODE,event())[1];return_sale(p['sale_id'])
        today=date.today();q={'start':str(today-timedelta(days=1)),'end':str(today+timedelta(days=1))}
        s,r=sales_report(q);self.assertEqual(s,200)
        self.assertEqual((r['sales'],r['returns'],r['known_net_cost_huf']),(1,1,'0'))
        self.assertEqual(r['unknown_price_events'],2);self.assertEqual(r['comparable_events'],0)
        self.assertIn(self.sku,sales_report(q,True)[1])
    def test_budapest_dst(self):
        self.assertEqual(bounds('2026-03-29','2026-03-29'),('2026-03-28 23:00:00','2026-03-29 22:00:00'))
        self.assertEqual(sales_report({'start':'2026-12-10','end':'2026-12-09'})[0],400)
