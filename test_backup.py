import os,tempfile,unittest,uuid,sqlite3,json,subprocess,sys
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
import app,backup
from db_lock import database_lock

class BackupTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.db=self.root/'live.sqlite3'
        env=patch.dict(os.environ,{'STOCKDESK_DB':str(self.db)},clear=True);env.start();self.addCleanup(env.stop)
        net=patch('app.urlopen',side_effect=AssertionError('Network forbidden'));net.start();self.addCleanup(net.stop)
        _,p=app.create_product('','Teszt');self.sku=p['sku']
        app.receive(self.sku,str(uuid.uuid4()))
    def make(self): return backup.create(self.db,self.root/'backups')
    def test_sync_file_preserves_contents(self):
        path=self.root/'flush-test.bin'
        data=b'\x00StockDesk\xff'
        path.write_bytes(data)
        backup.sync_file(path)
        self.assertEqual(path.read_bytes(),data)
    def test_flush_failure_does_not_publish_backup(self):
        before=backup.hash_file(self.db)
        with patch('backup.os.fsync',side_effect=OSError('simulated flush failure')):
            with self.assertRaises(OSError): self.make()
        self.assertEqual(backup.hash_file(self.db),before)
        self.assertEqual(list((self.root/'backups').iterdir()),[])
    def test_roundtrip(self):
        b=self.make();m=backup.verify(b)
        self.assertEqual(m['tables']['movements'],1)
        app.receive(self.sku,str(uuid.uuid4()))
        r=backup.restore(b,self.db,True)
        self.assertEqual(app.lookup(self.sku)[1]['quantity'],1)
        self.assertEqual(app.label_jobs()[1]['pending'],1)
        self.assertEqual(backup.inspect(r['previous'])['movements'],2)
    def test_online_wal(self):
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute("INSERT INTO settings VALUES ('committed','yes')");writer.commit()
            writer.execute("INSERT INTO settings VALUES ('uncommitted','no')")
            b=self.make()
            with closing(backup.readonly(b/'database.sqlite3')) as snap:
                self.assertEqual(snap.execute("SELECT value FROM settings WHERE key='committed'").fetchone(),('yes',))
                self.assertIsNone(snap.execute("SELECT value FROM settings WHERE key='uncommitted'").fetchone())
            writer.rollback()
    def test_tamper(self):
        b=self.make();p=b/'database.sqlite3'
        with p.open('ab') as f:f.write(b'bad')
        with self.assertRaises(ValueError): backup.verify(b)
        before=backup.hash_file(self.db)
        with self.assertRaises(ValueError): backup.restore(b,self.db,True)
        self.assertEqual(backup.hash_file(self.db),before)
    def test_refuse_overwrite_and_restore_new(self):
        b=self.make()
        with self.assertRaises(ValueError): backup.restore(b,self.db)
        new=self.root/'new.sqlite3';r=backup.restore(b,new)
        self.assertIsNone(r['previous']);self.assertEqual(backup.hash_file(new),backup.hash_file(b/'database.sqlite3'))
    def test_running_lock(self):
        b=self.make()
        with database_lock(self.db):
            with self.assertRaises(RuntimeError):backup.restore(b,self.db,True)
            backup.verify(self.make())
        backup.restore(b,self.db,True)
    def test_cross_process_lock(self):
        with database_lock(self.db):
            result=subprocess.run([sys.executable,'-c','from db_lock import database_lock; import sys; database_lock(sys.argv[1]).__enter__()',str(self.db)],capture_output=True,timeout=15)
            self.assertNotEqual(result.returncode,0)
    def test_sidecar_guard(self):
        b=self.make();p=Path(str(self.db)+'-wal');p.touch()
        try:
            with self.assertRaises(ValueError): backup.restore(b,self.db,True)
        finally:p.unlink()
    def test_missing_and_foreign_db(self):
        with self.assertRaises(ValueError): backup.create(self.root/'missing.sqlite3',self.root/'backups')
        other=self.root/'other.sqlite3'
        with closing(sqlite3.connect(other)) as db: db.execute('CREATE TABLE other(x)')
        with self.assertRaises(ValueError): backup.create(other,self.root/'backups')
        self.assertFalse(any((self.root/'backups').iterdir()))
