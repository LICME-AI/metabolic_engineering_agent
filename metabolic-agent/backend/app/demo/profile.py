"""Read-only candidate discovery from the graph's frozen inventory and packets."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def readonly(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
    db.execute('PRAGMA query_only=ON')
    db.execute('PRAGMA cache_size=-32768')
    return db


def known(value):
    if isinstance(value, dict):
        return any(known(v) for v in value.values())
    if isinstance(value, list):
        return any(known(v) for v in value)
    return value is not None and value != ''


def candidates(quality_root: Path):
    started = time.monotonic()
    with readonly(quality_root / 'inventory.sqlite') as db:
        db.set_progress_handler(lambda: int(time.monotonic() - started > 45), 100000)
        rows = db.execute("SELECT id,record,paper,position,packet FROM measurements "
                          "WHERE binding='source_supported' AND metric IN ('titer','yield','productivity')").fetchall()
    packets = defaultdict(dict)
    for identity, record, paper, position, packet in rows:
        packets[packet][identity] = {'record': record, 'paper': paper, 'position': position}
    result = defaultdict(list)
    for packet, wanted in packets.items():
        folder = quality_root / 'packets' / packet
        manifest = json.loads((folder / 'manifest.json').read_bytes())
        checksum = hashlib.sha256()
        with (folder / 'nodes.jsonl').open('rb') as stream:
            for line in stream:
                checksum.update(line)
                row = json.loads(line)
                if row['id'] not in wanted:
                    continue
                if packet.startswith(('validation_', 'pilot_')):
                    continue
                props = row['props']
                raw = json.loads(props['reported_measurement_json'])
                if (props.get('binding_state') == 'source_supported'
                        and props.get('quantity_kind') == 'point_as_reported'
                        and props.get('metric_state') == 'context_supported_metric'
                        and props.get('unit') and raw.get('value') is not None):
                    result[props['record_id']].append(props)
        if checksum.hexdigest() != manifest['files']['nodes.jsonl']:
            raise ValueError('Frozen packet checksum differs: ' + packet)
    return result, {'source_bound_measurement_candidates': len(rows), 'packet_files_checked': len(packets)}


def original_records(quality_root, input_project, identities):
    with readonly(quality_root / 'baseline.sqlite') as db:
        for identity in identities:
            row = db.execute('SELECT paper,shard,offset,size,original_sha FROM records WHERE id=?', (identity,)).fetchone()
            if not row:
                raise ValueError('Candidate has no original record: ' + identity)
            paper, shard, offset, size, expected = row
            with (input_project / shard).open('rb') as stream:
                stream.seek(offset)
                data = json.loads(stream.read(size))
            original = data['original']
            if digest(original) != expected or data.get('original_sha256') != expected:
                raise ValueError('Original record checksum differs: ' + identity)
            yield identity, paper, data


def source_reference(original):
    for source in original.get('sources') or []:
        ref = source.get('paper_source') or {}
        if ref.get('path') and ref.get('sha256'):
            return ref
    return None


def title_from_source(path):
    text = path.read_text(encoding='utf-8')[:10000]
    for line in text.splitlines()[:100]:
        match = re.match(r'^#{1,2}\s+(.+)', line)
        if match and 20 <= len(match.group(1)) <= 350:
            title = match.group(1).strip()
            if not re.match(r'(?i)(abstract|introduction|supporting|supplement|references|materials|figure|table)\b', title):
                return title
    return None


def profile(quality_root: Path):
    runtime = json.loads((quality_root / 'runtime-config.json').read_bytes())
    records, summary = candidates(quality_root)
    papers = defaultdict(list)
    exclusions = defaultdict(int)
    for identity, paper, row in original_records(quality_root, Path(runtime['input_project']), records):
        original = row['original']
        fields = original.get('fields') or {}
        context = fields.get('biological_context') or {}
        host, product = context.get('host') or {}, context.get('target_product') or {}
        mods = fields.get('genetic_modifications') or []
        source = source_reference(original)
        if not source or not Path(source['path']).is_file():
            exclusions['missing_source'] += 1
            continue
        if not host.get('organism') or not product.get('compound_name'):
            exclusions['missing_host_or_product'] += 1
            continue
        title = title_from_source(Path(source['path']))
        if not title:
            exclusions['missing_source_title'] += 1
            continue
        is_review = bool(re.search(r'(?i)\breview\b|\badvances in\b|\brecent advances\b', title))
        genes = [m for m in mods if isinstance(m, dict) and (m.get('gene_name') or m.get('operation'))]
        flags = {'strain': known(host.get('strain')), 'modifications': bool(genes),
                 'conditions': known(context.get('culture_conditions')),
                 'comparison': known(fields.get('comparisons')), 'primary_title': not is_review}
        score = 4 + sum(flags.values())
        papers[paper].append({'record_id': identity, 'case_id': original.get('case_id'), 'paper_id': paper,
                              'title': title, 'host': host.get('organism'), 'strain': host.get('strain'),
                              'product': product.get('compound_name'), 'flags': flags, 'score': score,
                              'source': source, 'measurements': records[identity], 'baseline': row})
    ranked = []
    for paper, rows in papers.items():
        rows.sort(key=lambda x: (-x['score'], -len(x['measurements']), x['record_id']))
        signature = set()
        distinct = []
        for row in rows:
            key = digest({'fields': row['baseline']['original']['fields']})
            if key not in signature:
                distinct.append(row)
                signature.add(key)
        rich = [r for r in distinct if r['flags']['modifications'] and r['flags']['primary_title']]
        ranked.append({'paper_id': paper, 'title': rows[0]['title'], 'hosts': sorted({x['host'] for x in rows}),
                       'products': sorted({x['product'] for x in rows}), 'rich_records': len(rich),
                       'eligible_records': len(distinct), 'top_score': max(x['score'] for x in rows),
                       'records': distinct})
    ranked.sort(key=lambda p: (-min(p['rich_records'], 8), -p['top_score'], -p['eligible_records'], p['paper_id']))
    return {'summary': summary | {'eligible_papers': len(ranked), 'eligible_records': sum(p['eligible_records'] for p in ranked),
                                   'exclusions': dict(exclusions)}, 'papers': ranked}
