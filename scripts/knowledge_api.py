"""Run the independent read-only API with an explicit private configuration."""
from __future__ import annotations

import argparse
import ipaddress
import logging
import os
from pathlib import Path
import sys


def main():
    from dotenv import dotenv_values
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', required=True, type=int)
    args = parser.parse_args()
    if not ipaddress.ip_address(args.host).is_loopback or not 1024 <= args.port <= 65535:
        raise ValueError('This entry point only permits an unprivileged loopback listener')
    if not args.config.is_file() or args.config.stat().st_mode & 0o077:
        raise PermissionError('Knowledge configuration must exist and have mode 0600')
    allowed = {'DATA_DIR', 'DATABASE_URL', 'DEMO_KB_SCHEMA', 'KNOWLEDGE_API_TOKEN',
               'KNOWLEDGE_MAX_RESPONSE_BYTES', 'NEO4J_ENABLED', 'NEO4J_ENDPOINT',
               'NEO4J_ENTITY_RELEASE', 'NEO4J_QUALITY_RELEASE', 'NEO4J_TIMEOUT_SECONDS',
               'NEO4J_MAX_RESPONSE_BYTES', 'NEO4J_POINTER_PATH', 'NEO4J_QUERY_PYTHON',
               'NEO4J_QUERY_SCRIPT', 'CORPUS_ENABLED', 'CORPUS_PROFILE',
               'CORPUS_POINTER_SNAPSHOT', 'NEO4J_PINNED_RELEASE', 'KNOWLEDGE_BUNDLE_MANIFEST','KNOWLEDGE_CATALOG_MANIFEST'}
    # Do not inherit chat, model or recursive knowledge credentials from the parent.
    for name in list(os.environ):
        if name.endswith('_API_KEY') or name.startswith(('KNOWLEDGE_', 'NEO4J_', 'CORPUS_')) or name == 'DATABASE_URL':
            os.environ.pop(name)
    values = dict(dotenv_values(args.config))
    if set(values) - allowed:
        raise ValueError('Knowledge configuration contains unsupported fields')
    os.environ.update({key: value or '' for key, value in values.items()})
    os.environ.update(KNOWLEDGE_API_URL='', KB_VECTOR_ENABLED='false', NEO4J_SEMANTIC_ENABLED='false',
                      PYTHONDONTWRITEBYTECODE='1')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'metabolic-agent/backend'))
    from app.config import get_settings
    from app.knowledge.api import create_app
    from app.knowledge.service import KnowledgeService
    import uvicorn
    settings = get_settings()
    application = create_app(settings.knowledge_api_token, KnowledgeService(),
                             max_response_bytes=settings.knowledge_max_response_bytes)
    uvicorn.run(application, host=args.host, port=args.port, workers=1, access_log=False, log_level='warning')


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    try:
        main()
    except Exception as error:
        from app.knowledge.releases.diagnostics import safe_traceback
        logging.getLogger(__name__).error('Knowledge startup failed:\n%s', safe_traceback(error))
        raise SystemExit(1)
