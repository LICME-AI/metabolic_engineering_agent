"""Build a lossless-source, explicitly selected display view; never mutate the KG."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re

from .profile import digest, readonly
from .screening import admitted, completeness


class SourceIndex:
    def __init__(self, reference):
        self.path = Path(reference['path'])
        raw = self.path.read_bytes()
        self.sha = hashlib.sha256(raw).hexdigest()
        if self.sha != reference['sha256']:
            raise ValueError('Frozen paper source checksum differs: ' + self.path.name)
        self.text = raw.decode('utf-8')
        bundle = self.path.parent / 'source_bundle.json'
        self.assets = json.loads(bundle.read_bytes()).get('assets', []) if bundle.is_file() else []
        tokens = list(re.finditer(r'\S+', self.text))
        self.normalized = ' '.join(m.group() for m in tokens)
        self.positions = []
        for i, match in enumerate(tokens):
            if i:
                self.positions.append(match.start() - 1)
            self.positions.extend(range(match.start(), match.end()))

    def locate(self, quote):
        normalized = ' '.join((quote or '').split())
        if not normalized:
            return None
        offset = self.normalized.find(normalized)
        if offset < 0:
            return None
        start = self.positions[offset]
        end = self.positions[offset + len(normalized) - 1] + 1
        asset = next((x for x in self.assets if x.get('start', -1) <= start and x.get('end', -1) >= end), {})
        kind = asset.get('kind') or 'frozen_source_text'
        if 'generated' in kind.lower():
            return None
        return {'start': start, 'end': end, 'quote': self.text[start:end],
                'line_start': self.text.count('\n', 0, start) + 1,
                'line_end': self.text.count('\n', 0, end) + 1,
                'verified': True, 'source_kind': kind, 'generated_hint': False}


def leaves(value, prefix=''):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from leaves(item, prefix + '.' + key if prefix else key)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from leaves(item, prefix + f'[{i}]')
    else:
        yield prefix, value


def display_record(candidate, source):
    original = candidate['baseline']['original']
    fields = deepcopy(original['fields'])
    measurements, evidence, mapping = [], [], {}
    for measurement in candidate['measurements']:
        binding = json.loads(measurement['binding_evidence_json'])
        located = binding.get('located_source') or {}
        if located.get('source_sha256') != source.sha:
            continue
        position = source.locate(binding.get('source_quote') or binding.get('quote'))
        if not position:
            continue
        raw = json.loads(measurement['reported_measurement_json'])
        if raw != original['fields']['measurements'][measurement['index']]:
            raise ValueError('Published measurement differs from frozen original')
        if (not raw.get('unit') or isinstance(raw.get('value'), bool)
                or not isinstance(raw.get('value'), (float, int)) or not math.isfinite(raw['value'])):
            continue
        index = len(measurements)
        measurements.append(raw)
        mapping[f'measurements[{index}]'] = measurement['field_path']
        for key in ['parameter', 'value', 'unit', 'time_point']:
            if raw.get(key) is not None:
                evidence.append(position | {'field_path': f'measurements[{index}].{key}'})
    if not measurements:
        return None
    fields['measurements'] = measurements
    for span in fields.get('evidence_spans') or []:
        position = source.locate(span.get('quote'))
        if position:
            # Contextual source pointers remain reported context, not a new semantic verdict.
            for path, value in leaves(fields):
                if (path.startswith(('biological_context.', 'genetic_modifications['))
                        and isinstance(value, str) and len(value) > 1 and value.casefold() in position['quote'].casefold()):
                    evidence.append(position | {'field_path': path})
    return {'record_id': candidate['record_id'], 'case_id': candidate['case_id'],
            'paper_id': candidate['paper_id'], 'fields': fields, 'evidence': evidence,
            'original': original, 'source_mapping': mapping, 'source_original_sha256': digest(original),
            'measurement_ids': [m['id'] for m in candidate['measurements']
                                if m['field_path'] in mapping.values()],
            'selection_score': candidate['score'], 'review_status': 'candidate_not_independently_scientifically_accepted',
            'completeness': 'partial'}


def display_signature(candidate, row):
    """Select varied cards; this key is not an experiment-identity or deduplication verdict."""
    admitted = set(row['measurement_ids'])
    values = sorted((m['metric'], m.get('value_decimal'), m.get('unit'))
                    for m in candidate['measurements'] if m['id'] in admitted)
    return digest({'strain': (candidate.get('strain') or candidate['record_id']).casefold(), 'values': values})


def build(profile, specification, versions, output: Path, metadata=None):
    by_id = {row['paper_id']: row for row in profile['papers']}
    if (output / 'manifest.json').exists() or (output / 'records.jsonl').exists():
        raise FileExistsError('Use a new version directory; frozen display artifacts cannot be overwritten')
    output.mkdir(parents=True, exist_ok=True)
    (output / 'sources').mkdir(exist_ok=True)
    papers, records, excluded = [], [], []
    for paper_id in specification['papers']:
        paper = by_id[paper_id]
        pool = paper['records']
        allowed = specification.get('record_ids_by_paper', {}).get(paper_id)
        if allowed is not None:
            if not allowed or not set(allowed) <= {r['record_id'] for r in pool}:
                raise ValueError('Explicit record selection is empty or absent from profile: ' + paper_id)
            pool = [r for r in pool if r['record_id'] in allowed]
        cohorts = Counter(r['source']['sha256'] for r in pool if r['flags']['modifications'])
        if not cohorts:
            raise ValueError('No intervention-bearing display records: ' + paper_id)
        chosen_hash = cohorts.most_common(1)[0][0]
        candidates = [r for r in pool if r['source']['sha256'] == chosen_hash
                      and r['flags']['modifications'] and r['flags']['primary_title']]
        if not candidates:
            raise ValueError('No primary-paper candidates: ' + paper_id)
        source = SourceIndex(candidates[0]['source'])
        selected, displayed = [], set()
        candidates.sort(key=lambda c: (-c['score'], -sum(v is not None and v != ''
                        for _, v in leaves(c['baseline']['original']['fields'])), c['record_id']))
        for candidate in candidates:
            row = display_record(candidate, source)
            if row is None:
                excluded.append({'record_id': candidate['record_id'], 'reason': 'no_exact_whitespace_aligned_admitted_measurement'})
            else:
                policy = specification.get('record_screening')
                if policy and paper_id in policy['papers'] and not admitted(completeness(row['fields']), policy):
                    raise ValueError('Selected display record fails completeness screening: ' + row['record_id'])
                key = display_signature(candidate, row)
                if key in displayed:
                    excluded.append({'record_id': candidate['record_id'],
                                     'reason': 'display_variety_same_arm_metric_value_unit_not_experiment_identity'})
                    continue
                displayed.add(key)
                selected.append(row)
                if len(selected) >= specification['max_records_per_paper']:
                    break
        if not selected:
            raise ValueError('No source-grounded display records: ' + paper_id)
        case = selected[0]['case_id']
        source_path = output / 'sources' / (case + '.md')
        source_path.write_bytes(source.path.read_bytes())
        details = (metadata or {}).get(paper_id, {})
        title = ' '.join((details.get('title') or paper['title']).split())
        papers.append({'case_id': case, 'paper_id': paper_id, 'title': title,
                       'source_path': str(source_path), 'source_sha256': source.sha,
                       'source_kind': 'frozen_main_markdown', 'records': len(selected),
                       'hosts': paper['hosts'], 'products': paper['products'],
                       'source_original_path': str(source.path), 'metadata': details})
        records.extend(selected)
    identity_input = {'versions': versions, 'papers': specification['papers'],
                       'content': records, 'source_hashes': [p['source_sha256'] for p in papers],
                       'titles': [p['title'] for p in papers], 'rule': 'source_bound_display_v3'}
    if specification.get('record_screening') or specification.get('record_ids_by_paper'):
        identity_input['selection_filter'] = {k: specification.get(k) for k in ['record_screening', 'record_ids_by_paper']}
    identity = digest(identity_input)[:16]
    manifest = {'schema': 'curated_demo_v1', 'id': 'demo_' + identity,
                'projection_version': 3,
                'display_variety': 'one_card_per_reported_arm_metric_value_unit_not_an_experiment_identity_rule',
                'label': specification['label'], 'versions': versions,
                'selection_scope': specification['selection_scope'], 'papers': papers,
                'record_count': len(records), 'excluded': excluded,
                'numeric_measurements': sum(len(r['fields']['measurements']) for r in records),
                'evaluation_use': 'display_only_not_independent_test_set'}
    if specification.get('record_screening'):
        manifest['record_screening'] = specification['record_screening']
    (output / 'records.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records))
    (output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    return manifest


def verify_application_split(quality_root, manifest):
    with readonly(quality_root / 'baseline.sqlite') as db:
        for paper in manifest['papers']:
            row = db.execute('SELECT split FROM papers WHERE id=?', (paper['paper_id'],)).fetchone()
            if row != ('application',):
                raise ValueError('Display selection must exclude evaluation/development papers')
