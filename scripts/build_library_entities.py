"""Add immutable entity-name/record-link indexes beside the completed record view."""
import argparse,hashlib,json,resource,sqlite3,sys,time,unicodedata
from release_tools.library_terms import build_terms
from release_tools.library_build import guard,metadata
from pathlib import Path

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--pointer',type=Path,required=True);parser.add_argument('--base',type=Path,required=True);args=parser.parse_args()
    p=json.loads(args.pointer.read_bytes());c=json.loads(Path(p['entity_extension']['config_path']).read_bytes());source=Path(p['entity_extension']['manifest_path']).parent/'decisions.sqlite'
    base=json.loads((args.base/'manifest.json').read_bytes());output=args.base/'entity-index.sqlite'
    if output.exists():raise ValueError('Use a new entity-index destination')
    db=sqlite3.connect(output,uri=True);db.execute('PRAGMA journal_mode=PERSIST');db.execute('PRAGMA cache_size=-65536');db.execute('PRAGMA temp_store=FILE')
    db.execute('ATTACH DATABASE ? AS d',(source.resolve().as_uri()+'?mode=ro',));db.execute('ATTACH DATABASE ? AS m',((Path(c['task_root'])/'data/mentions.sqlite').resolve().as_uri()+'?mode=ro',))
    db.executescript('CREATE TABLE names(id TEXT PRIMARY KEY,name TEXT,search_name TEXT,kind TEXT,level TEXT,authority TEXT);CREATE TABLE links(entity TEXT,record TEXT,role TEXT,path TEXT,PRIMARY KEY(entity,record,role,path));')
    last=0;total=0;start=time.monotonic();metadata(db,base);guard(db,args.base,started=start)
    while True:
        rows=db.execute('SELECT rowid,id,payload FROM d.canonical WHERE rowid>? ORDER BY rowid LIMIT 5000',(last,)).fetchall()
        if not rows:break
        values=[]
        for rowid,identity,payload in rows:
            value=json.loads(payload);name=value.get('name') or identity
            values.append((identity,name,unicodedata.normalize('NFKC',name).casefold(),value.get('kind'),value.get('level'),value.get('authority')));last=rowid
        db.executemany('INSERT INTO names VALUES(?,?,?,?,?,?)',values);db.commit();total+=len(values)
        if time.monotonic()-start>10800:raise TimeoutError('Entity name indexing exceeded budget')
    db.execute('CREATE INDEX name_search ON names(search_name,id)');db.commit()
    db.execute('INSERT OR IGNORE INTO links SELECT d.canonical_id,m.record_id,m.role,m.path FROM m.mentions m JOIN d.decisions d ON d.id=m.id WHERE d.canonical_id IS NOT NULL AND m.record_id IS NOT NULL');db.commit()
    db.execute('CREATE INDEX links_record ON links(record,entity)');db.execute('ANALYZE main');db.commit()
    links=db.execute('SELECT count(*) FROM links').fetchone()[0];types=dict(db.execute('SELECT kind,count(*) FROM names GROUP BY kind'));db.close();output.chmod(0o400)
    term=args.base/'term-index.sqlite';build_terms(args.pointer,term,base['input_identity'],started=start)
    base.update(entity_database=str(output),entity_sha256=sha(output),term_database=str(term),term_sha256=sha(term));base['counts']['entities']=total;base['counts']['entity_links']=links;base['entity_types']=types
    base['id']='demo_full_'+hashlib.sha256((base['sha256']+base['entity_sha256']+base['term_sha256']).encode()).hexdigest()[:16]
    manifest=args.base/'full-manifest.json';manifest.write_text(json.dumps(base,ensure_ascii=False,indent=2));manifest.chmod(0o400)
    print(json.dumps({'complete':True,'entities':total,'links':links,'seconds':time.monotonic()-start,'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024}),flush=True)

if __name__=='__main__':
    try:main()
    except Exception as error:
        import traceback
        for frame in traceback.extract_tb(error.__traceback__):print(Path(frame.filename).name+':'+str(frame.lineno),file=sys.stderr)
        print(type(error).__name__+': entity-index build failed',file=sys.stderr);raise SystemExit(1)
