"""Prepare small fixed inputs for an entity-version rebuild; never advance production."""
import argparse,hashlib,json,os,re,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'metabolic-agent/backend'))
from release_tools.artifacts import private_config
from app.neo4j.publication import signed_manifest
from app.knowledge.releases.store import private_json


def main():
    p=argparse.ArgumentParser();p.add_argument('--source-config',type=Path,required=True);p.add_argument('--pointer',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--featured-manifest',type=Path);args=p.parse_args()
    values=private_config(args.source_config);raw=args.pointer.read_bytes();pointer=json.loads(raw)
    if pointer.get('state')!='accepted_effective_knowledge_graph':raise ValueError('Use a formally published pointer')
    entity=signed_manifest(pointer['entity_extension'],'entity_identity_extension_v1');quality=signed_manifest(pointer['quality_extension'],'kg_quality_v2')
    if entity['base_quality_descriptor']!=pointer['quality_extension']:raise ValueError('Published entity/scientific pair differs')
    profile_raw=Path(values['CORPUS_PROFILE']).read_bytes();profile=json.loads(profile_raw)
    if profile['pins']['quality_release']!=quality['release_id']:raise ValueError('Scientific baseline migration is separate')
    pointer_sha=hashlib.sha256(raw).hexdigest()
    if profile['pins']['entity_release']!=entity['release_id'] or profile['pins']['pointer_sha256']!=pointer_sha:
        profile['pins'].update(entity_release=entity['release_id'],pointer_sha256=pointer_sha)
        profile_raw=json.dumps(profile,sort_keys=True,ensure_ascii=False,indent=2).encode()+b'\n'
    if args.featured_manifest:
        previous=json.loads(args.featured_manifest.read_bytes())
        if previous['versions']['quality_release']!=quality['release_id']:raise ValueError('Featured selection belongs to another baseline')
        with sqlite3.connect(Path(previous['database']).as_uri()+'?mode=ro',uri=True) as db:ids=[row[0] for row in db.execute('SELECT rid FROM records WHERE featured=1 ORDER BY rid')]
    else:
        from sqlalchemy import create_engine,text
        if 'default_transaction_read_only' not in values.get('DATABASE_URL',''):raise ValueError('Use a read-only featured source')
        schema=values['DEMO_KB_SCHEMA']
        if not re.fullmatch(r'demo_[a-z0-9_]{1,57}',schema):raise ValueError('Featured schema is not supported')
        engine=create_engine(values['DATABASE_URL'])
        try:
            with engine.connect() as db:ids=[row[0] for row in db.execute(text('SELECT coalesce(original_record_id,record_id) FROM "'+schema+'".kb_records ORDER BY record_id'))]
        finally:engine.dispose()
    args.output.mkdir(parents=True,exist_ok=False,mode=0o700)
    for name,data in [('pointer.json',raw),('profile.json',profile_raw)]:
        path=args.output/name;fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as f:f.write(data)
    source=json.loads(Path(pointer['quality_extension']['config_path']).read_bytes())
    private_json(args.output/'build.json',{'pointer':str((args.output/'pointer.json').resolve()),'profile':str((args.output/'profile.json').resolve()),'input_project':source['input_project'],'featured_ids':ids})
    print(json.dumps({'inputs_prepared':True,'entity_release':entity['release_id'],'quality_release':quality['release_id'],'featured_records':len(ids),'production_changed':False}))

if __name__=='__main__':
    try:main()
    except Exception as error:
        from app.knowledge.releases.diagnostics import safe_traceback
        print(safe_traceback(error),file=sys.stderr);raise SystemExit(1)
