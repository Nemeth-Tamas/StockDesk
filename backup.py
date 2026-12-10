"""Verified SQLite snapshots and offline restore. No HTTP endpoints or API credentials."""
import argparse,hashlib,json,os,shutil,sqlite3,tempfile,time,uuid
from pathlib import Path
from datetime import datetime,timezone
from contextlib import closing
from db_lock import database_lock

TABLES=set('products settings local_names product_ids movements product_details barcode_aliases label_jobs supplier_invoices supplier_lines price_history receipt_allocations invoice_supplier_identity supplier_product_memory billingo_imports pricing_policies price_metadata stock_sales sale_returns active_sales stock_counts count_units count_losses opening_batches opening_units'.split())
FORMAT=1

def readonly(path):
    path=Path(path).resolve()
    if not path.is_file(): raise ValueError('Database file does not exist.')
    return sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=10)

def hash_file(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()

def inspect(path):
    with closing(readonly(path)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]: raise ValueError('SQLite integrity check failed.')
        if db.execute('PRAGMA foreign_key_check').fetchone() is not None: raise ValueError('Foreign-key check failed.')
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not TABLES<=tables: raise ValueError('Not a complete StockDesk M8 database; initialize/upgrade it first.')
        return {name:db.execute('SELECT COUNT(*) FROM '+name).fetchone()[0] for name in sorted(TABLES)}

def sync_file(path):
    # Windows _commit requires a writable descriptor. r+b never truncates.
    with Path(path).open('r+b') as f: os.fsync(f.fileno())

def sync_dir(path):
    if os.name!='nt':
        fd=os.open(path,os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)

def stamp():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:12]

def ensure_standalone(path):
    for suffix in ('-wal','-shm','-journal'):
        if Path(str(path)+suffix).exists(): raise ValueError('SQLite sidecar present; stop writers and resolve recovery before proceeding.')

def create(source,root):
    source=Path(source).resolve();root=Path(root).resolve()
    if not source.is_file(): raise ValueError('Source database does not exist.')
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    tag=stamp();final=root/('stockdesk-'+tag)
    stage=Path(tempfile.mkdtemp(prefix='.partial-',dir=root))
    try:
        snap=stage/'database.sqlite3'
        deadline=time.monotonic()+120
        def progress(status,remaining,total):
            if time.monotonic()>deadline: raise TimeoutError('SQLite backup deadline exceeded.')
        with closing(readonly(source)) as src, closing(sqlite3.connect(snap)) as dest:
            src.backup(dest,pages=128,progress=progress,sleep=0.1)
            dest.execute('PRAGMA journal_mode=DELETE')
        ensure_standalone(snap)
        counts=inspect(snap)
        manifest={'format':FORMAT,'created_at':datetime.now(timezone.utc).isoformat(),'sha256':hash_file(snap),'bytes':snap.stat().st_size,'tables':counts}
        (stage/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
        sync_file(snap);sync_file(stage/'manifest.json');sync_dir(stage)
        stage.rename(final);sync_dir(root)
        return final
    finally:
        if stage.exists(): shutil.rmtree(stage)

def verify(bundle):
    bundle=Path(bundle).resolve()
    snap=bundle/'database.sqlite3';meta=bundle/'manifest.json'
    if not snap.is_file() or not meta.is_file() or meta.stat().st_size>100000: raise ValueError('Incomplete backup bundle.')
    ensure_standalone(snap)
    m=json.loads(meta.read_text(encoding='utf-8'))
    if not isinstance(m,dict) or m.get('format')!=FORMAT or m.get('bytes')!=snap.stat().st_size or m.get('sha256')!=hash_file(snap):
        raise ValueError('Backup checksum, size or format mismatch.')
    if inspect(snap)!=m.get('tables'): raise ValueError('Backup table counts do not match.')
    return m

def restore(bundle,target,replace=False):
    bundle=Path(bundle).resolve();target=Path(target).resolve()
    if target==bundle/'database.sqlite3': raise ValueError('Cannot restore over the backup itself.')
    if not target.parent.is_dir(): raise ValueError('Target directory does not exist.')
    with database_lock(target):
        ensure_standalone(target)
        if target.exists() and not replace: raise ValueError('Target already exists; explicit --replace required.')
        m=verify(bundle)
        fd,name=tempfile.mkstemp(prefix='.restore-',dir=target.parent);os.close(fd);stage=Path(name)
        preserved=None
        try:
            shutil.copyfile(bundle/'database.sqlite3',stage)
            if hash_file(stage)!=m['sha256'] or inspect(stage)!=m['tables']: raise ValueError('Staged restore verification failed.')
            sync_file(stage)
            if target.exists():
                preserved=target.with_name(target.name+'.before-restore-'+stamp()+'.sqlite3')
                with target.open('rb') as src, preserved.open('xb') as dst:
                    shutil.copyfileobj(src,dst);dst.flush();os.fsync(dst.fileno())
                if hash_file(preserved)!=hash_file(target): raise ValueError('Previous database preservation failed.')
                sync_dir(target.parent)
            ensure_standalone(target)
            os.replace(stage,target);sync_dir(target.parent)
            return {'target':str(target),'previous':str(preserved) if preserved else None,'sha256':m['sha256']}
        finally:
            if stage.exists(): stage.unlink()

def main():
    from app import load_env,DB
    load_env()
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',default=os.environ.get('STOCKDESK_DB',str(DB)))
    sub=p.add_subparsers(dest='command',required=True)
    c=sub.add_parser('create');c.add_argument('--directory',default='/backups' if os.name!='nt' else 'backups')
    v=sub.add_parser('verify');v.add_argument('bundle')
    r=sub.add_parser('restore');r.add_argument('bundle');r.add_argument('--replace',action='store_true');r.add_argument('--confirm-offline',action='store_true')
    a=p.parse_args()
    try:
        if a.command=='create': print(create(a.db,a.directory))
        elif a.command=='verify': print(json.dumps(verify(a.bundle),indent=2))
        else:
            if not a.confirm_offline: raise ValueError('Stop all writers, then supply --confirm-offline.')
            print(json.dumps(restore(a.bundle,a.db,a.replace),indent=2))
    except (ValueError,OSError,RuntimeError,sqlite3.Error) as e:
        p.exit(1,'Backup operation failed: '+str(e)+'\n')
if __name__=='__main__': main()
