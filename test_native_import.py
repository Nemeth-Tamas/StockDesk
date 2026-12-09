import unittest,os,tempfile
from pathlib import Path
from unittest.mock import patch
from nav_xml import preview
from invoices import parse_csv
from billingo_probe import probe,shape,get_json
from app import invoice_api
SAMPLE=(Path(__file__).parent/'examples'/'nav-test.xml').read_text(encoding='utf-8')
class NavTests(unittest.TestCase):
    def test_preview_discounted_net(self):
        p=preview(SAMPLE)
        self.assertEqual(p['supplier'],'Teszt Szállító')
        self.assertEqual(p['customer_taxpayer_id'],'22222222')
        self.assertEqual(p['rows'][0]['candidate_codes'],['31010105106'])
        self.assertEqual(parse_csv(p['csv']),[('','Genius DX-120 vezetékes egér',3,'1000','27')])
        self.assertEqual(p['net_product_total_huf'],'3000')
        self.assertEqual(p['skipped'][0]['reason'],'SERVICE')
    def test_reject_unsafe_xml(self):
        for raw in ('<!DOCTYPE x [<!ENTITY x "a">]>'+SAMPLE,'<notInvoice/>','<unclosed>'):
            with self.assertRaises(ValueError): preview(raw)
    def test_unsupported_document(self):
        for raw in (SAMPLE.replace('HUF','EUR'),SAMPLE.replace('NORMAL','SIMPLIFIED'),SAMPLE.replace('<invoiceHead>','<invoiceReference/><invoiceHead>'),SAMPLE.replace('false','true')):
            with self.assertRaises(ValueError): preview(raw)
    def test_unsupported_line(self):
        for raw in (SAMPLE.replace('PIECE','PACK'),SAMPLE.replace('<quantity>3','<quantity>1.5'),SAMPLE.replace('3000','3001'),SAMPLE.replace('<vatPercentage>0.27</vatPercentage>','<vatExemption/>')):
            with self.assertRaises(ValueError): preview(raw)
    def test_missing_nature_warning(self):
        p=preview(SAMPLE.replace('<lineNatureIndicator>PRODUCT</lineNatureIndicator>',''))
        self.assertTrue(any('tételjellege' in x for x in p['warnings']))
    def test_confirm_import(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'STOCKDESK_DB':str(Path(tmp)/'test.sqlite3')},clear=True):
            p=preview(SAMPLE)
            self.assertEqual(invoice_api('/api/invoices',{})[1]['items'],[])
            s,data=invoice_api('/api/invoices/import',p)
            self.assertEqual(s,201);self.assertEqual(data['matched'],0);self.assertEqual(data['expected'],3)
            self.assertEqual(invoice_api('/api/invoices/import',p)[0],200)

class BillingoProbeTests(unittest.TestCase):
    def test_probe_read_only(self):
        with patch('billingo_probe.get_json',side_effect=[{'data':[{'id':123,'invoice_number':'PRIVATE'}]}, {'id':123,'partner':{'name':'SECRET'},'total_gross':1270}]) as api:
            r=probe('token')
            self.assertTrue(r['has_detail'])
            self.assertIn('partner.name: str',r['detail_fields'])
            self.assertNotIn('SECRET',str(r));self.assertNotIn('PRIVATE',str(r))
            self.assertEqual([x.args[0] for x in api.call_args_list],['/spendings?page=1&per_page=1','/spendings/123'])
    def test_empty(self):
        with patch('billingo_probe.get_json',return_value={'data':[]}) as api:
            self.assertFalse(probe('token')['has_detail']);api.assert_called_once()
    def test_reject_unknown_endpoint(self):
        with self.assertRaises(ValueError): get_json('/documents','token')
    def test_bad_response(self):
        with patch('billingo_probe.get_json',return_value={'data':[{'id':'123'}]}):
            with self.assertRaises(ValueError): probe('token')
