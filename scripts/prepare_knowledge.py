"""Create separate private knowledge configs without copying chat or model secrets."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import secrets
import traceback


def write_private(path, values):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as stream:
        stream.write(''.join(f'{key}={json.dumps(value, ensure_ascii=False)}\n' for key, value in values.items()))


def main():
    from dotenv import dotenv_values
    from sqlalchemy.engine import make_url
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-config', type=Path, required=True)
    parser.add_argument('--service-output', type=Path, required=True)
    parser.add_argument('--client-output', type=Path, required=True)
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--client-url', required=True)
    args = parser.parse_args()
    for output in (args.service_output, args.client_output):
        if output.exists() or output.is_symlink():
            raise FileExistsError('Refusing to replace an existing knowledge configuration')
        if not output.parent.is_dir():
            raise FileNotFoundError('Create the configuration parent directory first')
    if args.source_config.stat().st_mode & 0o077 or not args.data_dir.is_absolute():
        raise ValueError('Source configuration must be private; data path must be absolute')
    source = dict(dotenv_values(args.source_config))
    names = ('NEO4J_ENABLED', 'NEO4J_ENDPOINT', 'NEO4J_ENTITY_RELEASE', 'NEO4J_QUALITY_RELEASE',
             'NEO4J_TIMEOUT_SECONDS', 'NEO4J_MAX_RESPONSE_BYTES', 'NEO4J_POINTER_PATH',
             'NEO4J_QUERY_PYTHON', 'NEO4J_QUERY_SCRIPT', 'CORPUS_ENABLED', 'CORPUS_PROFILE', 'DEMO_KB_SCHEMA')
    service = {key: source[key] for key in names if source.get(key)}
    profile = Path(source['CORPUS_PROFILE'])
    raw = profile.read_bytes()
    data = json.loads(raw)
    if (source['NEO4J_ENTITY_RELEASE'] != data['pins']['entity_release'] or
            source['NEO4J_QUALITY_RELEASE'] != data['pins']['quality_release']):
        raise ValueError('Source graph and corpus versions differ')
    url = source.get('DATABASE_URL')
    if not url:
        from pgserver.utils import PostmasterInfo
        info = PostmasterInfo.read_from_pgdata(Path(source['DATA_DIR']) / 'pg')
        if info is None or info.pid is None:
            raise RuntimeError('Existing database is not running; this command will not start it')
        os.kill(info.pid, 0)
        url = info.get_uri()
    database = make_url(url).set(drivername='postgresql+psycopg').update_query_dict({
        'options': '-c default_transaction_read_only=on -c statement_timeout=30000'})
    token = secrets.token_urlsafe(48)
    service.update(DATA_DIR=str(args.data_dir), DATABASE_URL=database.render_as_string(hide_password=False),
                   KNOWLEDGE_API_TOKEN=token, KNOWLEDGE_MAX_RESPONSE_BYTES='1048576')
    client = {'KNOWLEDGE_API_URL': args.client_url, 'KNOWLEDGE_API_TOKEN': token,
              'KNOWLEDGE_CORPUS_VERSION': data['corpus']['version'],
              'KNOWLEDGE_PROFILE_FINGERPRINT': hashlib.sha256(raw).hexdigest(),
              'NEO4J_ENABLED': 'true', 'NEO4J_ENTITY_RELEASE': source['NEO4J_ENTITY_RELEASE'],
              'NEO4J_QUALITY_RELEASE': source['NEO4J_QUALITY_RELEASE'], 'CORPUS_ENABLED': 'true',
              'NEO4J_SEMANTIC_ENABLED': 'false', 'KB_VECTOR_ENABLED': 'false',
              'DEMO_KB_SCHEMA': source.get('DEMO_KB_SCHEMA') or 'public'}
    # Validate the endpoint and pins before persisting either file.
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'metabolic-agent/backend'))
    from app.knowledge.client import KnowledgeClient
    from app.knowledge.contracts import Pins
    KnowledgeClient(args.client_url, token, Pins(entity_release=source['NEO4J_ENTITY_RELEASE'],
        quality_release=source['NEO4J_QUALITY_RELEASE'], corpus_version=data['corpus']['version'],
        profile_fingerprint=hashlib.sha256(raw).hexdigest(), demo_schema=client['DEMO_KB_SCHEMA']))
    write_private(args.service_output, service)
    write_private(args.client_output, client)
    print('Created two private knowledge configurations. No service or database was started.')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        logging.getLogger(__name__).error('Knowledge preparation failed:\n%s', traceback.format_exc())
        raise SystemExit(1)
