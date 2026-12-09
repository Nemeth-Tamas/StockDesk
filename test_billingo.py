import os,tempfile,unittest,copy
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from app import billingo_api,invoice_api,create_product,lookup
from billingo import preview,prepare_import,vat_rate,list_spendings
CODE='4710268250975'
DETAIL={'id':123,'organization_id':42,'partner':{'name':'Teszt','account_number':'PRIVATE'},'invoice_number':'B-1','invoice_date':'2026-12-09','currency':'HUF','total_gross':3810,'items':[{'name':'Genius egér','unit':'db','quantity':3,'net_price':3000,'net_unit_price':1100,'vat':'27%'},{'name':'Szállítás','unit':'alkalom','quantity':1,'net_price':500,'vat':'27%'}]}
class BillingoImportTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{'STOCKDESK_DB':str(Path(tmp.name)/'test.sqlite3'),'BILLINGO_API_KEY':'mock'},clear=True);env.start();self.addCleanup(env.stop)
        net=patch('app.urlopen',side_effect=AssertionError('EAN network forbidden'));net.start();self.addCleanup(net.stop)
        api=patch('billingo.get_json',return_value=copy.deepcopy(DETAIL));self.api=api.start();self.addCleanup(api.stop)
    def test_preview_no_writes(self):
        s,p=billingo_api('/api/billingo/preview',{'id':123})
        self.assertEqual(s,200);self.assertEqual(p['rows'][0]['net_unit_huf'],'1000')
        self.assertFalse(p['rows'][1]['eligible']);self.assertNotIn('PRIVATE',str(p))
        self.assertEqual(invoice_api('/api/invoices',{})[1]['items'],[])
    def test_list_paging(self):
        self.api.return_value={'data':[DETAIL],'last_page':4}
        s,p=billingo_api('/api/billingo/list',{'page':'2','q':'A&B'})
        self.assertEqual(s,200);self.assertEqual(p['last_page'],4)
        self.api.assert_called_once_with('/spendings?page=2&per_page=25&q=A%26B')
    def test_import_idempotent(self):
        _,product=create_product(CODE,'Egér')
        _,p=billingo_api('/api/billingo/preview',{'id':123})
        data={'id':123,'fingerprint':p['fingerprint'],'selection':[{'position':1,'code':CODE}]}
        s,invoice=billingo_api('/api/billingo/import',data);self.assertEqual(s,201)
        self.assertEqual(invoice['matched'],1);self.assertEqual(invoice['expected'],3)
        self.assertEqual(billingo_api('/api/billingo/import',data)[0],200)
        self.assertEqual(billingo_api('/api/billingo/import',{**data,'selection':[{'position':1,'code':''}]})[0],409)
        self.assertEqual(lookup(product['sku'])[1]['quantity'],0)
        self.assertEqual(billingo_api('/api/billingo/preview',{'id':123})[1]['local_invoice_id'],invoice['id'])
    def test_changed_preview(self):
        p=preview(123);self.api.return_value['items'][0]['net_price']=3300
        self.assertEqual(billingo_api('/api/billingo/import',{'id':123,'fingerprint':p['fingerprint'],'selection':[{'position':1}]})[0],409)
        self.assertEqual(invoice_api('/api/invoices',{})[1]['items'],[])
    def test_invalid_selection(self):
        p=preview(123)
        for selection in ([],[{'position':2}],[{'position':3}],[{'position':1},{'position':1}]):
            with self.assertRaises(ValueError): prepare_import(p,selection)
    def test_unsupported_currency(self):
        self.api.return_value['currency']='EUR'
        self.assertEqual(billingo_api('/api/billingo/preview',{'id':123})[0],400)
    def test_vat_and_quantity(self):
        self.assertEqual(vat_rate('27%'),'27');self.assertEqual(vat_rate('0'),'0')
        for v in ('AAM','0.27','FAD','101%'):
            with self.assertRaises(ValueError): vat_rate(v)
        self.api.return_value['items'][0]['quantity']=Decimal('1.5')
        self.assertFalse(preview(123)['rows'][0]['eligible'])
    def test_conflicting_existing_invoice(self):
        p=preview(123)
        invoice_api('/api/invoices/import',{'supplier':'Teszt','number':'B-1','issued':'2026-12-09','csv':'code;name;quantity;net_unit_huf;vat_percent\n;Más;1;20;27'})
        self.assertEqual(billingo_api('/api/billingo/import',{'id':123,'fingerprint':p['fingerprint'],'selection':[{'position':1}]})[0],409)
    def test_status(self):
        self.assertTrue(billingo_api('/api/billingo/status',{})[1]['configured'])
        with patch.dict(os.environ,{'BILLINGO_API_KEY':''}):
            self.assertFalse(billingo_api('/api/billingo/status',{})[1]['configured'])
        self.api.assert_not_called()
