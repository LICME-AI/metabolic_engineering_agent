"""Enable an already validated semantic profile without changing the graph or vectors."""
import argparse
import json
from pathlib import Path
import sys
import traceback

import httpx

from server_setup import load_config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/server.env')
    parser.add_argument('--profile', type=Path, required=True)
    args = parser.parse_args()
    values = load_config(args.config)
    from app.semantic.scope import Scope
    from app.neo4j.operator_config import atomic_write, backup, rewrite, unchanged
    scope = Scope(args.profile.resolve())
    if (scope.pins['entity_release'] != values['NEO4J_ENTITY_RELEASE'] or
            scope.pins['quality_release'] != values['NEO4J_QUALITY_RELEASE']):
        raise ValueError('Validated profile does not match application graph pins')
    response = httpx.get(values['PUBLIC_BASE_URL'].rstrip('/') + '/api/health', trust_env=False, timeout=5)
    response.raise_for_status()
    if response.json().get('active_runs') != 0:
        raise RuntimeError('Wait for active runs before switching semantic retrieval')
    raw = args.config.read_bytes()
    destination = ROOT / 'outputs/server/backups'
    destination.mkdir(parents=True, exist_ok=True)
    saved = backup(destination, raw)
    unchanged(args.config, raw)
    atomic_write(args.config, rewrite(raw, {'NEO4J_SEMANTIC_ENABLED': 'true',
        'NEO4J_SEMANTIC_PROFILE': str(scope.path), 'NEO4J_SEMANTIC_TIMEOUT_SECONDS': '60'}))
    print(json.dumps({'enabled': True, 'profile': str(scope.path), 'versions': scope.versions(),
                      'private_backup': str(saved), 'requires_application_restart': True}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
