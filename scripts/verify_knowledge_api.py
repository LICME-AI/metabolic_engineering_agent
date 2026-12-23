"""Verify a temporary loopback service against real read-only knowledge, then stop it."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback


def main():
    from dotenv import dotenv_values
    import httpx
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--service-config', required=True, type=Path)
    parser.add_argument('--client-config', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--port', required=True, type=int)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError('Use a new output path for every verification')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parents[1]
    values = dict(dotenv_values(args.service_config))
    client_values = dict(dotenv_values(args.client_config))
    url = f'http://127.0.0.1:{args.port}'
    if client_values['KNOWLEDGE_API_URL'] != url:
        raise ValueError('Verification client URL and loopback listener must agree')
    sys.path.insert(0, str(root / 'metabolic-agent/backend'))
    from app.knowledge.client import KnowledgeClient
    from app.knowledge.contracts import Pins
    pins = Pins(entity_release=client_values['NEO4J_ENTITY_RELEASE'],
                quality_release=client_values['NEO4J_QUALITY_RELEASE'],
                corpus_version=client_values['KNOWLEDGE_CORPUS_VERSION'],
                profile_fingerprint=client_values['KNOWLEDGE_PROFILE_FINGERPRINT'],
                demo_schema=client_values['DEMO_KB_SCHEMA'])
    pointer = Path(values['NEO4J_POINTER_PATH'])
    before = hashlib.sha256(pointer.read_bytes()).hexdigest()
    client = KnowledgeClient(url, client_values['KNOWLEDGE_API_TOKEN'], pins)
    log_path = args.output.with_suffix('.log')
    receipt = {'passed': False, 'read_only': True, 'paid_model_calls': 0, 'operations': {}}
    log = log_path.open('x', encoding='utf-8')
    process = subprocess.Popen([sys.executable, str(root / 'scripts/knowledge_api.py'),
        '--config', str(args.service_config), '--port', str(args.port)], stdout=log, stderr=log)
    try:
        with httpx.Client(trust_env=False, timeout=2) as probe:
            deadline = time.monotonic() + 45
            while True:
                if process.poll() is not None:
                    raise RuntimeError('Temporary knowledge API exited; inspect its log')
                try:
                    ready = probe.get(url + '/health').status_code == 200
                except httpx.ConnectError:
                    logging.getLogger(__name__).debug('Service startup pending:\n%s', traceback.format_exc())
                    ready = False
                if ready:
                    break
                if time.monotonic() > deadline:
                    raise TimeoutError('Knowledge service startup exceeded 45 seconds')
                time.sleep(0.2)
            if probe.post(url + '/v1/query', json={}).status_code != 401:
                raise AssertionError('Anonymous knowledge access was not rejected')
            receipt['anonymous_status'] = 401
        def query(name, **arguments):
            start = time.monotonic()
            data = client.query(name, arguments, kb_schema=pins.demo_schema if name.startswith('kb.') else None)
            receipt['operations'][name] = {'seconds': round(time.monotonic() - start, 3)}
            return data
        query('graph.status')
        graph = query('graph.search', query='glucose', limit=1)
        record_id = next((row.get('record_id') for row in graph['matched_mentions'] if row.get('record_id')), None)
        if not record_id:
            raise AssertionError('Real graph query did not provide a record for verification')
        record = query('graph.record', record_id=record_id)
        if record['state'] != 'found':
            raise AssertionError('Graph record read failed')
        query('corpus.status')
        papers = query('corpus.find', query='coumaric', limit=1)['papers']
        if not papers:
            raise AssertionError('Real corpus discovery returned no verification paper')
        passage = query('corpus.read', paper_id=papers[0]['paper_id'], line_from=1, line_to=10)
        if passage['state'] != 'found' or not passage['passage']['source_sha256']:
            raise AssertionError('Real source was not verified')
        overview = query('kb.overview')
        receipt['display_counts'] = overview['counts']
        query('kb.facets')
        display_papers = query('kb.list_papers')
        query('kb.get_paper', key=display_papers[0]['case_id'])
        query('kb.read_source', paper=display_papers[0]['case_id'], line_from=1, line_to=5)
        records = query('kb.list_records', limit=1)['items']
        display_record = query('kb.get_record', record_id=records[0]['record_id'])
        query('kb.search_chunks', query='glucose', top_k=1)
        entities = query('kb.find_entities', q='', limit=1)
        if not entities:
            raise AssertionError('No display entity available for verification')
        query('kb.get_entity', entity_id=entities[0]['entity_id'])
        query('kb.find_records_by_entity', name_or_id=entities[0]['entity_id'], limit=1)
        evidence = next(ev for row in display_record['rows'] for ev in row.get('evidence', []))
        query('kb.get_evidence', evidence_id=evidence['evidence_id'])
        query('kb.heatmap', group='paper')
        # Exercise actual remote adapter selection, without any local source/CLI paths.
        os.environ.update(client_values)
        os.environ.update(DATA_DIR=str(args.output.parent / 'adapter-data'),
                          DATABASE_URL='postgresql+psycopg://fixture@127.0.0.1:1/unreachable',
                          NEO4J_ENDPOINT='', NEO4J_POINTER_PATH='', NEO4J_QUERY_SCRIPT='',
                          NEO4J_QUERY_PYTHON='', CORPUS_PROFILE='')
        # Empty optional Path environment values become Path('.'); remove them entirely.
        for key in ('NEO4J_POINTER_PATH', 'NEO4J_QUERY_SCRIPT', 'NEO4J_QUERY_PYTHON', 'CORPUS_PROFILE'):
            os.environ.pop(key)
        from app.config import get_settings
        get_settings.cache_clear()
        from app.knowledge.backend import graph_record
        from app.neo4j.client import Connection
        from app.corpus.service import configured
        from app.kb import service as kb
        assert graph_record(Connection.configured(), record_id) == record
        assert configured().find('coumaric', 1)['papers'] == papers
        assert kb.get_record(None, records[0]['record_id']) == display_record
        receipt['adapter_without_local_resources'] = True
        from app.knowledge.snapshots import freeze_citation, replay_citation
        frozen = freeze_citation('record', 'fixture', 'title', '', records[0]['record_id'],
                                 {'_knowledge_record': display_record})
        process.terminate()
        process.wait(timeout=10)
        receipt['offline_snapshot_replay'] = replay_citation({}, frozen)['record'] == display_record
        try:
            client.query('graph.status')
        except Exception:
            logging.getLogger(__name__).info('Expected offline rejection:\n%s', traceback.format_exc())
            receipt['offline_query_rejected'] = True
        else:
            raise AssertionError('Offline query unexpectedly succeeded')
        receipt['pointer_unchanged'] = hashlib.sha256(pointer.read_bytes()).hexdigest() == before
        receipt['pins'] = pins.model_dump()
        receipt['passed'] = all(receipt[name] for name in ('pointer_unchanged', 'offline_snapshot_replay',
                                   'offline_query_rejected', 'adapter_without_local_resources'))
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        receipt['temporary_service_stopped'] = process.poll() is not None
        args.output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        log.close()
    if not receipt['passed']:
        raise RuntimeError('Live knowledge verification did not pass')


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    try:
        main()
    except Exception:
        logging.getLogger(__name__).error('Knowledge verification failed:\n%s', traceback.format_exc())
        raise SystemExit(1)
