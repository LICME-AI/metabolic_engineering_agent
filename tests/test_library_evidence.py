"""Fixed-source regressions for evidence completeness, counting, and attribution."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.library.evidence import extracted_evidence
from app.library.evidence_summary import load_summary
from app.library.projection import digest
from app.library.quote_location import locate_quote
from app.library.store import Library, file_sha


class EvidenceAdapterTests(unittest.TestCase):
    def test_transport_projection_keeps_actual_source_text_offsets_and_quote_metadata(self):
        from app.library.details import public
        passage = {'paper_id':'p','title':'Fixture','text':'Real source text','start':12,'end':28,
            'line_start':2,'line_end':3,'source_kind':'published_source_text','source_verified':True,
            'source_sha256':'a'*64,'reported_source_location':{'figure':'Figure 7'},'quote_verified':True,
            'source_path':'/private/never-publish','internal_detail':'not part of the public source contract'}
        result = public({'source':passage})['source']
        self.assertEqual(result['text'],'Real source text')
        self.assertEqual((result['start'],result['end']),(12,28))
        self.assertEqual(result['reported_source_location']['figure'],'Figure 7')
        self.assertNotIn('source_path',result)
        self.assertNotIn('internal_detail',result)
        self.assertEqual(public({'source':{'doi':'10.1/fixture','source_path':'/private/file'}}),{'source':{'doi':'10.1/fixture'}})

    def test_object_empty_and_invalid_entries_never_become_fake_quote_counts(self):
        fields = {'evidence_spans': {'claim': 'one', 'quote': 'A zero measurement.',
            'source_location': {'section': 'Results', 'figure': 'Fig. 7'}}}
        before = digest(fields)
        entries, status = extracted_evidence(fields)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['position'], 0)
        self.assertIn('singleton_evidence_object', status['codes'])
        self.assertIn('Fig. 7', entries[0]['location_label'])
        self.assertEqual(digest(fields), before)
        entries, status = extracted_evidence({'evidence_spans': [None, {'quote': ''}, {'quote': '   '}, {'quote': 12}]})
        self.assertEqual(entries, [])
        self.assertIn('no_reported_quote', status['codes'])
        self.assertIn('invalid_evidence_entry', status['codes'])

    def test_original_array_positions_and_all_location_metadata_survive(self):
        fields = {'evidence_spans': [{'quote': ''}, {'quote': 'Kept literal quote', 'claim': 'Claim',
            'source_location': {'section': 'Results', 'table': 'Table 2', 'figure': 'Figure 3',
                'supplementary': 'S4', 'paragraph': 2, 'paragraph_note': 'second block'}}]}
        entries, status = extracted_evidence(fields)
        self.assertEqual(entries[0]['position'], 1)
        for label in ['Results', 'Table 2', 'Figure 3', 'S4', 'second block']:
            self.assertIn(label, entries[0]['location_label'])
        self.assertFalse(entries[0]['verified'])
        self.assertIn('empty_evidence_quote', status['codes'])

    def test_format_matching_returns_real_offsets_and_never_changes_source(self):
        text = r'TA2945 produced lactate (a maximum of $6 . 2 \pm 0 . 2 3 \mathrm { m M }$ produced by TA2945\_3 h at 36 h).'
        quote = 'TA2945 produced lactate (a maximum of 6.2 ± 0.23 mM produced by TA2945_3 h at 36 h).'
        found = locate_quote(text, quote)
        self.assertEqual(found['method'], 'format_normalized_quote')
        self.assertEqual(text[found['start']:found['end']], text)
        self.assertIsNone(locate_quote(text, quote.replace('6.2', '9.2')))
        self.assertIsNone(locate_quote(text, 'short text'))

    def test_omission_segments_are_ordered_and_bounded(self):
        text = 'The original control showed stable growth. Extra details here. Final biomass remained comparable.'
        quote = 'The original control showed stable growth...Final biomass remained comparable.'
        self.assertEqual(locate_quote(text, quote)['method'], 'quoted_segments_with_omission')
        self.assertIsNone(locate_quote(text, 'Final biomass remained comparable...The original control showed stable growth.'))

    def test_details_preserve_singleton_and_location_candidate_is_not_verified(self):
        from app.library.details import record, evidence
        fields = {'measurements': [{'parameter': 'yield', 'value': 0}], 'evidence_spans':
            {'quote': 'This reported quote is absent from the source.', 'claim': 'Reported claim',
             'source_location': {'section': 'A sufficiently long results heading', 'figure': 'Figure 7'}}}
        card = {'record_id': 'r', 'paper_id': 'p', 'case_id': 'P1', 'paper_title': 'Fixture'}
        lib = SimpleNamespace(locate=lambda key: {'preview': json.dumps(card), 'original_sha': 'a' * 64},
            original=lambda key: {'original': {'fields': fields}}, decisions=lambda row: [],
            paper=lambda key: {'source_available': True})
        metadata = {'paper_id': 'p', 'case_id': 'P1', 'title': 'Fixture', 'source_sha256': 'b' * 64}
        text = 'A sufficiently long results heading\nDifferent actual source text.'
        corpus = SimpleNamespace(catalog=SimpleNamespace(resolve=lambda key: metadata), reader=SimpleNamespace(source=lambda p: text))
        detail = record(lib, corpus, 'r')
        self.assertEqual(detail['measurements'][0]['value'], 0)
        self.assertEqual(detail['reported_evidence'][0]['evidence_id'], 'libev:r:0')
        found = evidence(lib, corpus, 'libev:r:0')
        self.assertFalse(found['evidence']['verified'])
        self.assertEqual(found['evidence']['location_status'], 'reported_section_candidate')
        self.assertEqual(found['source']['text'], text)
        self.assertEqual(found['evidence']['source_location']['figure'], 'Figure 7')


class EvidenceCensusTests(unittest.TestCase):
    def test_census_reuses_indexes_counts_singleton_once_and_pins_versions(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
        from build_library_evidence import build
        root = Path(tempfile.mkdtemp(dir=os.environ['DATA_DIR']))
        original = root / 'original.jsonl'
        fields = [
            {'evidence_spans': [{'quote': 'First original quote'}, {'quote': ''}]},
            {'evidence_spans': {'quote': 'Second original quote', 'source_location': {'table': 'Table 1'}}},
            {'evidence_spans': [None]},
        ]
        db = sqlite3.connect(root / 'library.sqlite')
        db.execute('CREATE TABLE records(rid TEXT,shard TEXT,off INTEGER,size INTEGER,original_sha TEXT,featured INTEGER)')
        with original.open('wb') as out:
            for i, field in enumerate(fields):
                row = {'original': {'id': 'r' + str(i), 'paper_id': 'p', 'fields': field}}
                row['original_sha256'] = digest(row['original'])
                raw = (json.dumps(row) + '\n').encode()
                db.execute('INSERT INTO records VALUES(?,?,?,?,?,?)', ('r' + str(i), original.name, out.tell(), len(raw), row['original_sha256'], int(i == 1)))
                out.write(raw)
        db.commit()
        db.close()
        before = file_sha(root / 'library.sqlite')
        manifest = {'schema': 'metabolic_library_v1', 'id': 'demo_full_fixture', 'database': str(root / 'library.sqlite'),
            'sha256': before, 'input_identity': 'fixture-source', 'versions': {'quality_release': 'q1', 'entity_release': 'e1'},
            'counts': {'records': 3, 'featured_records': 1}, 'input_project': str(root)}
        source = root / 'catalog.json'
        source.write_text(json.dumps(manifest))
        result = build(source, root / 'new-summary')
        self.assertEqual(result['counts']['all']['quotes'], 2)
        self.assertEqual(result['counts']['all']['records_with_quotes'], 2)
        self.assertEqual(result['counts']['featured']['quotes'], 1)
        self.assertEqual(file_sha(root / 'library.sqlite'), before)
        new = json.loads((root / 'new-summary/manifest.json').read_bytes())
        summary = load_summary(new)
        self.assertEqual(summary['records_with_issues']['r1']['quote_count'], 1)
        new['versions']['entity_release'] = 'e2'
        with self.assertRaisesRegex(ValueError, 'another accepted version'):
            load_summary(new)


class AgentEvidenceTests(unittest.TestCase):
    def test_home_preserves_quote_statistics_and_dataset_unit_for_the_real_entry(self):
        from app.routers.workspace import home
        overview = {'counts': {'reported_evidence': 12, 'field_evidence': None},
            'dataset': {'full_library': True}, 'evidence_statistics': {'unit': 'nonempty_reported_quote_entries'},
            'field_coverage': [], 'vector_status': 'not_embedded_lexical', 'hosts': [
                {'id':'raw-none','name':'raw-none','label':'未提取宿主','records':5},
                {'id':'taxon:562','name':'taxon:562','label':'Escherichia coli','records':7}], 'products': [], 'papers': []}
        db = MagicMock()
        db.scalars.return_value = []
        db.scalar.return_value = 0
        user = SimpleNamespace(id='u', display_name='Fixture', username='fixture', is_admin=False)
        with patch('app.kb.service.overview', return_value=overview), patch('app.agent.manager.tokens_today', return_value=0):
            result = home(user, db)
        self.assertTrue(result['kb']['dataset']['full_library'])
        self.assertEqual(result['kb']['counts']['reported_evidence'], 12)
        self.assertIsNone(result['kb']['counts']['field_evidence'])
        self.assertEqual(result['kb']['evidence_statistics']['unit'], 'nonempty_reported_quote_entries')
        self.assertEqual([row['name'] for row in result['kb']['hosts']], ['Escherichia coli'])

    def test_agent_receives_locations_anomalies_and_continuation_without_field_claim(self):
        from app.agent import tools
        entries = [{'evidence_id': 'libev:r:' + str(n), 'quote': 'Actual quote ' + str(n),
            'claim': 'Reported claim', 'location_label': '章节：Results · 图片：Figure 7'} for n in range(7)]
        rec = {'record_id': 'r', 'case_id': 'P1', 'source_kind': 'frozen_extraction_record',
            'rows': [{'path': 'measurements[0].value', 'status': 'reported', 'value': 0}],
            'reported_evidence': entries, 'evidence_status': {'messages': ['原始格式异常']}}
        with patch.object(tools, 'SessionLocal', return_value=MagicMock()), patch('app.kb.service.get_record', return_value=rec), patch.object(tools, '_cite_card', return_value='E1'):
            result = tools.kb_get_record(MagicMock(), 'r')
            second = tools.kb_get_record(MagicMock(), 'r', evidence_offset=5)
        for expected in ['Figure 7', 'Results', 'Actual quote 0', 'evidence_offset=5', '= 0', '原始格式异常', '不等于每个字段已独立核验']:
            self.assertIn(expected, result)
        self.assertIn('Actual quote 6', second)
        self.assertNotIn('Actual quote 0', second)

    def test_unlocated_quote_does_not_fabricate_a_source_citation(self):
        from app.agent import tools
        data = {'evidence': {'quote': 'Reported quote', 'claim': 'Claim', 'verified': False,
            'location_label': '表格：Table 2', 'location_status': 'source_not_in_published_reader'},
            'record': {'paper_id': 'p', 'record_id': 'r', 'case_id': 'P1'}, 'source': None}
        with patch('app.db.SessionLocal', return_value=MagicMock()), patch('app.kb.service.get_evidence', return_value=data), patch.object(tools, 'cite', return_value='E2') as cite:
            result = tools.kb_read_evidence(MagicMock(), 'libev:r:0')
        self.assertEqual(cite.call_args.args[1], 'record')
        self.assertNotIn('_knowledge_source', cite.call_args.kwargs['extra'])
        self.assertIn('不声称原文已核验', result)
        self.assertIn('Table 2', result)

    def test_legacy_metadata_only_source_is_not_presented_as_a_readable_window(self):
        from app.agent import tools
        data = {'evidence': {'quote': 'Old recorded quote', 'verified': True},
            'record': {'paper_id': 'p', 'record_id': 'r', 'case_id': 'P1'},
            'source': {'paper_id': 'p', 'title': 'Legacy metadata without text'}}
        with patch('app.db.SessionLocal', return_value=MagicMock()), patch('app.kb.service.get_evidence', return_value=data), patch.object(tools, 'cite', return_value='E3') as cite:
            result = tools.kb_read_evidence(MagicMock(), 'libev:r:0')
        self.assertEqual(cite.call_args.args[1], 'record')
        self.assertNotIn('_knowledge_source', cite.call_args.kwargs['extra'])
        self.assertIn('legacy_source_window_unavailable', result)
        self.assertIn('未取得可读原文窗口', result)
