"""Read-only Billingo v3 capability probe. No invoice or stock writes.
Only prints field paths, not account values. No redirects, no raw error bodies.
"""
import json,os,sys
from getpass import getpass
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError

BASE='https://api.billingo.hu/v3'
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl): return None

def get_json(path,key):
    if path!='/spendings?page=1&per_page=1' and not (path.startswith('/spendings/') and path[11:].isdigit()):
        raise ValueError('Unsupported endpoint')
    if not key or '\r' in key or '\n' in key: raise ValueError('Invalid API key')
    req=Request(BASE+path,headers={'Accept':'application/json','X-API-KEY':key,'User-Agent':'StockDesk-capability-probe/1'},method='GET')
    try:
        with build_opener(NoRedirect()).open(req,timeout=15) as response:
            raw=response.read(2000001)
            if len(raw)>2000000: raise ValueError('Response too large')
            return json.loads(raw)
    except HTTPError as e:
        with e: raise ValueError('Billingo HTTP '+str(e.code)+' (check access and API plan).') from None
    except (URLError,TimeoutError,OSError) as e:
        raise ValueError('Billingo connection failed.') from None

def shape(value,prefix='',depth=0):
    if depth>7: return [prefix+': nested']
    if isinstance(value,dict):
        result=[]
        for k,v in sorted(value.items()):
            # Field names normally come from a fixed API schema.
            if not isinstance(k,str) or len(k)>60 or not k.replace('_','').isalnum(): continue
            result.extend(shape(v,prefix+'.'+k if prefix else k,depth+1))
        return result or [prefix+': object']
    if isinstance(value,list):
        return shape(value[0],prefix+'[]',depth+1) if value else [prefix+'[]: empty']
    return [prefix+': '+type(value).__name__]

def probe(key):
    result=get_json('/spendings?page=1&per_page=1',key)
    if not isinstance(result,dict) or not isinstance(result.get('data'),list): raise ValueError('Unexpected spending list schema.')
    report={'list_fields':shape(result),'detail_fields':[],'has_detail':False}
    if result['data']:
        item=result['data'][0]
        if not isinstance(item,dict) or type(item.get('id')) is not int or item['id']<=0: raise ValueError('Unexpected spending ID.')
        detail=get_json('/spendings/'+str(item['id']),key)
        if not isinstance(detail,dict): raise ValueError('Unexpected detail schema.')
        report['detail_fields']=shape(detail);report['has_detail']=True
    return report

def main():
    from app import load_env
    load_env()
    print('Read-only Billingo API probe. Makes at most two GET requests; prints schema only.')
    if input('Type YES to continue: ').strip()!='YES': return
    key=os.environ.get('BILLINGO_API_KEY','').strip() or getpass('Billingo v3 API key: ').strip()
    if not key: raise ValueError('No API key supplied.')
    result=probe(key)
    print(json.dumps(result,indent=2,ensure_ascii=False))
    if not result['has_detail']: print('No spending records found in this page.')
    print('Inspect the detail schema for actual line items; headers alone are not sufficient for inventory.')

if __name__=='__main__':
    try: main()
    except (KeyboardInterrupt,EOFError): print('\nProbe stopped.')
    except ValueError as e: print(str(e));sys.exit(1)
