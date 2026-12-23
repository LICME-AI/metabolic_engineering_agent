"""Opt-in bounded authenticated readback, with no external model requests."""
import argparse,json,time
from pathlib import Path
from dotenv import dotenv_values
import httpx


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--config',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args();values=dotenv_values(args.config)
    account=json.loads((Path(values['DATA_DIR'])/'server/admin-credentials.json').read_bytes());result={};timings={}
    with httpx.Client(base_url=values['PUBLIC_BASE_URL'],trust_env=False,timeout=45) as c:
        assert c.get('/api/library/browse').status_code==401
        c.post('/api/auth/login',json=account).raise_for_status();r=c.get('/api/knowledge/release');r.raise_for_status();bundle=r.json();c.headers['X-Knowledge-Release']=bundle['release_id']
        def get(name,path,params=None):
            started=time.monotonic();r=c.get(path,params=params);r.raise_for_status();timings[name]={'seconds':round(time.monotonic()-started,3),'bytes':len(r.content)}
            assert r.headers['X-Knowledge-Release']==bundle['release_id'];return r.json()
        full=get('all','/api/library/browse');assert full['records']['total']==bundle['records'];assert full['papers']['total']==bundle['papers'];assert len(full['records']['items'])<=20
        second=get('page2','/api/library/browse',{'record_offset':20});assert not {x['record_id'] for x in full['records']['items']}&{x['record_id'] for x in second['records']['items']}
        featured=get('featured','/api/library/browse',{'featured':'true'});assert featured['records']['total']==66;assert featured['papers']['total']==24
        absent=get('absent','/api/library/browse',{'q':'zz_test_no_such_biological_entity_7bd19'});assert absent['records']['total']==0 and not absent['source_hits']
        identity=full['records']['items'][0]['record_id'];record=get('detail','/api/library/record/'+identity);assert record['record_id']==identity;assert len(record['original_sha256'])==64
        assert record['_knowledge_release_id']==bundle['release_id'];assert c.get('/api/library/browse',params={'limit':10000}).status_code==422
        result={'passed':True,'release_id':bundle['release_id'],'counts':full['overview']['counts'],'timings':timings,'model_calls':0}
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
