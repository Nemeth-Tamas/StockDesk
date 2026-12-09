"""Optional live lookup check with manually entered codes, disposable DB."""
import os,tempfile
from pathlib import Path
from unittest.mock import patch
import app
def main():
    app.load_env()
    print('LIVE EAN-DB test: successful uncached requests may spend credits. No real inventory is changed.')
    if input('Type YES to continue: ').strip()!='YES': return
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'STOCKDESK_DB':str(Path(tmp)/'live.sqlite3')}):
        while True:
            code=input('EAN/UPC (empty to finish): ').strip()
            if not code: break
            status,p=app.lookup(code)
            if status!=200:
                print(f'HTTP {status}: {p.get("error")}');continue
            second,q=app.lookup(code)
            good=second==200 and q['source']=='cache' and q['sku']==p['sku'] and q['balance']==p['balance'] and q['quantity']==0
            print(f'{"PASS" if good else "FAIL"} | {p["title"]} | {p["sku"]} | {p["source"]} | {p["elapsed_ms"]} ms | balance {p["balance"]}')
            if not good: raise SystemExit(1)
if __name__=='__main__':
    try: main()
    except (KeyboardInterrupt,EOFError): print('\nLive test stopped.')
