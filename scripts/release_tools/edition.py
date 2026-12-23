"""Seal candidate projections only for their own accepted occurrence release."""
from __future__ import annotations

from pathlib import Path
from contextlib import closing
import hashlib
import json
import sqlite3

from app.library.evidence_summary import binding,load_summary
from app.neo4j.publication import signed_manifest
from .artifacts import file_hash
from .audited_catalog import require


TABLES={'database':'library.sqlite','entity_database':'entity-index.sqlite',
        'term_database':'term-index.sqlite','source_database':'source-index.sqlite',
        'record_search_database':'record-search.sqlite'}


def raw_hash(raw):
    return hashlib.sha256(raw).hexdigest()


def serialize(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()


def profile_for(profile, pointer, entity):
    parsed=json.loads(profile)
    sha=raw_hash(pointer)
    if parsed['pins']['entity_release']==entity and parsed['pins']['pointer_sha256']==sha:
        return profile
    parsed['pins'].update(entity_release=entity,pointer_sha256=sha)
    return json.dumps(parsed,sort_keys=True,ensure_ascii=False,indent=2).encode()+b'\n'


def source_scope(occurrence):
    with closing(sqlite3.connect(occurrence.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        total,direct,local,parallel=db.execute("""select count(*),sum(relation='direct'),
            sum(relation='local'),sum(relation='parallel') from node""").fetchone()
        measurements=db.execute('select count(*) from measured').fetchone()[0]
        opinions=db.execute('select count(*) from opinions').fetchone()[0]
        entries=dict(db.execute('select view,count(*) from host_rollup group by view'))
        return dict(mentions=total,direct=direct,local=local,parallel=parallel,
            measurements=measurements,opinions=opinions,species=entries['species'],
            cells=entries['cells'],cell_types=entries['cell_type'])


def bind_file(path, field, identity, version, expected):
    """Only finalize a newly generated local staging file. Never open a sealed index for writing."""
    require(path.is_file() and not path.is_symlink(),'Missing index')
    for suffix in ('-wal','-journal'):
        journal=Path(str(path)+suffix)
        if journal.is_file() and journal.stat().st_size:
            with journal.open('rb') as stream:
                require(suffix=='-journal' and stream.read(28)==bytes(28),'Active index')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as src:
        meta=dict(src.execute('select * from meta'))
    required=dict(stage='sealed',input_identity=identity,entity_release=version,audit_sha256=expected)
    if meta.get('stage')=='sealed':
        require(all(meta.get(k)==v for k,v in required.items()),'Different sealed artifact')
        return
    if field=='source_database':
        require(meta.get('stage') is None and meta['entity_release']==version,'Wrong source version')
    else:
        require(meta.get('stage')=='unpublished' and meta.get('audit_sha256')==expected,'Unverified staging file')
    path.chmod(0o600)
    with closing(sqlite3.connect(path)) as dst:
        with dst:
            dst.executemany('insert or replace into meta values(?,?)',required.items())
    path.chmod(0o400)


def publish_manifest(directory, pointer_path, profile_path, source_project, summary, base, hashes,
                     source_canary, record_canary, issues, counts, entity_types, scope_counts):
    target=directory/'manifest.json'
    require(not target.exists(),'Published library already exists')
    raw=Path(pointer_path).read_bytes()
    pointer=json.loads(raw)
    entity=signed_manifest(pointer['entity_extension'],'entity_identity_extension_v1')
    quality=signed_manifest(pointer['quality_extension'],'kg_quality_v2')
    require(pointer['state']=='accepted_effective_knowledge_graph' and not pointer['entity_extension'].get('trial_id')
            and entity['base_quality_descriptor']==pointer['quality_extension'] and entity['version']=='V7.8',
            'Only accepted, matched source releases may be sealed')
    occurrence=Path(pointer['entity_extension']['manifest_path']).parent/'audited.sqlite'
    audit=entity['audit']
    require(file_hash(occurrence)==audit and scope_counts==source_scope(occurrence),'Occurrence graph inventory differs')
    require(counts['papers']==quality['papers'] and counts['records']==quality['records'] and
            scope_counts['mentions']==entity['counts']['mentions'],'Source inventory differs')
    require(all(file_hash(directory/name)==hashes[field] for field,name in TABLES.items()),'Staged artifact changed')
    profile=profile_for(Path(profile_path).read_bytes(),raw,entity['release_id'])
    cfg=json.loads(profile)
    require(cfg['pins']['quality_release']==quality['release_id'] and Path(cfg['pins']['quality_baseline']).resolve()==Path(base).resolve(),
            'Different corpus baseline')
    identity=raw_hash(serialize(dict(pointer=raw_hash(raw),baseline=file_hash(Path(base).resolve()),
                      entity=pointer['entity_extension']['manifest_sha256'],corpus=cfg['corpus']['manifest_sha256'])))
    manifest=dict(schema='metabolic_library_v1',edition='V7.8',complete=True,sample_only=False,
        versions=dict(entity_release=entity['release_id'],quality_release=quality['release_id']),
        input_identity=identity,pointer_sha256=raw_hash(raw),corpus_profile_sha256=raw_hash(profile),
        decisions=str(occurrence.parent/'decisions.sqlite'),baseline=str(base),input_project=str(source_project),
        entity_types=entity_types,record_canary=record_canary,source_canary=source_canary,
        scope_counts=scope_counts,counts=counts,occurrence_database=str(occurrence),occurrence_sha256=audit)
    for field,name in TABLES.items():
        path=directory/name
        bind_file(path,field,identity,entity['release_id'],audit)
        manifest[field]=str(path)
        manifest['sha256' if field=='database' else field.replace('database','sha256')]=file_hash(path)
    manifest['id']='demo_full_'+raw_hash(serialize(manifest))[:16]
    data=dict(schema='metabolic_library_evidence_v1',binding=binding(manifest),counts=summary,
              records_with_issues=issues,definition='Reported nonempty quotes, including repeated mentions')
    evidence=directory/'evidence-summary.json'
    if not evidence.exists():
        with evidence.open('xb') as stream:stream.write(serialize(data))
        evidence.chmod(0o400)
    require(evidence.read_bytes()==serialize(data),'Evidence mismatch')
    manifest.update(evidence_summary=str(evidence),evidence_summary_sha256=file_hash(evidence))
    load_summary(manifest)
    with target.open('xb') as stream:stream.write(serialize(manifest))
    target.chmod(0o400)
    return manifest
