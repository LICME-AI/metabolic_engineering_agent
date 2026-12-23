"""Contentless lexical index: postings and character positions, no stored full text."""
import argparse,hashlib,json,resource,sqlite3,sys,time,shutil,re
from release_tools.library_build import guard,metadata
from pathlib import Path

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def main():
    p=argparse.ArgumentParser();p.add_argument('--manifest',type=Path,required=True);args=p.parse_args();m=json.loads(args.manifest.read_bytes());folder=args.manifest.parent;output=folder/'source-index.sqlite'
    if output.exists():raise ValueError('Use a new source-index destination')
    source=sqlite3.connect(Path(m['database']).as_uri()+'?mode=ro',uri=True);source.row_factory=sqlite3.Row
    db=sqlite3.connect(output);db.execute('PRAGMA journal_mode=PERSIST');db.execute('PRAGMA cache_size=-65536');db.execute('PRAGMA temp_store=FILE')
    db.executescript("CREATE TABLE chunks(id INTEGER PRIMARY KEY,paper TEXT,start INTEGER,end INTEGER,line_start INTEGER,line_end INTEGER);CREATE VIRTUAL TABLE search USING fts5(body,content='',tokenize='unicode61 remove_diacritics 2');")
    started=time.monotonic();papers=0;chunks=0;excluded=[];canary=None;metadata(db,m);guard(db,folder,started=started)
    for paper in source.execute('SELECT * FROM papers WHERE source=1 ORDER BY id'):
        if shutil.disk_usage(folder).free<100*2**30 or output.stat().st_size>40*2**30:raise RuntimeError('Source index disk budget reached')
        path=Path(paper['source_path'])
        if not path.is_file():excluded.append({'paper_id':paper['id'],'reason':'source_missing'});continue
        if path.stat().st_size>32*1024*1024:excluded.append({'paper_id':paper['id'],'reason':'existing_source_reader_budget'});continue
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=paper['source_sha']:raise ValueError('Published source checksum differs')
        text=raw.decode('utf-8');last=0;line=1
        if canary is None:
            word=re.search(r'\b[A-Za-z]{8,}\b',text[:1200])
            if word:canary={'query':word[0],'paper_id':paper['id']}
        for start in range(0,len(text),1000):
            end=min(len(text),start+1200);line+=text.count('\n',last,start);last=start;part=text[start:end]
            if not part.strip():continue
            cursor=db.execute('INSERT INTO chunks(paper,start,end,line_start,line_end) VALUES(?,?,?,?,?)',(paper['id'],start,end,line,line+part.count('\n')))
            db.execute('INSERT INTO search(rowid,body) VALUES(?,?)',(cursor.lastrowid,part));chunks+=1
        papers+=1
        if papers%100==0:db.commit()
        if papers%1000==0:print(json.dumps({'papers':papers,'chunks':chunks,'seconds':time.monotonic()-started,'rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024}),flush=True)
        if time.monotonic()-started>10800 or resource.getrusage(resource.RUSAGE_SELF).ru_maxrss>4*2**20:raise RuntimeError('Source indexing resource budget reached')
    db.execute('CREATE INDEX chunks_paper ON chunks(paper,id)');db.execute("INSERT INTO search(search) VALUES('optimize')");db.execute('ANALYZE main');db.commit();db.close();source.close();output.chmod(0o400)
    m.update(source_database=str(output),source_sha256=sha(output),source_index_exclusions=excluded,source_canary=canary);m['counts']['indexed_source_papers']=papers;m['counts']['chunks']=chunks
    m['id']='demo_full_'+hashlib.sha256((m['sha256']+m['entity_sha256']+m['term_sha256']+m['source_sha256']).encode()).hexdigest()[:16]
    manifest=folder/'complete-manifest.json';manifest.write_text(json.dumps(m,ensure_ascii=False,indent=2));manifest.chmod(0o400)
    result={'complete':True,'papers':papers,'chunks':chunks,'excluded':len(excluded),'seconds':time.monotonic()-started,'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,'bytes':output.stat().st_size};(folder/'source-build-receipt.json').write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)

if __name__=='__main__':
    try:main()
    except Exception as error:
        import traceback
        for frame in traceback.extract_tb(error.__traceback__):print(Path(frame.filename).name+':'+str(frame.lineno),file=sys.stderr)
        print(type(error).__name__+': source build failed',file=sys.stderr);raise SystemExit(1)
