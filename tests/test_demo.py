"""Source admission and dataset routing regressions; no graph writes or model calls."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
from app.demo.build import SourceIndex, display_record, display_signature, verify_application_split, build
from app.demo.screening import admitted, completeness
from app.demo.install import paper_rows
from app.demo.profile import digest
from app.kb import dataset


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        base = ROOT / 'outputs/test-demo'
        base.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(dir=base))
        raw = '## Paper\r\n菌株 A produced\t0 g/L.\r\nMore text'.encode()
        path = self.folder / 'source.md'
        path.write_bytes(raw)
        self.ref = dict(path=str(path), sha256=hashlib.sha256(raw).hexdigest())
        self.source = SourceIndex(self.ref)
        measurement = {'parameter': 'titer', 'value': 0, 'unit': 'g/L', 'time_point': None}
        original = dict(id='source-1', fields={'measurements': [{'value': None}, measurement],
                         'biological_context': {'host': {'organism': 'Test organism'}}})
        self.candidate = dict(record_id='source-1', case_id='P1', paper_id='DOI:test', score=8, strain='A',
            baseline={'original': original}, measurements=[dict(id='measurement-1', index=1, metric='titer', value_decimal='0', unit='g/L',
            field_path='measurements[1]', binding_evidence_json=json.dumps({'source_quote': '菌株 A produced 0 g/L.',
            'located_source': {'source_sha256': self.source.sha}}), reported_measurement_json=json.dumps(measurement))])

    def test_unicode_crlf_offsets_preserve_exact_source_slice(self):
        position = self.source.locate('菌株 A produced 0 g/L.')
        self.assertEqual(self.source.text[position['start']:position['end']], position['quote'])
        self.assertIn('\t', position['quote'])
        self.assertEqual(position['line_start'], 2)

    def test_source_checksum_mismatch_fails(self):
        with self.assertRaises(ValueError):
            SourceIndex(self.ref | {'sha256': '0' * 64})

    def test_zero_and_original_index_mapping_are_preserved(self):
        before = deepcopy(self.candidate['baseline']['original'])
        result = display_record(self.candidate, self.source)
        self.assertEqual(result['fields']['measurements'][0]['value'], 0)
        self.assertEqual(result['source_mapping'], {'measurements[0]': 'measurements[1]'})
        self.assertEqual(result['original'], before)
        self.assertEqual(self.candidate['baseline']['original'], before)
        self.assertEqual(result['source_original_sha256'], digest(before))

    def test_nd_boolean_and_missing_unit_never_become_numeric(self):
        for value, unit in [('ND', 'g/L'), (True, 'g/L'), (1.2, None)]:
            candidate = deepcopy(self.candidate)
            raw = candidate['baseline']['original']['fields']['measurements'][1]
            raw.update(value=value, unit=unit)
            candidate['measurements'][0]['reported_measurement_json'] = json.dumps(raw)
            self.assertIsNone(display_record(candidate, self.source))

    def test_unlocated_quote_and_other_source_hash_are_excluded(self):
        for change in [{'source_quote': 'never in paper'}, {'located_source': {'source_sha256': 'wrong'}}]:
            candidate = deepcopy(self.candidate)
            binding = json.loads(candidate['measurements'][0]['binding_evidence_json']) | change
            candidate['measurements'][0]['binding_evidence_json'] = json.dumps(binding)
            self.assertIsNone(display_record(candidate, self.source))

    def test_measurement_source_disagreement_fails(self):
        self.candidate['measurements'][0]['reported_measurement_json'] = json.dumps({'value': 100})
        with self.assertRaises(ValueError):
            display_record(self.candidate, self.source)

    def test_generated_asset_cannot_supply_evidence(self):
        self.source.assets = [dict(kind='generated_caption', start=0, end=len(self.source.text))]
        self.assertIsNone(display_record(self.candidate, self.source))

    def test_display_variety_key_does_not_merge_source_records(self):
        row = display_record(self.candidate, self.source)
        other = deepcopy(self.candidate)
        other['record_id'] = 'another-extraction-of-the-same-reported-arm'
        self.assertEqual(display_signature(self.candidate, row), display_signature(other, row))
        self.assertNotEqual(other['record_id'], row['record_id'])

    def test_display_variety_keeps_distinct_metrics(self):
        row = display_record(self.candidate, self.source)
        other = deepcopy(self.candidate)
        self.candidate['measurements'][0]['metric'] = 'titer'
        other['measurements'][0]['metric'] = 'yield'
        self.assertNotEqual(display_signature(self.candidate, row), display_signature(other, row))

    def test_holdout_paper_cannot_enter_display(self):
        import sqlite3
        with sqlite3.connect(self.folder / 'baseline.sqlite') as db:
            db.execute('CREATE TABLE papers(id TEXT, split TEXT)')
            db.execute("INSERT INTO papers VALUES('DOI:test','validation')")
        with self.assertRaises(ValueError):
            verify_application_split(self.folder, {'papers': [{'paper_id': 'DOI:test'}]})

    def test_explicit_allowlist_keeps_only_selected_record(self):
        candidate = self.candidate | {'source': self.ref, 'flags': {'modifications': True, 'primary_title': True}}
        other = deepcopy(candidate)
        other.update(record_id='unselected', strain='B')
        profile = {'papers': [{'paper_id': 'DOI:test', 'title': 'Test paper with frozen sources',
                   'hosts': ['Test organism'], 'products': ['Product'], 'records': [candidate, other]}]}
        spec = dict(papers=['DOI:test'], label='test', selection_scope='test', max_records_per_paper=8,
                    record_ids_by_paper={'DOI:test': ['source-1']})
        result = build(profile, spec, {}, self.folder / 'built')
        records = [json.loads(line) for line in (self.folder / 'built/records.jsonl').read_text().splitlines()]
        self.assertEqual(result['record_count'], 1)
        self.assertEqual(records[0]['record_id'], 'source-1')

    def test_allowlist_with_missing_record_fails(self):
        profile = {'papers': [{'paper_id': 'DOI:test', 'records': [self.candidate]}]}
        with self.assertRaises(ValueError):
            build(profile, {'papers': ['DOI:test'], 'record_ids_by_paper': {'DOI:test': ['absent']}},
                  {}, self.folder / 'missing')

    def test_screening_counts_nested_null_conditions_as_missing_and_zero_as_known(self):
        fields = {'biological_context': {'culture_conditions': {'temperature': {'value': None, 'unit': None},
                           'ph': {'value': 0, 'unit': None}}}}
        metrics = completeness(fields)
        self.assertEqual(metrics['condition_groups'], 1)
        self.assertEqual(metrics['known_leaves'], 1)
        self.assertEqual(metrics['total_leaves'], 4)

    def test_condition_with_unit_but_no_value_is_missing(self):
        fields = {'biological_context': {'culture_conditions': {
            'temperature': {'unit': 'celsius', 'value': None},
            'ph': {'unit': 'pH', 'value': None}, 'duration': {'unit': 'hours', 'value': None}}}}
        self.assertEqual(completeness(fields)['condition_groups'], 0)

    def test_selected_record_below_screening_threshold_fails_closed(self):
        candidate = self.candidate | {'source': self.ref, 'flags': {'modifications': True, 'primary_title': True}}
        profile = {'papers': [{'paper_id': 'DOI:test', 'records': [candidate]}]}
        spec = {'papers': ['DOI:test'], 'record_screening': {'papers': ['DOI:test'],
                'min_coverage_groups': 9, 'min_condition_groups': 5, 'min_known_fraction': 0.55}}
        with self.assertRaisesRegex(ValueError, 'fails completeness'):
            build(profile, spec, {}, self.folder / 'sparse')

    def test_frozen_direct_source_needs_no_asset_sidecar(self):
        manifest = {'papers': [{'case_id': 'P1', 'paper_id': 'DOI:test', 'title': 'Test paper',
                    'source_path': self.ref['path'], 'source_original_path': self.ref['path'],
                    'source_sha256': self.ref['sha256'], 'source_kind': 'frozen_source_text',
                    'records': 1, 'metadata': {}}]}
        papers, chunks = paper_rows(manifest)
        self.assertTrue(papers[0]['sha_ok'])
        self.assertEqual(papers[0]['source_text'], self.source.text)
        self.assertEqual(papers[0]['assets'], [])
        self.assertTrue(chunks)


class RoutingTests(unittest.TestCase):
    def test_schema_injection_is_rejected(self):
        for value in ['demo_x;DROP SCHEMA public', 'public,evil', 'demo_../x', 'other', None]:
            with self.assertRaises(ValueError):
                dataset.schema_name(value)

    def test_nested_dataset_scope_restores_after_failure(self):
        with dataset.use_dataset('demo_new'):
            try:
                with dataset.use_dataset('public'):
                    self.assertEqual(dataset.current_schema(), 'public')
                    raise RuntimeError('fixture')
            except RuntimeError:
                self.assertEqual(dataset.current_schema(), 'demo_new')

    def test_missing_schema_fails_without_public_fallback(self):
        db = MagicMock()
        db.execute.return_value.scalars.return_value = []
        with patch.object(dataset, 'SessionLocal') as factory:
            factory.return_value.__enter__.return_value = db
            with self.assertRaises(RuntimeError):
                with dataset.read_session('demo_missing'):
                    self.fail('Incomplete schema was exposed')

    def test_explicit_legacy_record_falls_back_to_original_schema(self):
        calls = []
        @contextmanager
        def read(schema):
            calls.append(schema)
            yield schema
        @dataset.routed
        def get_record(db, record_id):
            return {'record_id': record_id} if db == 'public' else None
        with patch.object(dataset, 'read_session', read), dataset.use_dataset('demo_new'):
            result = get_record(None, 'old-id')
        self.assertEqual(calls, ['demo_new', 'public'])
        self.assertEqual(result['_kb_schema'], 'public')

    def test_search_miss_does_not_mix_legacy_samples(self):
        @contextmanager
        def read(schema):
            yield schema
        @dataset.routed
        def search(db):
            return []
        with patch.object(dataset, 'read_session', read), dataset.use_dataset('demo_new'):
            self.assertEqual(search(None), [])

    def test_citation_identity_includes_dataset_and_respects_legacy_source(self):
        from types import SimpleNamespace
        import threading
        from app.agent import tools
        for schema in ['public', 'demo_new']:
            db = MagicMock()
            db.scalar.side_effect = [None, 0]
            context = SimpleNamespace(conversation_id='c', run_id='r', user_id='u',
                                      lock=threading.Lock(), citations_new=[])
            with patch.object(tools, 'SessionLocal') as factory, dataset.use_dataset('demo_current'):
                factory.return_value.__enter__.return_value = db
                tools.cite(context, 'record', 'same-record-id', extra={'kb_schema': schema})
            row = db.add.call_args.args[0]
            self.assertEqual(row.extra['kb_schema'], schema)
            self.assertEqual(row.ref_id, ('demo_new|' if schema != 'public' else '') + 'same-record-id')


if __name__ == '__main__':
    unittest.main()
