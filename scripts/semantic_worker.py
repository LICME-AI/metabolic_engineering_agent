"""Private JSON-lines worker: local encoding or read-only graph/source recovery."""
import argparse
import json
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))


def emit(value):
    print(json.dumps(value, ensure_ascii=False, allow_nan=False), flush=True)


def main():
    from app.semantic.scope import Scope
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--role', choices=['encoder', 'graph'], required=True)
    parser.add_argument('--validate', action='store_true')
    args = parser.parse_args()
    scope = Scope(args.profile, require_compatibility=not args.validate)
    if args.role == 'encoder':
        from app.semantic.encoder import QueryEncoder
        worker = QueryEncoder(scope)
    else:
        from app.semantic.graph import GraphRetriever
        worker = GraphRetriever(scope)
    ready = {'type': 'ready', 'role': args.role, 'profile_fingerprint': scope.fingerprint}
    if args.role == 'encoder':
        import importlib.metadata
        ready['libraries'] = {name: importlib.metadata.version(name) for name in
            ['torch', 'transformers', 'sentence-transformers', 'tokenizers', 'numpy', 'safetensors']}
    emit(ready)
    try:
        for raw in sys.stdin.buffer:
            if len(raw) > 65536:
                raise ValueError('Private worker request exceeds budget')
            request = json.loads(raw)
            identity = request.get('id')
            try:
                scope.assert_current()
                if args.role == 'encoder':
                    operation = request['op']
                    if operation not in {'query', 'document'} or operation == 'document' and not args.validate:
                        raise ValueError('Document recomputation is only available in explicit validation mode')
                    result = {'vector': worker.encode(request['text'], query=operation == 'query')}
                elif request['op'] == 'search':
                    result = worker.search(request['vector'], request.get('limit', 5), request.get('paper_id'))
                elif request['op'] in {'read', 'validate_read'}:
                    if request['op'] == 'validate_read' and not args.validate:
                        raise ValueError('Vector extraction is only available in explicit validation mode')
                    result = worker.read(request['chunk_id'], include_vector=request['op'] == 'validate_read')
                else:
                    raise ValueError('Unknown private operation')
                scope.assert_current()
                emit({'id': identity, 'ok': True, 'result': result})
            except Exception as exc:
                diagnostic = traceback.format_exc()
                if hasattr(worker, 'password'):
                    diagnostic = diagnostic.replace(worker.password, '[redacted]')
                print(diagnostic, file=sys.stderr, flush=True)
                message = str(exc)
                if hasattr(worker, 'password'):
                    message = message.replace(worker.password, '[redacted]')
                emit({'id': identity, 'ok': False, 'error': message[:500]})
    finally:
        if hasattr(worker, 'close'):
            worker.close()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr, flush=True)
        raise SystemExit(1)
