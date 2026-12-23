"""Resumable single-process full-library projection from frozen read-only inputs."""
from __future__ import annotations
import argparse
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import sqlite3
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'metabolic-agent/backend'))
from app.library.projection import project,mention_id,digest,full_filter_texts
from app.library.streaming import array_items
from release_tools.library_build import guard


def readonly(path):
    db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=10)
    db.execute('PRAGMA query_only=ON');db.execute('PRAGMA cache_size=-65536');return db


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True);parser.add_argument('--build',type=Path,required=True)
    parser.add_argument('--limit',type=int);parser.add_argument('--batch',type=int,default=1000)
    args=parser.parse_args();config=json.loads(args.config.read_bytes())
    if args.config.stat().st_mode&0o077:raise ValueError('Use a private configuration')
    folder=args.build.resolve();folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    if (folder/'manifest.json').exists():raise ValueError('Completed library cannot be overwritten')
    started=time.monotonic();deadline=started+10800
    pointer=json.loads(Path(config['pointer']).read_bytes());profile=json.loads(Path(config['profile']).read_bytes())
    from app.neo4j.publication import signed_manifest
    entity=signed_manifest(pointer['entity_extension'],'entity_identity_extension_v1')
    quality=signed_manifest(pointer['quality_extension'],'kg_quality_v2')
    if entity['base_quality_descriptor']!=pointer['quality_extension']:raise ValueError('Published layers differ')
    baseline=readonly(profile['pins']['quality_baseline']);decisions=readonly(Path(pointer['entity_extension']['manifest_path']).parent/'decisions.sqlite')
    output=sqlite3.connect(folder/'library.sqlite',timeout=10)
    guard(output,folder,started=started)
    output.execute('PRAGMA journal_mode=PERSIST');output.execute('PRAGMA cache_size=-131072')
    output.executescript('''CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE IF NOT EXISTS papers(id TEXT PRIMARY KEY,case_id TEXT,title TEXT,source INTEGER,n INTEGER DEFAULT 0,source_path TEXT,source_sha TEXT,canonical_id TEXT);
CREATE TABLE IF NOT EXISTS records(rid TEXT PRIMARY KEY,paper TEXT,case_id TEXT,host TEXT,host_key TEXT,product TEXT,strain TEXT,genes TEXT,operations TEXT,preview TEXT,shard TEXT,off INTEGER,size INTEGER,original_sha TEXT,featured INTEGER);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(body,content='',tokenize='unicode61 remove_diacritics 2');''')
    input_identity=digest({'pointer':sha(config['pointer']),'baseline':sha(profile['pins']['quality_baseline']),
        'entity':pointer['entity_extension']['manifest_sha256'],'corpus':profile['corpus']['manifest_sha256']})
    old=output.execute("SELECT value FROM meta WHERE key='input_identity'").fetchone()
    if old and old[0]!=input_identity:raise ValueError('Resume input changed')
    output.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',('input_identity',input_identity))
    output.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',('entity_release',entity['release_id']))
    for pid,split in baseline.execute('SELECT id,split FROM papers'):
        output.execute('INSERT OR IGNORE INTO papers VALUES(?,?,?,0,0,NULL,NULL,NULL)',(pid,None,pid))
    if output.execute("SELECT value FROM meta WHERE key='paper_metadata_loaded'").fetchone() is None:
        count=0
        for paper in array_items(profile['corpus']['manifest'],'papers'):
            output.execute('UPDATE papers SET case_id=?,title=?,source=1,source_path=?,source_sha=?,canonical_id=? WHERE id=?',
                (paper.get('case_id'),paper.get('title') or paper['paper_id'],paper.get('source_path'),paper.get('source_sha256'),paper.get('canonical_paper_id'),paper['paper_id']))
            count+=1
            if count%1000==0:output.commit()
        output.execute("INSERT INTO meta VALUES('paper_metadata_loaded','true')")
    output.commit();feature=set(config['featured_ids']);handles=OrderedDict()
    last=int((output.execute("SELECT value FROM meta WHERE key='last_rowid'").fetchone() or ['0'])[0])
    total=output.execute('SELECT count(*) FROM records').fetchone()[0]
    while True:
        if time.monotonic()>deadline or shutil.disk_usage(folder).free<100*2**30 or resource.getrusage(resource.RUSAGE_SELF).ru_maxrss>8*2**20:
            raise RuntimeError('Build resource budget reached; resumable checkpoint retained')
        if (folder/'library.sqlite').stat().st_size>40*2**30:raise RuntimeError('Build storage budget reached')
        if args.limit is not None and total>=args.limit:break
        limit=min(args.batch,args.limit-total) if args.limit is not None else args.batch
        rows=baseline.execute('SELECT rowid,id,paper,shard,offset,size,original_sha FROM records WHERE rowid>? ORDER BY rowid LIMIT ?',(last,limit)).fetchall()
        if not rows:break
        loaded=[];wanted=set()
        for rowid,rid,paper,shard,offset,size,original_sha in rows:
            if size>8*1024*1024:raise ValueError('Single source record exceeds build budget')
            path=Path(config['input_project'])/shard
            if shard not in handles:
                handles[shard]=path.open('rb')
                if len(handles)>8:handles.popitem(last=False)[1].close()
            stream=handles[shard];handles.move_to_end(shard);stream.seek(offset);raw=json.loads(stream.read(size))
            if raw['original']['id']!=rid or raw['original']['paper_id']!=paper or digest(raw['original'])!=original_sha or raw['original_sha256']!=original_sha:
                raise ValueError('Frozen original record identity/checksum differs')
            ids={mention_id(rid,d['field_path'],d['role']) for d in raw.get('normalization',{}).get('entities',[])}
            wanted.update(ids);loaded.append((rowid,rid,paper,shard,offset,size,original_sha,raw))
        resolved={}
        ids=list(wanted)
        for start in range(0,len(ids),1000):
            chunk=ids[start:start+1000]
            for identity,payload in decisions.execute('SELECT id,payload FROM decisions WHERE id IN ('+','.join('?' for _ in chunk)+')',chunk):resolved[identity]=json.loads(payload)
        if wanted-set(resolved):raise ValueError('Accepted entity decisions are missing source mentions')
        for rowid,rid,paper,shard,offset,size,original_sha,raw in loaded:
            title=output.execute('SELECT title FROM papers WHERE id=?',(paper,)).fetchone()[0]
            if title==paper:title=(raw['original']['fields'].get('source') or {}).get('title') or paper
            card,search=project(raw,resolved,title);identity=card['identities']['host']
            host_key=identity['reference_id'] or 'raw:'+digest(card['host'])[:24]
            genes,operations=full_filter_texts(raw)
            insertion=output.execute('INSERT INTO records VALUES('+','.join('?' for _ in range(15))+')',(rid,paper,card['case_id'],card['host'],host_key,card['product'],card['strain'],genes,operations,json.dumps(card,ensure_ascii=False,allow_nan=False),shard,offset,size,original_sha,int(rid in feature)))
            output.execute('INSERT INTO search(rowid,body) VALUES(?,?)',(insertion.lastrowid,search))
            if card['case_id']:output.execute('UPDATE papers SET case_id=coalesce(case_id,?) WHERE id=?',(card['case_id'],paper))
            last=rowid;total+=1
        output.execute("INSERT OR REPLACE INTO meta VALUES('last_rowid',?)",(str(last),));output.commit()
        progress={'records':total,'seconds':round(time.monotonic()-started,2),'database_bytes':(folder/'library.sqlite').stat().st_size,'peak_rss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}
        (folder/'progress.json').write_text(json.dumps(progress));print(json.dumps(progress),flush=True)
    for stream in handles.values():stream.close()
    output.executescript('''CREATE INDEX IF NOT EXISTS records_paper ON records(paper,rid);
CREATE INDEX IF NOT EXISTS records_host ON records(host_key,rid);
CREATE INDEX IF NOT EXISTS records_product ON records(product,rid);
CREATE INDEX IF NOT EXISTS records_featured ON records(featured,rid);
CREATE INDEX IF NOT EXISTS papers_case ON papers(case_id);
UPDATE papers SET n=(SELECT count(*) FROM records r WHERE r.paper=papers.id);''')
    output.execute("INSERT INTO search(search) VALUES('optimize')")
    for featured in (0,1):
        where='WHERE featured=1' if featured else ''
        hosts=[{'id':key,'name':name or '未提取宿主','records':n} for key,name,n in output.execute('SELECT host_key,host,count(*) FROM records '+where+' GROUP BY host_key,host ORDER BY count(*) DESC,host_key LIMIT 30')]
        output.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',('hosts_featured' if featured else 'hosts',json.dumps(hosts,ensure_ascii=False)))
    output.execute('ANALYZE main');output.commit();counts={'papers':output.execute('SELECT count(*) FROM papers').fetchone()[0],'records':total,
        'featured_records':output.execute('SELECT count(*) FROM records WHERE featured=1').fetchone()[0],
        'featured_papers':output.execute('SELECT count(DISTINCT paper) FROM records WHERE featured=1').fetchone()[0],
        'source_papers':output.execute('SELECT count(*) FROM papers WHERE source=1').fetchone()[0]}
    output.close();baseline.close();decisions.close()
    if args.limit is None and (counts['papers']!=quality['papers'] or counts['records']!=quality['records'] or counts['featured_records']!=len(feature)):
        raise ValueError('Full inventory or featured records count differs')
    checksum=sha(folder/'library.sqlite')
    manifest={'schema':'metabolic_library_v1','id':'demo_full_'+checksum[:16],'versions':{'entity_release':entity['release_id'],'quality_release':quality['release_id']},
        'database':str(folder/'library.sqlite'),'sha256':checksum,'counts':counts,'input_identity':input_identity,
        'input_project':config['input_project'],'corpus_profile_sha256':sha(config['profile']),'pointer_sha256':sha(config['pointer']),'baseline':profile['pins']['quality_baseline'],
        'decisions':str(Path(pointer['entity_extension']['manifest_path']).parent/'decisions.sqlite'),'sample_only':args.limit is not None}
    (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2));(folder/'manifest.json').chmod(0o400);(folder/'library.sqlite').chmod(0o400)
    print(json.dumps({'complete':True,**counts,'seconds':round(time.monotonic()-started,2),'bytes':(folder/'library.sqlite').stat().st_size}),flush=True)


if __name__=='__main__':
    try:main()
    except Exception as error:
        import traceback
        for frame in traceback.extract_tb(error.__traceback__):print(Path(frame.filename).name+':'+str(frame.lineno),file=sys.stderr)
        print(type(error).__name__+': library build failed; checkpoint retained',file=sys.stderr);raise SystemExit(1)
