"""Read an accepted retained entity release; never mutate upstream code or graph state."""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
from pathlib import Path
import sys
import traceback


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,
        allow_nan=False).encode()).hexdigest()


def read_document(path):
    path=Path(path)
    if not path.is_file() or path.is_symlink() or path.stat().st_size>8*1024*1024:
        raise ValueError('Published release metadata is missing, redirected or too large')
    data=json.loads(path.read_bytes())
    if not isinstance(data,dict):raise ValueError('Published release metadata must be an object')
    return data


def accepted_entity(pointer, manifest, read_release):
    descriptor=pointer.get('entity_extension') or {}
    if (pointer.get('state')!='accepted_effective_knowledge_graph' or
            pointer.get('schema')!='qualified_knowledge_graph_v4' or descriptor.get('trial_id')):
        raise ValueError('Pinned entity reader only accepts formal published releases')
    if (manifest.get('schema')!='entity_identity_extension_v1' or
            manifest.get('release_id')!=descriptor.get('release_id') or
            digest(manifest)!=descriptor.get('manifest_sha256') or
            manifest.get('base_quality_descriptor')!=pointer.get('quality_extension')):
        raise ValueError('Pinned entity manifest or scientific baseline does not match')
    expected={'state':'accepted','sha':descriptor['manifest_sha256'],
        'quality':pointer['quality_extension']['release_id']}
    if read_release(descriptor['release_id'])!=[expected]:
        raise ValueError('Requested retained entity release is not accepted with this manifest and baseline')
    return descriptor,manifest


def verify_code(descriptor, manifest):
    root=Path(descriptor['skill_dir'])
    expected=manifest.get('code_sha256')
    if not isinstance(expected,dict) or not expected or len(expected)>10000:
        raise ValueError('Published reader code fingerprints are missing')
    actual={}
    total=0
    for path in sorted(root.rglob('*')):
        if not path.is_file() or '__pycache__' in path.parts or '.pytest_cache' in path.parts:continue
        if path.is_symlink():raise ValueError('Redirected published reader code is not allowed')
        total+=path.stat().st_size
        if total>32*1024*1024:raise ValueError('Published reader code exceeds the operator review budget')
        actual[str(path.relative_to(root))]=hashlib.sha256(path.read_bytes()).hexdigest()
    if actual!=expected:raise ValueError('Published reader code differs from its accepted fingerprint')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pointer',type=Path,required=True)
    parser.add_argument('--search',action='store_true')
    parser.add_argument('--stats',action='store_true')
    parser.add_argument('--admission-loop',action='store_true')
    parser.add_argument('--query',default='')
    parser.add_argument('--record-id')
    parser.add_argument('--limit',type=int,default=3)
    parser.add_argument('--kind')
    parser.add_argument('--taxon')
    parser.add_argument('--paper-offset',type=int,default=0)
    args=parser.parse_args()
    if not args.pointer.is_absolute() or args.pointer.stat().st_mode&0o077:
        raise ValueError('Pinned pointer must be an owner-only controlled snapshot')
    if not 1<=args.limit<=5 or not 0<=args.paper_offset<=500:
        raise ValueError('Pinned query window is outside the supported budget')
    pointer=read_document(args.pointer)
    descriptor=pointer.get('entity_extension') or {}
    manifest=read_document(descriptor['manifest_path'])
    # Verify source before importing its executable Python modules.
    if digest(manifest)!=descriptor.get('manifest_sha256'):raise ValueError('Reader manifest fingerprint differs')
    verify_code(descriptor,manifest)
    sys.path.insert(0,str(Path(descriptor['skill_dir'])/'scripts'))
    query=importlib.import_module('kg_quality.entity_v3.query')
    common=importlib.import_module('kg_quality.entity_v3.common')
    config=common.settings(descriptor['config_path'])
    config['current_pointer']=str(args.pointer)
    held=None
    if args.admission_loop:
        import atexit
        from kg_quality import project
        from .readonly_cache import Connections,fingerprints
        held=Connections(project.graph);project.graph=held
        common.code_fingerprint=fingerprints(common.code_fingerprint)
        atexit.register(held.close)

    def pinned_current(configuration):
        frozen_pointer=read_document(configuration['current_pointer'])
        frozen_descriptor=frozen_pointer['entity_extension']
        frozen_manifest=read_document(frozen_descriptor['manifest_path'])
        common.assert_frozen(configuration,Path(frozen_descriptor['manifest_path']).parent)
        common.assert_decisions(Path(frozen_descriptor['manifest_path']).parent)
        graph=common.base_graph(configuration,frozen_descriptor['release_id']+'_pinned_guard')
        try:
            return accepted_entity(frozen_pointer,frozen_manifest,lambda identity:graph.query(
                'MATCH(v:KGIRelease {id:$release}) RETURN v.state AS state,v.manifest_sha256 AS sha,'
                'v.base_quality_release_id AS quality',{'release':identity}))
        finally:graph.close()

    # This assignment is confined to this dedicated subprocess. Upstream source,
    # global active pointers and other running interpreters are not modified.
    query.current=pinned_current
    pinned_current(config)
    if args.admission_loop:
        while True:
            line=sys.stdin.buffer.readline(32)
            if not line:break
            if line!=b'check\n':raise ValueError('Invalid private admission command')
            pinned_current(config)
            print(json.dumps({'admitted':True,'entity_release':descriptor['release_id'],
                'quality_release':pointer['quality_extension']['release_id']}),flush=True)
    elif args.search:
        result=query.search(config,args.query,args.limit,args.kind,args.taxon,
            paper_offset=args.paper_offset,release_id=descriptor['release_id'])
        result['normalization_state']='accepted_pinned_entity_version'
        print(json.dumps(result,ensure_ascii=False,allow_nan=False))
    elif args.stats:
        print(json.dumps({'state':'running','release_id':descriptor['release_id'],
            'quality_release_id':pointer['quality_extension']['release_id'],'entity_counts':manifest['counts'],
            'normalization_state':'accepted_pinned_entity_version'},ensure_ascii=False))
    elif args.record_id:
        query.main_from_pointer(args.pointer,['--pointer',str(args.pointer),'--record-id='+args.record_id,'--limit','1'])
    else:raise ValueError('Choose exactly one read-only pinned operation')


if __name__=='__main__':
    try:main()
    except Exception as error:
        for frame in traceback.extract_tb(error.__traceback__):
            print(f'{Path(frame.filename).name}:{frame.lineno} in {frame.name}',file=sys.stderr)
        print(type(error).__name__+': pinned release query failed',file=sys.stderr)
        raise SystemExit(1)
