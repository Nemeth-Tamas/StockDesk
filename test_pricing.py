import os,tempfile,uuid,unittest
from pathlib import Path
from unittest.mock import patch
from app import create_product,receive,invoice_api,lookup,undo_movement,label_jobs
CODE='4710268250975'
def event(): return str(uuid.uuid4())
class PricingTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{'STOCKDESK_DB':str(Path(tmp.name)/'test.sqlite3')},clear=True);env.start();self.addCleanup(env.stop)
        net=patch('app.urlopen',side_effect=AssertionError('Network forbidden'));net.start();self.addCleanup(net.stop)
        _,p=create_product(CODE,'Teszt egér');self.sku=p['sku']
    def inv(self,n='I',cost='1000',vat='0',issued='2026-12-09',qty=2):
        s,p=invoice_api('/api/invoices/import',dict(supplier='Teszt',number=n,issued=issued,csv=f'code;name;quantity;net_unit_huf;vat_percent\n{CODE};Egér;{qty};{cost};{vat}'))
        self.assertEqual(s,201);return p
    def rule(self,**kw):
        return invoice_api('/api/pricing/save',dict(enabled=True,markup='15',round_step=10,sale_vat_percent='27',**{})|kw)
    def test_default_off(self):
        self.assertFalse(lookup(self.sku)[1]['pricing_policy']['enabled'])
        p=self.inv();s,m=receive(CODE,event(),p['id'])
        self.assertEqual(s,201);self.assertIsNone(m['price']);self.assertIsNone(m['allocation']['approved_gross_huf'])
    def test_global_auto_and_replay(self):
        self.assertEqual(self.rule()[0],200)
        p=self.inv();lid=p['lines'][0]['id'];eid=event()
        self.assertEqual(p['lines'][0]['policy_gross_huf'],1470)
        s,m=receive(CODE,eid,p['id']);self.assertEqual(s,201)
        self.assertEqual(m['price']['gross_huf'],1470);self.assertEqual(m['price']['source'],'automatic')
        self.assertEqual(m['price']['vat_percent'],'0');self.assertEqual(m['price']['sale_vat_percent'],'27')
        self.assertEqual(m['allocation']['approved_gross_huf'],1470)
        self.assertEqual(receive(CODE,eid,p['id'])[0],200)
        self.rule(markup='25');self.assertEqual(receive(CODE,event(),p['id'])[1]['price']['gross_huf'],1470)
        self.assertEqual(len(invoice_api('/api/prices/history',{'code':self.sku})[1]['items']),1)
    def test_product_override_and_reset(self):
        self.rule()
        self.assertEqual(self.rule(code=self.sku,enabled=False)[0],200)
        p=self.inv('A');self.assertIsNone(receive(CODE,event(),p['id'])[1]['price'])
        self.assertEqual(self.rule(code=self.sku,markup='20',sale_vat_percent='5',round_step=1)[0],200)
        p=self.inv('B');m=receive(CODE,event(),p['id'])[1];self.assertEqual(m['price']['gross_huf'],1260)
        self.assertEqual(invoice_api('/api/pricing/save',{'code':self.sku,'reset':True})[1]['scope'],'global')
        p=self.inv('C');self.assertEqual(receive(CODE,event(),p['id'])[1]['price']['gross_huf'],1470)
    def test_manual_approval_preserved(self):
        self.rule();p=self.inv();lid=p['lines'][0]['id']
        self.assertEqual(invoice_api('/api/invoices/price',dict(line_id=lid,markup='20',step=1,sale_vat='5'))[1]['gross_huf'],1260)
        m=receive(CODE,event(),p['id'])[1]
        self.assertEqual(m['price']['source'],'manual');self.assertEqual(m['allocation']['approved_gross_huf'],1260)
    def test_old_invoice_does_not_replace_price(self):
        self.rule();new=self.inv('NEW',cost='2000');self.assertEqual(receive(CODE,event(),new['id'])[1]['price']['gross_huf'],2930)
        old=self.inv('OLD',issued='2026-12-01')
        m=receive(CODE,event(),old['id'])[1]
        self.assertEqual(m['price']['gross_huf'],2930);self.assertIsNone(m['allocation']['approved_gross_huf'])
    def test_validation(self):
        self.assertEqual(self.rule(markup='NaN')[0],400)
        self.assertEqual(self.rule(round_step=3)[0],400)
        self.assertEqual(self.rule(sale_vat_percent='101')[0],400)
        self.assertEqual(self.rule(enabled='true')[0],400)
        self.assertEqual(self.rule(code='SD-999999')[0],404)
        self.assertEqual(invoice_api('/api/pricing/save',{'reset':True})[0],400)
        self.assertFalse(invoice_api('/api/pricing/policy',{})[1]['enabled'])
    def test_undo_keeps_price_history(self):
        self.rule();p=self.inv();m=receive(CODE,event(),p['id'])[1]
        self.assertEqual(undo_movement(m['movement_id'])[1]['quantity'],0)
        self.assertEqual(lookup(self.sku)[1]['price']['gross_huf'],1470)
        self.assertEqual(label_jobs()[1]['pending'],0)
    def test_general_receiving_not_priced(self):
        self.rule();self.inv()
        self.assertIsNone(receive(CODE,event())[1]['price'])
