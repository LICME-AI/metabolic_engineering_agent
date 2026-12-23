"""Index all reported fields plus display aliases without retaining another text copy."""
import argparse,hashlib,json,resource,sqlite3,sys,time,shutil,re
from release_tools.library_build import guard,metadata
from collections import OrderedDict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'metabolic-agent/backend'))
from app.library.projection import digest
from app.library.details import public,field_rows

def main():
    p=argparse.ArgumentParser();p.add_argument('--manifest',type=Path,required=True);args=p.parse_args();m=json.loads(args.manifest.read_bytes());folder=args.manifest.parent;output=folder/'record-search.sqlite'
    if output.exists():raise ValueError('Use a new record-search destination')
    source=sqlite3.connect(Path(m['database']).as_uri()+'?mode=ro',uri=True);source.row_factory=sqlite3.Row
    db=sqlite3.connect(output);db.execute('PRAGMA journal_mode=PERSIST');db.execute('PRAGMA cache_size=-65536');db.execute("CREATE VIRTUAL TABLE search USING fts5(body,content='',tokenize='unicode61 remove_diacritics 2')")
    started=time.monotonic();handles=OrderedDict();n=0;canary=None;metadata(db,m);guard(db,folder,started=started)
    for row in source.execute('SELECT rowid,* FROM records ORDER BY rowid'):
        if n%1000==0 and (shutil.disk_usage(folder).free<100*2**30 or output.stat().st_size>20*2**30):raise RuntimeError('Record search disk budget reached')
        name=row['shard']
        if name not in handles:
            handles[name]=(Path(m['input_project'])/name).open('rb')
            if len(handles)>8:handles.popitem(last=False)[1].close()
        stream=handles[name];handles.move_to_end(name);stream.seek(row['off']);data=json.loads(stream.read(row['size']))
        if digest(data['original'])!=row['original_sha']:raise ValueError('Original checksum changed')
        values=[str(item['value']) for item in field_rows(public(data['original']['fields'])) if item['value'] is not None and item['value']!='']
        preview=json.loads(row['preview']);values.extend(str(preview.get(key) or '') for key in ['paper_title','host','strain','product']);values.extend([row['rid'],row['paper'],row['case_id'] or ''])
        db.execute('INSERT INTO search(rowid,body) VALUES(?,?)',(row['rowid'],' '.join(values)));n+=1
        if canary is None:
            for word in dict.fromkeys(re.findall(r'\b[A-Za-z]{8,}\b',' '.join(values))):
                expression='"'+word+'"'
                if source.execute('SELECT rowid FROM search WHERE search MATCH ? AND rowid=?',(expression,row['rowid'])).fetchone() is None:
                    canary={'query':word+' '+row['rid'],'record_id':row['rid'],'paper_id':row['paper']};break

        if n%1000==0:db.commit()
        if n%50000==0:print(json.dumps({'records':n,'seconds':time.monotonic()-started,'rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024}),flush=True)
        if time.monotonic()-started>10800 or resource.getrusage(resource.RUSAGE_SELF).ru_maxrss>4*2**20:raise RuntimeError('Record search build budget reached')
    for stream in handles.values():stream.close()
    db.execute("INSERT INTO search(search) VALUES('optimize')");db.commit();db.close();source.close();output.chmod(0o400)
    checksum=hashlib.sha256()
    with output.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):checksum.update(block)

    if not canary or not m.get('source_canary'):raise ValueError('Independent record/source canaries are required')
    m.update(record_search_database=str(output),record_search_sha256=checksum.hexdigest(),complete=True,record_canary=canary);m['id']='demo_full_'+hashlib.sha256((m['sha256']+m['entity_sha256']+m['term_sha256']+m['source_sha256']+m['record_search_sha256']).encode()).hexdigest()[:16]
    final=folder/'release-manifest.json';final.write_text(json.dumps(m,ensure_ascii=False,indent=2));final.chmod(0o400)
    print(json.dumps({'complete':True,'records':n,'seconds':time.monotonic()-started,'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,'bytes':output.stat().st_size}),flush=True)

if __name__=='__main__':
    try:main()
    except Exception as error:
        import traceback
        for frame in traceback.extract_tb(error.__traceback__):print(Path(frame.filename).name+':'+str(frame.lineno),file=sys.stderr)
        print(type(error).__name__+': record search build failed',file=sys.stderr);raise SystemExit(1)
