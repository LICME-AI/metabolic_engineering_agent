"""Prepare small private snapshots; large scientific artifacts remain read-only."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

from dotenv import dotenv_values
from sqlalchemy import create_engine, text

from app.knowledge.contracts import Pins, sha256
from app.knowledge.releases.models import Bundle, Worker
from app.knowledge.releases.store import private_json, read_json
from app.neo4j.publication import signed_manifest
from .pinned_reader import verify_code


def file_hash(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file():raise ValueError('Release artifact is missing or redirected')
    result=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):result.update(block)
    return result.hexdigest()


def private_config(path):
    path=Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_mode&0o077:
        raise ValueError('Configuration must be an owner-only regular file')
    return dict(dotenv_values(path))


def write_config(path,values):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as stream:
        stream.write(''.join(key+'='+json.dumps(value,ensure_ascii=False)+'\n' for key,value in values.items()))


def catalog_artifacts(path):
    manifest=read_json(Path(path))
    if manifest.get('schema')!='metabolic_library_v1' or manifest.get('sample_only'):
        raise ValueError('Only completed full-library projections are publishable')
    inventory=['database','entity_database','term_database','source_database','record_search_database']
    if not manifest.get('complete') or any(not manifest.get(k) for k in inventory) or not manifest.get('record_canary') or not manifest.get('source_canary'):
        raise ValueError('A complete index inventory and independent search canaries are required')
    if manifest.get('occurrence_database'):
        audit=Path(manifest['occurrence_database'])
        if (manifest.get('edition')!='V7.8' or audit!=Path(manifest['decisions']).parent/'audited.sqlite'
                or file_hash(audit)!=manifest.get('occurrence_sha256')):
            raise ValueError('V7.8 occurrence source does not match the catalog')
    files={str(Path(path)):file_hash(path)}
    if manifest.get('occurrence_database'):files[str(audit)]=manifest['occurrence_sha256']
    if manifest.get('evidence_summary'):
        from app.library.evidence_summary import load_summary
        load_summary(manifest)
        files[str(Path(manifest['evidence_summary']))]=file_hash(manifest['evidence_summary'])
    for key in inventory:
        data=Path(manifest[key]);expected=manifest['sha256' if key=='database' else key.replace('database','sha256')]
        value=file_hash(data)
        if value!=expected:raise ValueError('Full-library file checksum differs')
        files[str(data)]=value
        with sqlite3.connect(data.as_uri()+'?mode=ro',uri=True) as db:
            bound=dict(db.execute('SELECT key,value FROM meta'))
        if (bound.get('input_identity')!=manifest['input_identity'] or
                bound.get('entity_release')!=manifest['versions']['entity_release']):
            raise ValueError('Index belongs to another accepted version')
        if manifest.get('occurrence_database') and (bound.get('audit_sha256')!=manifest['occurrence_sha256'] or bound.get('stage')!='sealed'):
            raise ValueError('Each index must be sealed against the audited graph')
    return manifest,files


def browse_manifest(config):
    if config.get('KNOWLEDGE_CATALOG_MANIFEST'):
        manifest,_=catalog_artifacts(config['KNOWLEDGE_CATALOG_MANIFEST'])
        if manifest['id']!=config['DEMO_KB_SCHEMA']:raise ValueError('Catalog and configured view differ')
        return manifest
    if 'default_transaction_read_only' not in config['DATABASE_URL']:
        raise ValueError('Preparation requires an explicitly read-only database connection')
    schema=config['DEMO_KB_SCHEMA']
    if not re.fullmatch(r'demo_[a-z0-9_]{1,57}',schema):raise ValueError('An immutable browse schema is required')
    engine=create_engine(config['DATABASE_URL'])
    try:
        with engine.connect() as connection:
            if connection.execute(text('SHOW default_transaction_read_only')).scalar()!='on':
                raise ValueError('Database is not read-only')
            values=dict(connection.execute(text('SELECT key,value FROM "'+schema+'".kb_meta '
                "WHERE key IN ('demo_manifest','install_receipt')")).all())
            if not values.get('install_receipt'):raise ValueError('Browse view installation is incomplete')
            manifest=values['demo_manifest']
            return json.loads(manifest) if isinstance(manifest,str) else manifest
    finally:engine.dispose()


def validate_pair(pointer,entity,quality,profile,browse):
    if (pointer.get('schema')!='qualified_knowledge_graph_v4' or
            pointer.get('state')!='accepted_effective_knowledge_graph'):
        raise ValueError('Only formally accepted graph snapshots can be staged')
    if entity['base_quality_descriptor']!=pointer['quality_extension']:
        raise ValueError('Entity layer belongs to a different scientific baseline')
    versions={'entity_release':entity['release_id'],'quality_release':quality['release_id']}
    if browse.get('versions')!=versions:
        raise ValueError('Browse view is from another entity/scientific release; prepare a matching view first')
    if entity.get('audit') or browse.get('occurrence_database'):
        if not entity.get('audit') or entity['audit']!=browse.get('occurrence_sha256') or browse.get('edition')!=entity.get('version') or not browse.get('occurrence_database'):
            raise ValueError('Occurrence graph and entity release differ')
    if profile['pins']['quality_release']!=quality['release_id']:
        raise ValueError('Corpus belongs to another scientific baseline; a separate migration is required')
    if pointer['papers']!=quality['papers'] or pointer['records']!=quality['records']:
        raise ValueError('Scientific inventory counts differ from its accepted manifest')


def freeze_code(source,destination):
    files=[]
    for tree in ('metabolic-agent/backend/app','scripts'):
        for path in sorted((source/tree).rglob('*.py')):
            if '__pycache__' in path.parts:continue
            if path.is_symlink():raise ValueError('Worker source must not contain redirected code')
            files.append(path)
    if sum(path.stat().st_size for path in files)>16*1024*1024:
        raise ValueError('Worker code exceeds the preparation budget')
    hashes={}
    for path in files:
        relative=path.relative_to(source);output=destination/relative
        output.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        shutil.copyfile(path,output);output.chmod(0o400)
        hashes[str(relative)]=file_hash(output)
    return hashes


def prepare(source,source_config,pointer_path,root,port,query_python,catalog=None):
    source=Path(source).resolve();root=Path(root).resolve();root.mkdir(parents=True,exist_ok=True,mode=0o700)
    if root.stat().st_mode&0o077:raise ValueError('Prepared releases require a private directory')
    if not 1024<=port<=65535:raise ValueError('Worker port must be unprivileged')
    config=private_config(source_config)
    if catalog is not None:
        full,_=catalog_artifacts(catalog);config['KNOWLEDGE_CATALOG_MANIFEST']=str(Path(catalog).resolve());config['DEMO_KB_SCHEMA']=full['id']
    raw=Path(pointer_path).read_bytes();pointer=json.loads(raw)
    entity=signed_manifest(pointer['entity_extension'],'entity_identity_extension_v1')
    quality=signed_manifest(pointer['quality_extension'],'kg_quality_v2')
    verify_code(pointer['entity_extension'],entity)
    profile_raw=Path(config['CORPUS_PROFILE']).read_bytes();profile=json.loads(profile_raw)
    browse=browse_manifest(config);validate_pair(pointer,entity,quality,profile,browse)
    baseline_alias=Path(profile['pins']['quality_baseline'])
    baseline=baseline_alias.resolve(strict=True);corpus=Path(profile['corpus']['manifest'])
    corpus_hash=file_hash(corpus)
    if corpus_hash!=profile['corpus']['manifest_sha256']:raise ValueError('Corpus manifest checksum differs')
    if file_hash(profile['pins']['quality_config'])!=profile['pins']['quality_config_sha256']:
        raise ValueError('Corpus scientific configuration checksum differs')
    # Initial legacy profile is byte-identical. A later entity layer gets a new
    # profile fingerprint, without modifying the producer's original profile.
    pointer_hash=hashlib.sha256(raw).hexdigest()
    if (profile['pins']['entity_release']!=entity['release_id'] or profile['pins']['pointer_sha256']!=pointer_hash):
        profile['pins'].update(entity_release=entity['release_id'],pointer_sha256=pointer_hash)
        profile_raw=json.dumps(profile,sort_keys=True,ensure_ascii=False,indent=2).encode()+b'\n'
    folder=Path(tempfile.mkdtemp(prefix='release-',dir=root));folder.chmod(0o700)
    snapshot=folder/'pointer.json';snapshot.write_bytes(raw);snapshot.chmod(0o600)
    frozen_profile=folder/'profile.json';frozen_profile.write_bytes(profile_raw);frozen_profile.chmod(0o600)
    frozen_catalog=None
    if catalog is not None:
        frozen_catalog=folder/'catalog.json';frozen_catalog.write_bytes(Path(catalog).read_bytes());frozen_catalog.chmod(0o600)
    code=folder/'code';hashes=freeze_code(source,code)
    names=('DATABASE_URL','KNOWLEDGE_API_TOKEN','KNOWLEDGE_MAX_RESPONSE_BYTES','DEMO_KB_SCHEMA',
        'NEO4J_TIMEOUT_SECONDS','NEO4J_MAX_RESPONSE_BYTES')
    values={key:config[key] for key in names if config.get(key)}
    values.update(DATA_DIR=str(folder/'data'),NEO4J_ENABLED='true',NEO4J_ENDPOINT='http://127.0.0.1:1',
        NEO4J_ENTITY_RELEASE=entity['release_id'],NEO4J_QUALITY_RELEASE=quality['release_id'],
        NEO4J_POINTER_PATH=str(snapshot),NEO4J_QUERY_PYTHON=str(Path(query_python).resolve()),
        NEO4J_QUERY_SCRIPT=str(code/'scripts/query_pinned_graph.py'),NEO4J_PINNED_RELEASE='true',
        CORPUS_ENABLED='true',CORPUS_PROFILE=str(frozen_profile),CORPUS_POINTER_SNAPSHOT=str(snapshot),
        KNOWLEDGE_BUNDLE_MANIFEST=str(folder/'manifest.json'))
    if frozen_catalog is not None:
        values['KNOWLEDGE_CATALOG_MANIFEST']=str(frozen_catalog);values.pop('DATABASE_URL',None)
    worker_config=folder/'worker.env';write_config(worker_config,values)
    worker=Worker(url='http://127.0.0.1:'+str(port),config_file=str(worker_config))
    bundle,artifacts=reconstruct(folder,values,browse)
    private_json(folder/'manifest.json',bundle.model_dump());private_json(folder/'runtime.json',worker.model_dump())
    private_json(folder/'prepared.json',{'artifacts':artifacts,'code_root':str(code),
        'upstream_code':entity['code_sha256'],'pointer':str(snapshot),
        'aliases':{str(baseline_alias):str(baseline)}})
    return folder,bundle


def code_hashes(root):
    root=Path(root)
    paths=list(root.rglob('*'))
    if any(path.is_symlink() or '__pycache__' in path.parts for path in paths):
        raise ValueError('Frozen code contains redirects or unsealed bytecode')
    files=[path for path in paths if path.is_file()]
    if any(path.suffix!='.py' for path in files) or sum(path.stat().st_size for path in files)>16*1024*1024:
        raise ValueError('Frozen code contains unsupported files or exceeds its budget')
    return {str(path.relative_to(root)):file_hash(path) for path in sorted(files)}


def reconstruct(folder,config,browse):
    folder=Path(folder).resolve();code=folder/'code'
    paths={'CORPUS_PROFILE':folder/'profile.json','CORPUS_POINTER_SNAPSHOT':folder/'pointer.json',
        'NEO4J_POINTER_PATH':folder/'pointer.json','NEO4J_QUERY_SCRIPT':code/'scripts/query_pinned_graph.py',
        'KNOWLEDGE_BUNDLE_MANIFEST':folder/'manifest.json'}
    if config.get('KNOWLEDGE_CATALOG_MANIFEST'):paths['KNOWLEDGE_CATALOG_MANIFEST']=folder/'catalog.json'
    if any(config.get(key)!=str(path) for key,path in paths.items()) or config.get('NEO4J_PINNED_RELEASE')!='true':
        raise ValueError('Worker entry paths do not match its immutable prepared directory')
    pointer=read_json(folder/'pointer.json');profile=read_json(folder/'profile.json')
    entity=signed_manifest(pointer['entity_extension'],'entity_identity_extension_v1')
    quality=signed_manifest(pointer['quality_extension'],'kg_quality_v2')
    verify_code(pointer['entity_extension'],entity)
    validate_pair(pointer,entity,quality,profile,browse)
    versions={'entity_release':entity['release_id'],'quality_release':quality['release_id']}
    if any(profile['pins'][key]!=value for key,value in versions.items()):raise ValueError('Profile pins differ from accepted release')
    if config['NEO4J_ENTITY_RELEASE']!=versions['entity_release'] or config['NEO4J_QUALITY_RELEASE']!=versions['quality_release']:
        raise ValueError('Worker pins differ from accepted release')
    pointer_hash=file_hash(folder/'pointer.json')
    if profile['pins']['pointer_sha256']!=pointer_hash:raise ValueError('Profile pointer fingerprint differs')
    baseline=Path(profile['pins']['quality_baseline']).resolve(strict=True)
    corpus=Path(profile['corpus']['manifest']);corpus_hash=file_hash(corpus)
    if corpus_hash!=profile['corpus']['manifest_sha256']:raise ValueError('Corpus fingerprint differs')
    qconfig=Path(profile['pins']['quality_config']);qconfig_hash=file_hash(qconfig)
    if qconfig_hash!=profile['pins']['quality_config_sha256'] or read_json(qconfig)['input_release']!=profile['corpus']['version']:
        raise ValueError('Corpus scientific configuration differs')
    hashes=code_hashes(code)
    pins=Pins(**versions,corpus_version=profile['corpus']['version'],
        profile_fingerprint=file_hash(folder/'profile.json'),demo_schema=config['DEMO_KB_SCHEMA'])
    bundle=Bundle.seal(source_release=pointer['release_id'],pins=pins,papers=pointer['papers'],records=pointer['records'],
        components={'raw_baseline':file_hash(baseline),'quality_manifest':sha256(quality),'entity_manifest':sha256(entity),
            'pointer':pointer_hash,'corpus_manifest':corpus_hash,'reader_code':sha256({'worker':hashes,'upstream':entity['code_sha256']}),
            'browse_manifest':sha256(browse)})
    files=[folder/'pointer.json',folder/'profile.json',folder/'worker.env',baseline,corpus,qconfig,
        Path(pointer['entity_extension']['manifest_path']),Path(pointer['quality_extension']['manifest_path'])]
    for descriptor in (pointer['entity_extension'],pointer['quality_extension']):
        if descriptor.get('config_path'):files.append(Path(descriptor['config_path']))
    artifacts={str(path):file_hash(path) for path in files}
    artifacts.update({str(code/key):value for key,value in hashes.items()})
    if config.get('KNOWLEDGE_CATALOG_MANIFEST'):
        catalog,extra=catalog_artifacts(config['KNOWLEDGE_CATALOG_MANIFEST'])
        if (catalog['counts']['papers']!=bundle.papers or catalog['counts']['records']!=bundle.records or
                catalog['corpus_profile_sha256']!=pins.profile_fingerprint or catalog['pointer_sha256']!=pointer_hash):raise ValueError('Full-library input population/profile differs')
        expected_input=sha256({'pointer':pointer_hash,'baseline':bundle.components.raw_baseline,
            'entity':pointer['entity_extension']['manifest_sha256'],'corpus':profile['corpus']['manifest_sha256']})
        if (catalog['input_identity']!=expected_input or
                Path(catalog['baseline']).resolve()!=baseline or
                Path(catalog['decisions']).resolve()!=(Path(pointer['entity_extension']['manifest_path']).parent/'decisions.sqlite').resolve() or
                Path(catalog['input_project']).resolve()!=Path(read_json(qconfig)['input_project']).resolve()):
            raise ValueError('Catalog original/identity input references differ from accepted resources')
        artifacts.update(extra)
    return bundle,artifacts


def validate_prepared(folder,bundle,worker):
    folder=Path(folder).resolve();stored=Bundle.verified(read_json(folder/'manifest.json'))
    if stored!=bundle or Worker.model_validate(read_json(folder/'runtime.json'))!=worker or Path(worker.config_file)!=folder/'worker.env':
        raise ValueError('Prepared deployment metadata differs from registered release')
    config=private_config(worker.config_file)
    actual,artifacts=reconstruct(folder,config,browse_manifest(config))
    if actual!=bundle:raise ValueError('Actual inputs do not reconstruct the registered knowledge identity')
    prepared=read_json(folder/'prepared.json')
    if prepared.get('artifacts')!=artifacts or prepared.get('code_root')!=str(folder/'code') or prepared.get('pointer')!=str(folder/'pointer.json'):
        raise ValueError('Prepared file inventory is incomplete or changed')
    for alias,target in prepared.get('aliases',{}).items():
        if str(Path(alias).resolve(strict=True))!=target:raise ValueError('Published artifact alias changed')
    return config
