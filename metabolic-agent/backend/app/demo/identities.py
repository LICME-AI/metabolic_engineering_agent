"""Project published identity decisions without guessing names or merging mentions."""
import json
from collections import defaultdict

from .profile import readonly, digest


def collect(records, mentions_path, decisions_path):
    entities, links, records_by_entity = {}, [], defaultdict(set)
    with readonly(mentions_path) as mentions, readonly(decisions_path) as decisions:
        for record in records:
            for mid, kind, raw, role, path in mentions.execute(
                    'SELECT id,kind,raw_name,role,path FROM mentions WHERE record_id=?', (record['record_id'],)):
                # Display indices differ from source indices after measurement admission.
                if path.startswith('measurements['):
                    match = next((new for new, old in record['source_mapping'].items()
                                  if path == old or path.startswith(old + '.')), None)
                    if match is None:
                        continue
                    old = record['source_mapping'][match]
                    path = match + path[len(old):]
                row = decisions.execute('SELECT payload FROM decisions WHERE id=?', (mid,)).fetchone()
                if row is None:
                    raise ValueError('Published mention lacks identity decision: ' + mid)
                decision = json.loads(row[0])
                canonical = decision.get('canonical') or {}
                canonical_id = decision.get('canonical_id')
                identity = canonical_id or mid
                view_id = identity if len(identity) <= 120 else 'VIEW:' + digest(identity)[:40]
                status = decision['status']
                source = ('literature' if status == 'resolved_scoped_identity' else
                          'reference' if status == 'resolved_reference' else 'mention')
                if view_id not in entities:
                    entities[view_id] = dict(entity_id=view_id, type=decision['kind'], name=canonical.get('name') or raw,
                        names=[], aliases=[], source=source, status=status,
                        extra={'published_identity_id': identity, 'canonical': canonical,
                               'identity_scope': 'published_decision', 'mention_ids': []})
                entity = entities[view_id]
                entity['extra']['mention_ids'].append(mid)
                if raw not in entity['names']:
                    entity['names'].append(raw)
                records_by_entity[view_id].add(record['record_id'])
                links.append(dict(origin='entity_links', record_id=record['record_id'], paper_id=record['paper_id'],
                                  entity_type=decision['kind'], role=role, raw_name=raw, status=status,
                                  canonical_id=canonical_id if canonical_id and len(canonical_id) <= 120 else None,
                                  entity_id=view_id, field_path=path, evidence=decision.get('evidence') or []))
    for identity, entity in entities.items():
        entity['record_count'] = len(records_by_entity[identity])
        entity['search_text'] = ' '.join([entity['name'], identity] + entity['names']).lower()
    return list(entities.values()), links
