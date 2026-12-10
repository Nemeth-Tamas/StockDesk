"""Cross-platform advisory process lock. All StockDesk server/restore processes cooperate."""
import os
from pathlib import Path
from contextlib import contextmanager

@contextmanager
def database_lock(database):
    path=Path(str(Path(database).resolve())+'.lock')
    fd=os.open(path,os.O_CREAT|os.O_RDWR,0o600)
    with os.fdopen(fd,'r+b',buffering=0) as f:
        if os.fstat(f.fileno()).st_size==0: f.write(b'\0')
        f.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as e: raise RuntimeError('Database is in use. Stop StockDesk before restoring or starting another instance.') from e
        try: yield
        finally:
            f.seek(0)
            if os.name=='nt': msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else: fcntl.flock(f.fileno(),fcntl.LOCK_UN)
