import unittest, tempfile, os
from pathlib import Path
from unittest.mock import patch
from app import create_product,save_details,invoice_api,lookup,add_alias
from invoices import calculate,parse_csv

class InvoiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        env=patch.dict(os.environ,{'STOCKDESK_DB':str(Path(self.tmp.name)/'test.sqlite3')},clear=True);env.start();self.addCleanup(env.stop)
        net=patch('app.urlopen',side_effect=AssertionError('Network forbidden'));self.net=net.start();self.addCleanup(net.stop)
        _,p=create_product('4710268250975','Teszt egér');self.sku=p['sku']
        self.invoice={'supplier':'Supplier','number':'I-1','issued':'2026-12-09','csv':'code;name;quantity;net_unit_huf;vat_percent\n4710268250975;Egér;3;1000;27\nPART-A;Kábel;2;100,50;27'}
    def test_decimal_price(self):
        self.assertEqual(calculate('1000','27','15',1),1461)
        self.assertEqual(calculate('1000','27','15',10),1470)
        self.assertEqual(calculate('100,50','27','0',1),128)
        self.assertEqual(calculate('0','27','15',100),0)
        for args in [('NaN','27','15',1),('-1','27','15',1),('100','101','15',1),('100','27','15',3)]:
            with self.assertRaises(ValueError): calculate(*args)
    def test_import_idempotency(self):
        s,p=invoice_api('/api/invoices/import',self.invoice);self.assertEqual(s,201);self.assertEqual(p['matched'],1);self.assertEqual(p['net_total_huf'],'3201')
        self.assertEqual(invoice_api('/api/invoices/import',self.invoice)[0],200)
        self.assertEqual(invoice_api('/api/invoices/import',{**self.invoice,'csv':self.invoice['csv'].replace('1000','1001')})[0],409)
        self.assertEqual(lookup(self.sku)[1]['quantity'],0);self.net.assert_not_called()
    def test_invalid_csv_atomic(self):
        for raw in ['x;y\n1;2',self.invoice['csv']+'\nX;Bad;0;1;27',self.invoice['csv']+'\nX;Bad;1;NaN;27']:
            self.assertEqual(invoice_api('/api/invoices/import',{**self.invoice,'csv':raw})[0],400)
        self.assertEqual(invoice_api('/api/invoices',{})[1]['items'],[])
    def test_matching_rematch_and_link(self):
        s,p=invoice_api('/api/invoices/import',self.invoice);lid=p['lines'][1]['id']
        _,other=create_product('','Teszt kábel')
        save_details(other['sku'],'Brand','M','PART-A','Kábelek')
        p=invoice_api('/api/invoices/rematch',{'id':p['id']})[1]
        self.assertEqual(p['lines'][1]['sku'],other['sku']);self.assertEqual(p['lines'][1]['match_method'],'mpn')
        p=invoice_api('/api/invoices/link',{'line_id':lid,'code':self.sku})[1]
        self.assertEqual(p['lines'][1]['match_method'],'manual');self.net.assert_not_called()
    def test_price_history_and_conflicts(self):
        _,p=invoice_api('/api/invoices/import',self.invoice);lid=p['lines'][0]['id'];unmatched=p['lines'][1]['id']
        req={'line_id':lid,'markup':'15','step':10}
        self.assertEqual(invoice_api('/api/invoices/price',{**req,'line_id':unmatched})[0],409)
        self.assertEqual(invoice_api('/api/invoices/price',req)[0],201)
        self.assertEqual(invoice_api('/api/invoices/price',req)[0],200)
        self.assertEqual(invoice_api('/api/invoices/price',{**req,'markup':'20'})[0],409)
        self.assertEqual(invoice_api('/api/invoices/link',{'line_id':lid,'code':self.sku})[0],409)
        self.assertEqual(lookup(self.sku)[1]['price']['gross_huf'],1470)
        self.assertEqual(len(invoice_api('/api/prices/history',{'code':self.sku})[1]['items']),1)
        self.assertEqual(lookup(self.sku)[1]['quantity'],0);self.net.assert_not_called()
    def test_ambiguous_mpn(self):
        save_details(self.sku,'A','A','PART-A','')
        _,p=create_product('','B');save_details(p['sku'],'B','B','PART-A','')
        _,invoice=invoice_api('/api/invoices/import',self.invoice)
        self.assertIsNone(invoice['lines'][1]['sku'])
