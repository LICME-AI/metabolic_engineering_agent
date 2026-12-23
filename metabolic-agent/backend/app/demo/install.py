"""Install a new immutable display schema in one transaction; never replace public data."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from sqlalchemy import insert, text

from ..db import Base, engine
from ..kb import labels as L
from ..kb import models as M
from ..kb.dataset import TABLES, schema_name
from .identities import collect
from .profile import digest


def hash_text(value):
    return hashlib.sha256(value.encode()).hexdigest()


def record_row(record, paper, grouping=None):
    fields = record['fields']
    context = fields.get('biological_context') or {}
    host = context.get('host') or {}
    product = context.get('target_product') or {}
    mods = fields.get('genetic_modifications') or []
    leaves = list(L.iter_leaves(fields))
    coverage = L.coverage_of(fields)
    missing = [prefixes[0].rstrip('.') for key, _, prefixes in L.COVERAGE_GROUPS if not coverage[key]]
    # Only published exact reference identities may unify a facet; reported fields stay intact.
    grouping = grouping or {}
    hg = grouping.get('host') or host.get('organism')
    pg = grouping.get('product') or product.get('compound_name')
    return dict(record_id=record['record_id'], original_record_id=record['original'].get('id'),
        case_id=record['case_id'], paper_id=record['paper_id'], host=host.get('organism'), host_group=hg,
        strain=host.get('strain'), product=product.get('compound_name'), product_group=pg,
        genes_text=' | '.join(str(m['gene_name']) for m in mods if m.get('gene_name')),
        operations_text=' | '.join(str(m['operation']) for m in mods if m.get('operation')),
        search_text=' '.join(str(v) for _, v in leaves if L.is_known(v)).lower(),
        known_count=sum(L.is_known(v) for _, v in leaves), total_leaf_count=len(leaves),
        evidence_count=len(record['evidence']), completeness=record['completeness'],
        review_status=record['review_status'], missing_critical=missing, coverage=coverage, fields=fields,
        field_support_status={p: 'source_aligned' for p in {e['field_path'] for e in record['evidence']}},
        field_missing_reasons={p: 'not_extracted_in_published_record' for p in missing},
        provenance={'original_sha256': record['source_original_sha256'], 'source_sha256': paper['source_sha256']},
        raw_pointer=record['record_id'],
        extra={'original': record['original'], 'source_mapping': record['source_mapping'],
               'measurement_ids': record['measurement_ids'], 'display_selection': 'source_bound_v1'})


def paper_rows(manifest):
    papers, chunks = [], []
    for paper in manifest['papers']:
        raw = Path(paper['source_path']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != paper['source_sha256']:
            raise ValueError('Paper checksum mismatch')
        source = raw.decode()
        bundle = Path(paper['source_original_path']).parent / 'source_bundle.json'
        # Some accepted records reference a frozen main.md directly, without a bundle sidecar.
        # Its bytes were verified above; keep absent asset/page metadata absent.
        assets = json.loads(bundle.read_bytes()).get('assets', []) if bundle.is_file() else []
        outline = [dict(level=len(m[1]), title=m[2][:200], line=source.count('\n', 0, m.start()) + 1,
                        start=m.start()) for m in re.finditer(r'(?m)^(#{1,6})\s+([^\n]+)', source)]
        count = 0
        for start in range(0, len(source), 1000):
            end = min(start + 1200, len(source))
            value = source[start:end]
            chunks.append(dict(chunk_id='SRC' + hash_text(paper['case_id'] + ':' + str(start))[:40],
                chunk_type='source_passage', case_id=paper['case_id'], paper_id=paper['paper_id'], text=value,
                chunk_hash=hash_text(value), start=start, end=end, line_start=source.count('\n', 0, start) + 1,
                line_end=source.count('\n', 0, end) + 1, intervals=[{'start': start, 'end': end}],
                source_kind=next((a['kind'] for a in assets if a['start'] <= start < a['end']), 'frozen_source_text'),
                generated_hint=False, generated_ratio=0.0))
            count += 1
        papers.append(dict(case_id=paper['case_id'], paper_id=paper['paper_id'], title=paper['title'],
            source_kind=paper['source_kind'], source_path=paper['source_path'], source_sha256=paper['source_sha256'],
            sha_ok=True, source_chars=len(source), total_lines=source.count('\n') + 1,
            license_basis='user_supplied_internal_research', published_records=paper['records'],
            retrieval_chunks=count, assets=assets, outline=outline, source_text=source,
            extra={'metadata': paper['metadata'], 'source_original_path': paper['source_original_path']}))
    return papers, chunks


def evidence_rows(records):
    result = {}
    for record in records:
        for evidence in record['evidence']:
            fields = {k: evidence[k] for k in ('field_path', 'start', 'end', 'line_start', 'line_end',
                                              'quote', 'verified', 'source_kind', 'generated_hint')}
            identity = 'FE' + digest([record['record_id'], fields])[:28]
            result[identity] = fields | dict(evidence_id=identity, record_id=record['record_id'],
                case_id=record['case_id'], paper_id=record['paper_id'], alignment_method='exact_whitespace_aligned')
    return list(result.values())


def install(folder, mentions_path, decisions_path):
    manifest = json.loads((folder / 'manifest.json').read_text())
    records = [json.loads(line) for line in (folder / 'records.jsonl').read_text().splitlines()]
    if len(records) != manifest['record_count'] or len({r['record_id'] for r in records}) != len(records):
        raise ValueError('Record count or uniqueness mismatch')
    for record in records:
        if digest(record['original']) != record['source_original_sha256']:
            raise ValueError('Source record hash mismatch')
    schema = schema_name(manifest['id'])
    if schema == 'public':
        raise ValueError('Refusing to install into legacy schema')
    papers, chunks = paper_rows(manifest)
    entities, links = collect(records, mentions_path, decisions_path)
    evidence = evidence_rows(records)
    by_case = {p['case_id']: p for p in manifest['papers']}
    names = {e['entity_id']: e['name'] for e in entities}
    grouping = {}
    for link in links:
        if link['status'] != 'resolved_reference':
            continue
        if link['field_path'] in {'biological_context.host.organism', 'biological_context.target_product'}:
            key = 'host' if link['field_path'].endswith('organism') else 'product'
            grouping.setdefault(link['record_id'], {})[key] = names[link['entity_id']]
    rows = [record_row(r, by_case[r['case_id']], grouping.get(r['record_id'])) for r in records]
    counts = dict(papers=len(papers), records=len(rows), chunks=len(chunks), field_evidence=len(evidence),
                  entities=len(entities), entity_links=len(links), numeric_measurements=manifest['numeric_measurements'])
    receipt = {'manifest_sha256': digest(manifest), 'records_sha256': hash_text((folder / 'records.jsonl').read_text()),
               'counts': counts, 'entity_statuses': dict(Counter(e['status'] for e in entities))}
    with engine.begin() as conn:
        conn.execute(text('SELECT pg_advisory_xact_lock(74120932)'))
        exists = conn.execute(text('SELECT 1 FROM information_schema.schemata WHERE schema_name=:s'), {'s': schema}).scalar()
        if exists:
            previous = conn.execute(text('SELECT value FROM "' + schema + '".kb_meta WHERE key=\'install_receipt\'')).scalar()
            if previous != receipt:
                raise ValueError('Existing immutable dataset differs; refusing overwrite')
            return receipt
        conn.execute(text('CREATE SCHEMA "' + schema + '"'))
        scoped = conn.execution_options(schema_translate_map={None: schema})
        tables = [Base.metadata.tables[name] for name in sorted(TABLES)]
        Base.metadata.create_all(scoped, tables=tables)
        for model, values in [(M.KbPaper, papers), (M.KbRecord, rows), (M.KbChunk, chunks),
                              (M.KbFieldEvidence, evidence), (M.KbEntity, entities), (M.KbEntityLink, links)]:
            for offset in range(0, len(values), 200):
                scoped.execute(insert(model.__table__), values[offset:offset + 200])
        scoped.execute(insert(M.KbMeta.__table__), [dict(key=k, value=v) for k, v in {
            'demo_manifest': manifest, 'package_version': schema, 'install_receipt': receipt,
            'vector_status': 'not_embedded_lexical_only'}.items()])
    (folder / 'install-receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    return receipt
