"""One-shot V7.8 catalog rebuild from an accepted occurrence and scientific baseline.

The incumbent supplies stable paper/source locations and featured membership.
No entity decision, classification, search posting or count is copied from it.
"""
import argparse
from pathlib import Path
import json
import shutil
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'metabolic-agent/backend'))
from app.neo4j.publication import signed_manifest
from release_tools.artifacts import catalog_artifacts, file_hash
from release_tools import audited_catalog as catalog
from release_tools import audited_statistics as statistics
from release_tools.edition import TABLES,raw_hash,serialize,source_scope,publish_manifest


def read(path):
    return json.loads(Path(path).read_bytes())


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ('pointer','profile','base-catalog','output'):
        p.add_argument('--'+arg,type=Path,required=True)
    p.add_argument('--deadline-seconds',type=int,required=True)
    p.add_argument('--reserve-gib',type=int,required=True)
    p.add_argument('--max-files-gib',type=int,required=True)
    a=p.parse_args()
    if a.deadline_seconds<=0 or a.max_files_gib<=0 or a.reserve_gib<0:
        raise ValueError('Invalid budget')
    deadline=time.monotonic()+a.deadline_seconds
    directory=a.output.resolve()
    directory.mkdir(mode=0o700,parents=True)
    def capacity():
        if (time.monotonic()>=deadline or shutil.disk_usage(directory).free<a.reserve_gib*2**30 or
                sum(q.stat().st_size for q in directory.iterdir() if q.is_file())>a.max_files_gib*2**30):
            raise RuntimeError('Build budget reached')
    capacity()
    pointer=read(a.pointer)
    entity=signed_manifest(pointer['entity_extension'],'entity_identity_extension_v1')
    science=signed_manifest(pointer['quality_extension'],'kg_quality_v2')
    version=entity['release_id']
    if (pointer.get('state')!='accepted_effective_knowledge_graph' or entity.get('version')!='V7.8' or
        entity['base_quality_descriptor']!=pointer['quality_extension']):
        raise ValueError('A matching accepted occurrence release is required')
    folder=Path(pointer['entity_extension']['manifest_path']).parent
    source=folder/'audited.sqlite'
    stamp=entity['audit']
    if file_hash(source)!=stamp:
        raise ValueError('Occurrence file changed')
    decisions=folder/'decisions.sqlite'
    prepared=folder/'preparation.json'
    if file_hash(prepared)!=entity['receipts']['preparation.json'] or file_hash(decisions)!=read(prepared)['decisions_file']['sha256']:
        raise ValueError('Decisions do not match the signed release')
    current=read(a.profile)
    old,_=catalog_artifacts(a.base_catalog)
    if (current['pins']['quality_release']!=science['release_id'] or old['versions']['quality_release']!=science['release_id'] or
        Path(current['pins']['quality_baseline']).resolve()!=Path(old['baseline']).resolve()):
        raise ValueError('Mismatched science source')
    metadata=catalog.entity_catalog(directory,source,decisions,old['database'],stamp,capacity)
    records=catalog.build_records(directory,source,old,stamp,capacity)
    statistics.collect(directory,old,stamp,capacity)
    statistics.consolidate(directory,stamp)
    capacity()
    versions=dict(entity_release=version,quality_release=science['release_id'])
    temporary=directory/'source-stage.json'
    draft=dict(database=str(directory/'library.sqlite'),counts={},versions=versions,schema='unpublished_source_stage',
               input_identity=raw_hash(serialize([version,stamp,old['sha256']])),sha256=file_hash(directory/'library.sqlite'),
               entity_sha256=file_hash(directory/'entity-index.sqlite'),term_sha256=file_hash(directory/'term-index.sqlite'))
    with temporary.open('xb') as f:f.write(serialize(draft))
    subprocess.run([sys.executable,'-B',str(ROOT/'scripts/build_library_sources.py'),'--manifest',str(temporary)],
                   check=True,timeout=max(1,int(deadline-time.monotonic())))
    capacity()
    posting=read(directory/'complete-manifest.json')
    counts={k:old['counts'][k] for k in ('papers','records','featured_records','featured_papers','source_papers')}
    counts.update(posting['counts'],entities=metadata['entities'],entity_links=metadata['entity_links'])
    if counts['indexed_source_papers']!=counts['source_papers']:
        raise ValueError('Original source inventory changed')
    result=publish_manifest(directory,a.pointer,a.profile,old['input_project'],records['counts'],old['baseline'],
         {k:file_hash(directory/n) for k,n in TABLES.items()},posting['source_canary'],records['record_canary'],
         records['issues'],counts,metadata['entity_types'],source_scope(source))
    capacity()
    print(json.dumps({'view':result['id'],'edition':result['edition'],'counts':result['counts']},ensure_ascii=False))


if __name__=='__main__':
    import os
    os.umask(0o077)
    main()
