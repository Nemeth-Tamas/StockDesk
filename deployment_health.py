"""Container-only health probe. No credentials sent and no external network."""
import os,json
from http.client import HTTPConnection
from urllib.parse import urlsplit
from app import load_env
from security import Config

def main():
    load_env()
    port=int(os.environ.get('STOCKDESK_PORT','18787'))
    cfg=Config(os.environ.get('STOCKDESK_HOST','127.0.0.1'),port)
    c=HTTPConnection('127.0.0.1',port,timeout=3)
    try:
        c.request('GET','/health',headers={'Host':urlsplit(cfg.origin).netloc})
        with c.getresponse() as r:
            return 0 if r.status==200 and json.loads(r.read()).get('status')=='ok' else 1
    finally: c.close()
if __name__=='__main__':
    try: raise SystemExit(main())
    except (ValueError,OSError): raise SystemExit(1)
