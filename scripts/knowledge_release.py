"""Local-only preparation, staging, fresh validation and atomic activation/rollback."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'metabolic-agent/backend'))

from app.knowledge.releases.models import Bundle,Worker
from app.knowledge.releases.store import Registry,read_json
from app.knowledge.releases.diagnostics import safe_traceback
from release_tools.artifacts import prepare
from release_tools.probe import probe


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    build=commands.add_parser('prepare')
    for flag in ('source-config','pointer','root','query-python'):build.add_argument('--'+flag,type=Path,required=True)
    build.add_argument('--port',type=int,required=True)
    build.add_argument('--catalog',type=Path)
    for name in ('stage','check','activate','rollback','status'):
        command=commands.add_parser(name);command.add_argument('--registry',type=Path,required=True)
        if name=='stage':
            command.add_argument('--prepared',type=Path,required=True)
            command.add_argument('--auth-config',type=Path,required=True)
        elif name!='status':command.add_argument('--release',required=True)
        if name in ('activate','rollback'):command.add_argument('--expected-generation',type=int,required=True)
    args=parser.parse_args()
    if args.command=='prepare':
        folder,bundle=prepare(ROOT,args.source_config,args.pointer,args.root,args.port,args.query_python,args.catalog)
        # Private paths stay in the caller-selected controlled root; stdout is safe metadata only.
        print(json.dumps({'prepared':True,'release_id':bundle.release_id}));return
    registry=Registry(args.registry,create=args.command=='stage')
    if args.command=='stage':
        bundle=Bundle.verified(read_json(args.prepared/'manifest.json'))
        worker=Worker.model_validate(read_json(args.prepared/'runtime.json'))
        from release_tools.artifacts import validate_prepared
        validate_prepared(args.prepared,bundle,worker)
        registry.bind_auth(args.auth_config)
        print(json.dumps({'staged':registry.stage(bundle,worker)}));return
    if args.command=='status':
        print(json.dumps(registry.state()));return
    if args.command=='check':
        print(json.dumps(probe(registry.load(args.release),registry.worker(args.release),token=registry.gateway_token()),ensure_ascii=False));return
    state=registry.activate(args.release,expected_generation=args.expected_generation,
        probe=lambda bundle,worker:probe(bundle,worker,token=registry.gateway_token()),rollback=args.command=='rollback')
    print(json.dumps({'active':state['active'],'generation':state['generation']}))


if __name__=='__main__':
    try:main()
    except Exception as error:
        print(safe_traceback(error),file=sys.stderr)
        raise SystemExit(1)
