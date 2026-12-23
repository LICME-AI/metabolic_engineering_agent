"""Disable both vector lanes and configure standalone published source reading."""
import argparse
import json
from pathlib import Path
import sys
import traceback

from dotenv import dotenv_values
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
from app.corpus.scope import CorpusScope
from app.neo4j.operator_config import atomic_write, backup, rewrite, unchanged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/server.env')
    parser.add_argument('--source-profile', type=Path)
    parser.add_argument('--profile', type=Path, default=ROOT / 'data/corpus/v1/profile.json')
    args = parser.parse_args()
    values = dotenv_values(args.config)
    health = httpx.get(values['PUBLIC_BASE_URL'].rstrip('/') + '/api/health', trust_env=False, timeout=5)
    health.raise_for_status()
    if health.json().get('active_runs') != 0:
        raise RuntimeError('请等当前运行结束后再切换。')
    source = args.source_profile or Path(values['NEO4J_SEMANTIC_PROFILE'])
    previous = json.loads(source.read_text())
    data = {'schema': 'metabolic_corpus_profile_v1', 'pins': previous['pins'],
            'corpus': {k: previous['corpus'][k] for k in ('version', 'manifest', 'manifest_sha256')},
            'limits': {'max_source_bytes': 32*1024*1024, 'max_output_chars': 6000, 'max_output_lines': 100}}
    raw = json.dumps(data, ensure_ascii=False, indent=2)+'\n'
    if args.profile.exists() and args.profile.read_text() != raw:
        raise ValueError('目标原文配置已存在且内容不同，请提供新版本路径。')
    if not args.profile.exists():
        args.profile.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(args.profile, raw.encode())
    scope = CorpusScope(args.profile)
    if (scope.pins['entity_release'] != values['NEO4J_ENTITY_RELEASE'] or
            scope.pins['quality_release'] != values['NEO4J_QUALITY_RELEASE']):
        raise ValueError('网站与原文版本不一致。')
    config_raw = args.config.read_bytes()
    destination = ROOT / 'outputs/server/backups'
    destination.mkdir(parents=True, exist_ok=True)
    backup(destination, config_raw)
    unchanged(args.config, config_raw)
    atomic_write(args.config, rewrite(config_raw, {'NEO4J_SEMANTIC_ENABLED': 'false', 'KB_VECTOR_ENABLED': 'false',
                           'CORPUS_ENABLED': 'true', 'CORPUS_PROFILE': str(args.profile.resolve())}))
    print(json.dumps({'vector_enabled': False, 'corpus_enabled': True,
                      'versions': scope.versions(), 'requires_restart': True}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
