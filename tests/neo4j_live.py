"""Opt-in live graph/API plus two explicitly simulated agent runs."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import time
import traceback

from dotenv import dotenv_values
import httpx


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def get_json(response):
    response.raise_for_status()
    return response.json()


def probe_run(client, prompt, tool, entity_release, quality_release):
    conv = get_json(client.post('/api/conversations', json={
        'title': '[Neo4j smoke] ' + tool, 'mode': 'qa', 'kb_mode': 'hybrid'}))
    sent = get_json(client.post(f"/api/conversations/{conv['id']}/messages", json={'content': prompt}))
    run_id = sent['run_id']
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        trace = get_json(client.get(f'/api/runs/{run_id}/trace'))
        state = trace['run']['status']
        if state not in ('queued', 'running', 'waiting_user'):
            require(state == 'completed', f"{tool}: {state}: {trace['run'].get('error')}")
            break
        time.sleep(0.5)
    else:
        client.post(f'/api/runs/{run_id}/stop').raise_for_status()
        raise TimeoutError('Simulated graph run timed out')
    require(any(e['type'] == 'step' and e['data'].get('tool') == tool for e in trace['events']),
            'The expected graph tool was not actually called')
    detail = get_json(client.get(f"/api/conversations/{conv['id']}"))
    answer = [m for m in detail['messages'] if m['role'] == 'assistant'][-1]
    require(answer.get('citations'), 'No persisted graph citation')
    citation = answer['citations'][0]
    saved = get_json(client.get(f"/api/conversations/{conv['id']}/citations/{citation['tag']}"))['neo4j']
    require(saved['entity_release_id'] == entity_release, 'Wrong entity version in citation')
    require(saved['quality_release_id'] == quality_release, 'Wrong science version in citation')
    digest = hashlib.sha256(json.dumps(saved['snapshot'], ensure_ascii=False, sort_keys=True,
                                      allow_nan=False).encode()).hexdigest()
    require(digest == saved['snapshot_sha256'], 'Citation snapshot hash mismatch')
    return {'run_id': run_id, 'conversation_id': conv['id'], 'tool': tool, 'status': state,
            'citation': citation['tag'], 'snapshot_sha256': digest}


def exercise(config, report):
    values = dotenv_values(config)
    entity, quality = values['NEO4J_ENTITY_RELEASE'], values['NEO4J_QUALITY_RELEASE']
    account = json.loads((Path(values['DATA_DIR']) / 'server/admin-credentials.json').read_text())
    with httpx.Client(base_url=values['PUBLIC_BASE_URL'], timeout=45, trust_env=False) as client:
        health = get_json(client.get('/api/health'))
        require(health['mock'], 'Live script is limited to free mock agent runs')
        for path in ['/api/neo4j/status', '/api/neo4j/search?q=glucose', '/api/neo4j/records/synthetic']:
            require(client.get(path).status_code == 401, 'Anonymous graph access was accepted')
        get_json(client.post('/api/auth/login', json=account))
        status = get_json(client.get('/api/neo4j/status'))
        require(status['enabled'] and status['record_reader_enabled'], 'Graph adapter is not enabled')
        require(status['entity_release_id'] == entity and status['quality_release_id'] == quality,
                'Wrong configured pins')
        require(client.get('/api/neo4j/search', params={'q': 'glucose', 'limit': 6}).status_code == 422,
                'Query bound was not enforced')
        data = get_json(client.get('/api/neo4j/search', params={'q': 'glucose', 'limit': 1}))
        require(data['release_id'] == entity and data['quality_release_id'] == quality, 'Wrong graph versions')
        require(data['matched_mentions'], 'No real source mention returned')
        record_id = data['matched_mentions'][0]['record_id']
        record = get_json(client.get('/api/neo4j/records/' + record_id))
        require(record['state'] == 'found' and record['record']['record_id'] == record_id, 'Record did not round-trip')
        papers = get_json(client.get('/api/kb/papers'))
        require(len(papers) == 18, 'Existing local sample API regressed')
        report.update(entity_release_id=entity, quality_release_id=quality, anonymous_access='rejected',
                      status='connected', query='glucose', record_id=record_id,
                      paper_id=record['record'].get('paper_id'), record_read='found', local_sample_papers=len(papers))
        report['mock_search'] = probe_run(client, 'Neo4j: glucose', 'neo4j_search', entity, quality)
        report['mock_record'] = probe_run(client, 'Neo4j record: ' + record_id, 'neo4j_read_record', entity, quality)
        report['real_model_quality'] = 'not evaluated: mock only'


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=root / 'configs/server.env')
    parser.add_argument('--output', type=Path, default=root / 'outputs/neo4j/live.json')
    args = parser.parse_args()
    report = {'passed': False}
    try:
        exercise(args.config, report)
        report['passed'] = True
    except Exception:
        report['error'] = traceback.format_exc()
        print(report['error'])
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
