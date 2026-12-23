"""Read-only acceptance against the running curated library, including legacy citations."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import traceback

import httpx
import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from server_setup import load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--before', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--previous-dataset', type=Path)
    args = parser.parse_args()
    values = load_config(ROOT / 'configs/server.env')
    manifest = json.loads((args.dataset / 'manifest.json').read_text())
    receipt = json.loads((args.dataset / 'install-receipt.json').read_text())
    data = Path(values['DATA_DIR'])
    account = json.loads((data / 'server/admin-credentials.json').read_text())
    sources = {p['case_id']: Path(p['source_path']).read_bytes().decode() for p in manifest['papers']}
    previous_records = {}
    if args.previous_dataset:
        previous_manifest = json.loads((args.previous_dataset / 'manifest.json').read_text())
        previous_records = {r['record_id']: r for r in map(json.loads,
                            (args.previous_dataset / 'records.jsonl').read_text().splitlines())}
        assert {p['paper_id'] for p in previous_manifest['papers']} <= {p['paper_id'] for p in manifest['papers']}
    counts = dict(papers=0, records=0, evidence=0, measurements=0, legacy_citations=0)
    with psycopg.connect(host=str(data / 'pg'), user='postgres', dbname='postgres',
                        options='-c default_transaction_read_only=on') as db:
        with httpx.Client(base_url=f"http://127.0.0.1:{values['PORT']}", trust_env=False, timeout=20) as client:
            auth = client.post('/api/auth/login', json=account)
            auth.raise_for_status()
            user = auth.json()['user']
            def get(path, params=None):
                response = client.get(path, params=params)
                response.raise_for_status()
                return response.json()
            overview = get('/api/kb/overview')
            assert overview['dataset']['id'] == manifest['id']
            for key in ['papers', 'records', 'chunks', 'field_evidence', 'entities']:
                assert overview['counts'][key] == receipt['counts'][key], key
            assert len(overview['hosts']) >= 6
            preserved = set()
            for paper in get('/api/kb/papers'):
                case = paper['case_id']
                detail = get('/api/kb/papers/' + case)
                assert detail['sha_ok'] and detail['record_count'] == paper['records']
                assert detail['title'] and '\n' not in detail['title']
                assert get('/api/kb/search', {'q': 'production', 'paper': case})['hits']
                counts['papers'] += 1
                for record in detail['records']:
                    record = get('/api/kb/records/' + record['record_id'])
                    assert record['host'] and record['product'] and record['modifications']
                    assert record['_kb_schema'] == manifest['id']
                    assert record['completeness'] == 'partial'
                    if record['record_id'] in previous_records:
                        assert record['fields'] == previous_records[record['record_id']]['fields']
                        preserved.add(record['record_id'])
                    for measurement in record['measurements']:
                        assert measurement['value'] is not None and measurement['unit']
                        counts['measurements'] += 1
                    for row in record['rows']:
                        if row['path'].startswith('measurements[') and row['path'].endswith('.value'):
                            assert row['evidence'], row['path']
                        for evidence in row['evidence']:
                            start, end = evidence['start'], evidence['end']
                            assert sources[case][start:end] == evidence['quote']
                            source = get('/api/kb/papers/' + case + '/source', {'start': start, 'end': end, 'pad': 0})
                            assert source['text'] == evidence['quote']
                            value = get('/api/kb/evidence/' + evidence['evidence_id'])
                            assert value['evidence']['quote'] == evidence['quote']
                            counts['evidence'] += 1
                    counts['records'] += 1
            assert preserved == set(previous_records), 'Previous curated records were removed or changed'
            assert get('/api/kb/search', {'q': 'glucose'})['hits']
            assert get('/api/kb/heatmap', {'group': 'host'})
            entities = get('/api/kb/entities', {'q': 'Escherichia'})
            assert entities
            assert get('/api/kb/entities/' + entities[0]['entity_id'])['records']
            legacy = db.execute('SELECT conversation_id,tag,kind,extra,record_id FROM public.citations '
                                'WHERE user_id=%s', (user['id'],)).fetchall()
            for conv, tag, kind, extra, rid in legacy:
                old = get(f'/api/conversations/{conv}/citations/{tag}')
                if kind == 'neo4j':
                    assert old['neo4j']['snapshot'] == extra['snapshot']
                if old.get('source'):
                    source = old['source']
                    schema = extra.get('kb_schema') or 'public'
                    raw = db.execute(sql.SQL('SELECT source_text FROM {} WHERE case_id=%s').format(
                                     sql.Identifier(schema, 'kb_papers')),
                                     (extra['case_id'],)).fetchone()[0]
                    assert raw[source['start']:source['end']] == source['text']
                    assert source['_kb_schema'] == schema
                if rid and kind != 'neo4j':
                    record = db.execute(sql.SQL('SELECT fields FROM {} WHERE record_id=%s').format(
                                        sql.Identifier(extra.get('kb_schema') or 'public', 'kb_records')), (rid,)).fetchone()
                    if record:
                        assert old['record']['measurements'] == [
                            {key: m.get(key) for key in ['parameter', 'value', 'unit', 'time_point']}
                            for m in record[0].get('measurements', []) if any(v is not None and v != '' for v in m.values())]
                counts['legacy_citations'] += 1
            assert get('/api/health')['ok']
        before = json.loads(args.before.read_text())
        for table, previous in before.items():
            parts = table.split('.') if '.' in table else ['public', table]
            rows = db.execute(sql.SQL('SELECT row_to_json(t)::text FROM {} t ORDER BY row_to_json(t)::text')
                              .format(sql.Identifier(*parts))).fetchall()
            actual = dict(rows=len(rows), sha256=hashlib.sha256('\n'.join(r[0] for r in rows).encode()).hexdigest())
            assert actual == previous, 'Existing table changed: ' + table
    assert counts['papers'] == len(manifest['papers']) and counts['records'] == manifest['record_count']
    assert counts['measurements'] == manifest['numeric_measurements']
    result = {'dataset': manifest['id'], 'checked': counts, 'existing_tables_unchanged': len(before),
              'previous_curated_records_preserved': len(previous_records), 'host_groups': len(overview['hosts']),
              'paid_model_calls': 0, 'status': 'passed'}
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
