import io,json,os,tempfile,unittest
from unittest.mock import patch
from urllib.error import HTTPError,URLError
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from contextlib import closing
from app import lookup, valid_gtin, load_env, save_name, catalogue_search, create_product, receive, undo_movement, movement_history, save_details, add_alias, label_jobs, queue_label, finish_label, get_label
from labels import code128_values,barcode_svg
import uuid
CODE='4710268250975'
BODY={'balance':4999,'product':{'barcode':CODE,'titles':{'en':'Example mouse','hu':'Példa egér'},'manufacturer':{'titles':{'en':'Example'}},'categories':[{'id':'1','titles':{'en':'Mice'}}]}}
def response(body=BODY): return io.BytesIO(json.dumps(body).encode())
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.env=patch.dict(os.environ,{'STOCKDESK_DB':str(Path(self.tmp.name)/'cache.sqlite3'),'EANDB_API_TOKEN':'test-jwt'},clear=True);self.env.start();self.addCleanup(self.env.stop)
    def test_gtin(self):
        for c in (CODE,'5397184119709','036000291452','96385074','00012345600012'):self.assertTrue(valid_gtin(c))
        self.assertFalse(valid_gtin('123'))
    def test_live_and_cache(self):
        with patch('app.urlopen',return_value=response()) as req:
            s,p=lookup(CODE);self.assertEqual(s,200);self.assertEqual(p['title'],'Példa egér');self.assertEqual(p['balance'],4999);self.assertEqual(p['source'],'live')
            self.assertEqual(p['brand'],'Example');self.assertEqual(p['categories'][0]['title'],'Mice');self.assertEqual(req.call_args.args[0].full_url,'https://ean-db.com/api/v2/product/'+CODE);self.assertEqual(req.call_args.args[0].get_header('Authorization'),'Bearer test-jwt')
            s,p=lookup('0'+CODE);self.assertEqual(s,200);self.assertEqual(p['source'],'cache');self.assertTrue(p['balance_is_last_known']);req.assert_called_once()
        with patch('app.urlopen') as req: self.assertEqual(lookup(CODE)[1]['source'],'cache');req.assert_not_called()
    def test_missing_token(self):
        os.environ.pop('EANDB_API_TOKEN')
        with patch('app.urlopen') as req:self.assertEqual(lookup(CODE)[0],503);req.assert_not_called()
    def test_invalid(self):
        with patch('app.urlopen') as req:self.assertEqual(lookup('123')[0],400);req.assert_not_called()
    def test_not_found(self):
        err=HTTPError('https://ean-db.com',404,'Not found',{},response({'error':{'code':404}}))
        with patch('app.urlopen',side_effect=err): self.assertEqual(lookup(CODE)[0],404)
        self.assertTrue(err.fp.closed)
        with patch('app.urlopen',return_value=response()): self.assertEqual(lookup(CODE)[0],200)
    def test_auth(self):
        err=HTTPError('https://ean-db.com',403,'Forbidden',{},response({'error':{'description':'JWT expired test-jwt'}}))
        with patch('app.urlopen',side_effect=err):
            s,p=lookup(CODE);self.assertEqual(s,403);self.assertNotIn('test-jwt',p['error']);self.assertIn('JWT expired',p['error'])
        self.assertTrue(err.fp.closed)
    def test_missing_optional(self):
        with patch('app.urlopen',return_value=response({'product':{'barcode':CODE,'titles':{'fr':'Souris'},'manufacturer':None,'categories':None}})):
            s,p=lookup(CODE);self.assertEqual(s,200);self.assertEqual(p['title'],'Souris');self.assertIsNone(p['brand']);self.assertEqual(p['categories'],[])
    def test_mismatch(self):
        with patch('app.urlopen',return_value=response({'product':{'barcode':'5397184119709','titles':{'en':'Wrong'}}})): self.assertEqual(lookup(CODE)[0],502)
    def test_network_failure(self):
        with patch('app.urlopen',side_effect=URLError('offline')) as req:self.assertEqual(lookup(CODE)[0],502);req.assert_called_once()
    def test_concurrent(self):
        with patch('app.urlopen',return_value=response()) as req, ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lookup,[CODE]*4));self.assertEqual([r[0] for r in results],[200]*4);self.assertEqual(sum(r[1]['source']=='live' for r in results),1);req.assert_called_once()
    def test_dotenv(self):
        p=Path(self.tmp.name)/'.env'
        p.write_text('# example\nEANDB_API_TOKEN="file-token"\nSTOCKDESK_PORT=18787\nUNRELATED=ignored\n',encoding='utf-8-sig')
        load_env(p)
        self.assertEqual(os.environ['EANDB_API_TOKEN'],'test-jwt')
        self.assertEqual(os.environ['STOCKDESK_PORT'],'18787')
        self.assertNotIn('UNRELATED',os.environ)
        os.environ.pop('EANDB_API_TOKEN');load_env(p)
        self.assertEqual(os.environ['EANDB_API_TOKEN'],'file-token')
    def test_edit_persists_without_lookup(self):
        with patch('app.urlopen',return_value=response()) as req:
            self.assertEqual(lookup(CODE)[1]['name_hu_state'],'provider')
            s,p=save_name(CODE,'Saját magyar egér')
            self.assertEqual(s,200);self.assertEqual(p['name_hu_state'],'approved')
            s,p=lookup('0'+CODE)
            self.assertEqual(p['title'],'Példa egér');self.assertEqual(p['name_hu'],'Saját magyar egér')
            self.assertEqual(p['balance'],4999);req.assert_called_once()
            s,p=catalogue_search('MAGYAR')
            self.assertEqual(p['count'],1);self.assertEqual(p['items'][0]['name_hu'],'Saját magyar egér')
            self.assertEqual(catalogue_search('missing')[1]['count'],0)
    def test_old_cache_migration(self):
        import sqlite3
        with closing(sqlite3.connect(os.environ['STOCKDESK_DB'])) as db, db:
            db.execute('CREATE TABLE products (gtin_key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at TEXT DEFAULT CURRENT_TIMESTAMP)')
            db.execute('INSERT INTO products(gtin_key,payload) VALUES (?,?)',(CODE.zfill(14),json.dumps({'barcode':CODE,'title':'Genius Wired Mouse DX-110','brand':'Genius','provider':'EAN-DB','categories':[],'related_brands':[]})))
        with patch('app.urlopen') as req:
            s,p=lookup(CODE);self.assertEqual(s,200);self.assertEqual(p['name_hu'],'Genius vezetékes egér DX-110');self.assertEqual(p['name_hu_state'],'suggested')
            self.assertEqual(save_name(CODE,'Genius DX-110 vezetékes egér')[0],200)
            self.assertEqual(lookup(CODE)[1]['name_hu_state'],'approved');req.assert_not_called()
    def test_name_validation(self):
        with patch('app.urlopen') as req:
            self.assertEqual(save_name(CODE,'')[0],400)
            self.assertEqual(save_name(CODE,'Új egér')[0],404)
            self.assertEqual(save_name('bad code','egér')[0],400)
            req.assert_not_called()
    def test_manual_product(self):
        with patch('app.urlopen') as req:
            s,p=create_product(CODE,'Teszt egér','Teszt')
            self.assertEqual(s,201);self.assertEqual(p['quantity'],0);self.assertEqual(p['sku'],'SD-000001')
            self.assertEqual(create_product('0'+CODE,'Duplikált')[0],409)
            self.assertEqual(create_product('123','Hibás')[0],400)
            self.assertEqual(lookup(p['sku'])[1]['name_hu'],'Teszt egér')
            self.assertEqual(catalogue_search(p['sku'])[1]['count'],1)
            req.assert_not_called()
    def test_receive_and_undo(self):
        with patch('app.urlopen',return_value=response()) as req:
            event=str(uuid.uuid4())
            s,p=receive(CODE,event)
            self.assertEqual(s,201);self.assertEqual(p['quantity'],1)
            sku=p['sku'];mid=p['movement_id']
            self.assertEqual(receive(sku,event)[1]['quantity'],1)
            self.assertEqual(receive('5397184119709',event)[0],409)
            self.assertEqual(receive('0'+CODE,str(uuid.uuid4()))[1]['quantity'],2)
            self.assertEqual(lookup(sku)[1]['quantity'],2)
            s,p=undo_movement(mid);self.assertEqual(s,201);self.assertEqual(p['quantity'],1)
            self.assertEqual(undo_movement(mid)[1]['quantity'],1)
            self.assertTrue(receive(CODE,event)[1]['undone'])
            self.assertEqual(len(movement_history()[1]['items']),3)
            self.assertEqual(undo_movement(p['movement_id'])[0],404)
            req.assert_called_once()
    def test_receive_invalid(self):
        with patch('app.urlopen') as req:
            self.assertEqual(receive(CODE,'bad')[0],400)
            self.assertEqual(receive('123',str(uuid.uuid4()))[0],400)
            self.assertEqual(receive('SD-999999',str(uuid.uuid4()))[0],404)
            self.assertEqual(movement_history()[1]['items'],[])
            req.assert_not_called()
    def test_receive_unknown(self):
        err=HTTPError('https://ean-db.com',404,'Not found',{},response({'error':{'code':404}}))
        with patch('app.urlopen',side_effect=err):
            self.assertEqual(receive(CODE,str(uuid.uuid4()))[0],404)
            self.assertEqual(movement_history()[1]['items'],[])
    def test_concurrent_receive_replay(self):
        create_product(CODE,'Teszt')
        event=str(uuid.uuid4())
        with patch('app.urlopen') as req, ThreadPoolExecutor(max_workers=4) as pool:
            result=list(pool.map(lambda _:receive(CODE,event),range(4)))
            self.assertEqual(sorted(s for s,p in result),[200,200,200,201])
            self.assertEqual(lookup(CODE)[1]['quantity'],1)
            req.assert_not_called()
    def test_concurrent_distinct_scans(self):
        create_product(CODE,'Teszt')
        with patch('app.urlopen') as req, ThreadPoolExecutor(max_workers=4) as pool:
            result=list(pool.map(lambda _:receive(CODE,str(uuid.uuid4())),range(4)))
            self.assertEqual([s for s,p in result],[201]*4)
            self.assertEqual(lookup(CODE)[1]['quantity'],4)
            req.assert_not_called()
    def test_details_and_alias(self):
        with patch('app.urlopen') as req:
            _,p=create_product(CODE,'Teszt egér','Genius')
            sku=p['sku']
            self.assertEqual(save_details(sku,'Genius','DX-120','31010105106','Egerek')[0],200)
            self.assertEqual(add_alias(sku,'CELL-123')[0],200)
            self.assertEqual(add_alias(sku,'5397184119709')[0],200)
            self.assertEqual(lookup('cell-123')[1]['model'],'DX-120')
            self.assertEqual(lookup('5397184119709')[1]['sku'],sku)
            self.assertEqual(create_product('5397184119709','Másik')[0],409)
            self.assertEqual(add_alias(sku,'SD-999999')[0],400)
            self.assertEqual(catalogue_search('DX-120')[1]['count'],1)
            self.assertEqual(receive('CELL-123',str(uuid.uuid4()))[1]['quantity'],1)
            req.assert_not_called()
    def test_no_barcode(self):
        with patch('app.urlopen') as req:
            s,p=create_product('','Teszt kábel')
            self.assertEqual(s,201);self.assertIsNone(p['barcode'])
            sku=p['sku'];self.assertEqual(save_name(sku,'USB kábel')[0],200)
            self.assertEqual(receive(sku,str(uuid.uuid4()))[1]['quantity'],1)
            self.assertEqual(lookup(sku)[1]['name_hu'],'USB kábel')
            req.assert_not_called()
    def test_label_queue(self):
        _,p=create_product(CODE,'Teszt & egér')
        event=str(uuid.uuid4())
        _,movement=receive(CODE,event)
        receive(CODE,event)
        self.assertEqual(label_jobs()[1]['pending'],1)
        jid=label_jobs()[1]['items'][0]['id']
        status,page=get_label(jid,50,30)
        self.assertEqual(status,200);self.assertIn('Teszt &amp; egér',page);self.assertIn('<svg',page)
        self.assertEqual(get_label(jid,0,30)[0],400)
        self.assertEqual(undo_movement(movement['movement_id'])[0],201)
        self.assertEqual(label_jobs()[1]['pending'],0)
        self.assertEqual(get_label(jid,50,30)[0],404)
        e=str(uuid.uuid4());s,p=queue_label(CODE,e)
        self.assertEqual(s,201);self.assertEqual(queue_label(CODE,e)[1]['id'],p['id'])
        self.assertEqual(finish_label(p['id'],'printed')[0],200)
        self.assertEqual(finish_label(p['id'],'printed')[0],200)
        self.assertEqual(finish_label(p['id'],'cancelled')[0],409)
        self.assertEqual(lookup(CODE)[1]['quantity'],0)
    def test_code128(self):
        self.assertEqual(code128_values('SD-000001'),[104,51,36,13,16,16,16,16,16,17,75,106])
        self.assertIn('shape-rendering="crispEdges"',barcode_svg('SD-000001'))
if __name__=='__main__':unittest.main()

