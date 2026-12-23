"""Read-only Neo4j readback of every selected record, measurement and identity decision."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import traceback

from neo4j import GraphDatabase, READ_ACCESS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'metabolic-agent/backend'))
from app.demo.profile import digest, readonly


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--targets', type=Path, required=True)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--mentions', type=Path, required=True)
    args = parser.parse_args()
    targets = json.loads(args.targets.read_text())
    manifest = json.loads((args.dataset / 'manifest.json').read_text())
    records = [json.loads(line) for line in (args.dataset / 'records.jsonl').read_text().splitlines()]
    config = json.loads((Path(targets['quality_root']) / 'runtime-config.json').read_text())
    pointer = Path(config['current_pointer'])
    before = pointer.read_bytes()
    if hashlib.sha256(before).hexdigest() != targets['pointer_sha256']:
        raise ValueError('Published pointer changed during curation')
    connection = config['neo4j']
    user, password = Path(connection['auth_file']).read_text().strip().split('/', 1)
    expected_observations = {'KGQ:observation:' + digest([targets['quality_release'], r['record_id']])[:32]:
                             r['source_original_sha256'] for r in records}
    measurement_ids = [mid for r in records for mid in r['measurement_ids']]
    decisions = {}
    with readonly(args.mentions) as db, readonly(Path(targets['entity_manifest']).parent / 'decisions.sqlite') as identities:
        for record in records:
            for mid, in db.execute('SELECT id FROM mentions WHERE record_id=?', (record['record_id'],)):
                decision = json.loads(identities.execute('SELECT payload FROM decisions WHERE id=?', (mid,)).fetchone()[0])
                decisions['KGI:mention:' + digest([targets['entity_release'], mid])[:32]] = decision
    def query(session, cypher, ids, release):
        with session.begin_transaction(timeout=20, metadata={'task': 'metabolic_agent_demo_readonly'}) as tx:
            response = tx.run(cypher, ids=ids, release=release)
            data = response.data()
            if response.consume().counters.contains_updates:
                raise RuntimeError('Unexpected update counter')
            tx.rollback()
            return data
    with GraphDatabase.driver(connection['uri'], auth=(user, password), connection_timeout=5) as driver:
        with driver.session(database=connection['database'], default_access_mode=READ_ACCESS) as session:
            observations = query(session, 'MATCH(n:KGQObservation) WHERE n.id IN $ids AND n.release_id=$release '
                'RETURN n.id AS id,n.original_sha256 AS sha', list(expected_observations), targets['quality_release'])
            if {r['id']: r['sha'] for r in observations} != expected_observations:
                raise ValueError('Selected records differ from published Neo4j')
            measurements = query(session, 'MATCH(n:KGQMeasurement) WHERE n.id IN $ids AND n.release_id=$release '
                'RETURN n.id AS id,n.binding_state AS binding,n.quantity_kind AS quantity,n.metric_state AS metric',
                measurement_ids, targets['quality_release'])
            if {r['id'] for r in measurements} != set(measurement_ids) or any(
                    (r['binding'], r['quantity'], r['metric']) !=
                    ('source_supported', 'point_as_reported', 'context_supported_metric') for r in measurements):
                raise ValueError('Selected measurement admission differs from published Neo4j')
            for offset in range(0, len(decisions), 200):
                ids = list(decisions)[offset:offset + 200]
                rows = query(session, 'MATCH(n:KGIMention) WHERE n.id IN $ids AND n.release_id=$release '
                    'RETURN n.id AS id,n.decision_json AS decision', ids, targets['entity_release'])
                actual = {r['id']: json.loads(r['decision']) for r in rows}
                if actual != {identity: decisions[identity] for identity in ids}:
                    raise ValueError('Published entity decisions differ from frozen artifact')
    if pointer.read_bytes() != before:
        raise ValueError('Published pointer changed during readback')
    receipt = dict(dataset_id=manifest['id'], versions=manifest['versions'], records_checked=len(observations),
        measurements_checked=len(measurements), identity_decisions_checked=len(decisions), neo4j_updates=0,
        manifest_sha256=digest(manifest), records_sha256=hashlib.sha256((args.dataset / 'records.jsonl').read_bytes()).hexdigest(),
        pointer_sha256=hashlib.sha256(before).hexdigest())
    (args.dataset / 'graph-readback.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps(receipt))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
