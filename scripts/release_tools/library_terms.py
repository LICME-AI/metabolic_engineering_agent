"""Build version-bound lexical identity links from the accepted layer, not an older index."""
import json,re,resource,shutil,sqlite3,time,unicodedata
from pathlib import Path
from .library_build import guard


def build_terms(pointer,output,input_identity,*,started=None):
    pointer=json.loads(Path(pointer).read_bytes());config=json.loads(Path(pointer['entity_extension']['config_path']).read_bytes())
    mentions=Path(config['task_root'])/'data/mentions.sqlite';decisions=Path(pointer['entity_extension']['manifest_path']).parent/'decisions.sqlite';output=Path(output)
    if output.exists():raise ValueError('Term index cannot overwrite an earlier artifact')
    stamps={p:(p.stat().st_size,p.stat().st_mtime_ns) for p in [mentions,decisions]}
    db=sqlite3.connect(output,uri=True);db.execute('PRAGMA journal_mode=PERSIST');db.execute('PRAGMA cache_size=-65536');db.execute('PRAGMA temp_store=FILE')
    db.execute('ATTACH DATABASE ? AS m',(mentions.resolve().as_uri()+'?mode=ro',));db.execute('ATTACH DATABASE ? AS d',(decisions.resolve().as_uri()+'?mode=ro',))
    db.executescript('CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);CREATE TABLE terms(id TEXT PRIMARY KEY,record_id TEXT,paper TEXT,role TEXT,kind TEXT,search_key TEXT,entity TEXT);')
    db.executemany('INSERT INTO meta VALUES(?,?)',[('input_identity',input_identity),('entity_release',pointer['entity_extension']['release_id'])])
    last=0;n=0;started=time.monotonic() if started is None else started;guard(db,output.parent,started=started)
    while True:
        if time.monotonic()-started>10800 or shutil.disk_usage(output.parent).free<100*2**30 or resource.getrusage(resource.RUSAGE_SELF).ru_maxrss>4*2**20:raise RuntimeError('Identity term indexing budget reached')
        rows=db.execute('SELECT m.rowid,m.id,m.record_id,m.paper,m.role,m.kind,m.raw_name,d.canonical_id FROM m.mentions m JOIN d.decisions d ON d.id=m.id WHERE m.rowid>? AND m.record_id IS NOT NULL ORDER BY m.rowid LIMIT 5000',(last,)).fetchall()
        if not rows:break
        values=[(i,r,p,role,kind,re.sub(r'\s+',' ',unicodedata.normalize('NFKC',str(name)).strip()).casefold(),entity) for rowid,i,r,p,role,kind,name,entity in rows]
        db.executemany('INSERT INTO terms VALUES(?,?,?,?,?,?,?)',values);last=rows[-1][0];n+=len(rows);db.commit()
    db.executescript('CREATE INDEX by_entity_role_record ON terms(entity,role,record_id);CREATE INDEX by_search_record ON terms(search_key,record_id);CREATE INDEX by_record ON terms(record_id);CREATE INDEX by_paper_record ON terms(paper,record_id);ANALYZE main;')
    db.commit();db.close()
    if any((p.stat().st_size,p.stat().st_mtime_ns)!=stamp for p,stamp in stamps.items()):raise ValueError('Accepted identity inputs changed during indexing')
    output.chmod(0o400);return n
