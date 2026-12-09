import unittest,copy
import test_billingo as fixture
DETAIL=fixture.DETAIL
CODE=fixture.CODE
from app import billingo_api,invoice_api,create_product,lookup

class SupplierMemoryTests(unittest.TestCase):
    def setUp(self):
        # Reuse isolated fixture setup, not inherited tests.
        fixture.BillingoImportTests.setUp(self)
        self.api.return_value['partner']['id']=17
        _,p=create_product(CODE,'Egér');self.sku=p['sku']
    def fetch(self):
        s,p=billingo_api('/api/billingo/preview',{'id':self.api.return_value['id']})
        self.assertEqual(s,200);return p
    def import_line(self,code='',remember=False):
        p=self.fetch()
        return billingo_api('/api/billingo/import',{'id':p['id'],'fingerprint':p['fingerprint'],'selection':[{'position':1,'code':code,'remember':remember}]})
    def next_invoice(self,partner=17,org=42):
        d=copy.deepcopy(DETAIL);d['id']=124;d['invoice_number']='B-2';d['partner']['id']=partner;d['organization_id']=org
        self.api.return_value=d
    def test_confirmed_memory_only(self):
        s,p=self.import_line(self.sku,True);self.assertEqual(s,201)
        self.assertEqual(p['lines'][0]['memory_suggestion']['sku'],self.sku)
        self.next_invoice();p=self.fetch()
        self.assertEqual(p['rows'][0]['memory_suggestion']['sku'],self.sku)
        self.assertEqual(lookup(self.sku)[1]['quantity'],0)
    def test_no_opt_in(self):
        self.assertEqual(self.import_line(self.sku)[0],201)
        self.next_invoice();self.assertIsNone(self.fetch()['rows'][0]['memory_suggestion'])
    def test_scope_and_exact_description(self):
        self.import_line(self.sku,True)
        self.next_invoice(partner=18);self.assertIsNone(self.fetch()['rows'][0]['memory_suggestion'])
        self.next_invoice(org=43);self.assertIsNone(self.fetch()['rows'][0]['memory_suggestion'])
        self.next_invoice();self.api.return_value['items'][0]['name']='Genius egér Pro'
        self.assertIsNone(self.fetch()['rows'][0]['memory_suggestion'])
    def test_manual_link_and_forget(self):
        s,p=self.import_line();self.assertEqual(s,201);lid=p['lines'][0]['id']
        s,p=invoice_api('/api/invoices/link',{'line_id':lid,'code':self.sku,'remember':True})
        self.assertEqual(s,200);self.assertEqual(p['lines'][0]['memory_suggestion']['sku'],self.sku)
        s,p=invoice_api('/api/invoices/forget-memory',{'line_id':lid})
        self.assertEqual(s,200);self.assertIsNone(p['lines'][0]['memory_suggestion'])
        self.assertEqual(p['lines'][0]['sku'],self.sku)
    def test_conflict_does_not_replace(self):
        self.import_line(self.sku,True);self.next_invoice()
        _,other=create_product('5397184119709','Másik')
        self.assertEqual(self.import_line(other['sku'],True)[0],409)
        self.assertEqual(self.fetch()['rows'][0]['memory_suggestion']['sku'],self.sku)
        self.assertEqual(len(invoice_api('/api/invoices',{})[1]['items']),1)
    def test_missing_partner(self):
        del self.api.return_value['partner']['id']
        self.assertFalse(self.fetch()['can_remember'])
        self.assertEqual(self.import_line(self.sku,True)[0],409)
        self.assertEqual(self.import_line(self.sku,False)[0],201)
    def test_memory_requires_local_product(self):
        self.assertEqual(self.import_line('5397184119709',True)[0],409)
        self.assertEqual(invoice_api('/api/invoices',{})[1]['items'],[])
