"""Non-vector evidence boundaries: no model, vector index or production writes."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
from app.corpus.scope import CorpusError, CorpusScope
from app.corpus.service import CorpusService
from app.agent.corpus_tools import tool_specs


def write(path, data):
    path.write_text(json.dumps(data))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CorpusTests(unittest.TestCase):
    def setUp(self):
        folder = ROOT/'outputs/test-corpus'
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(dir=folder))
        self.source = self.folder/'source.md'
        self.source.write_text('# Study\n# Results\nYeast produced 1.2 g/L coumarate.\n'*2 +
                               '# References\nOther paper on coumarate.\n')
        self.pointer = self.folder/'pointer.json'
        write(self.pointer, {'entity_extension': {'release_id': 'e'}, 'quality_extension': {'release_id': 'q'}})
        self.quality = self.folder/'quality.json'
        write(self.quality, {'input_release': 'base'})
        self.manifest = self.folder/'manifest.json'
        self.paper = {'paper_id': 'DOI:one', 'canonical_paper_id': 'DOI:one', 'case_id': 'P1',
                      'title': 'Coumarate production in Saccharomyces cerevisiae',
                      'source_path': str(self.source), 'source_sha256': sha(self.source)}
        write(self.manifest, {'papers': [self.paper, self.paper | {'paper_id': 'DOI:unpublished'}]})
        baseline = self.folder/'baseline.sqlite'
        with sqlite3.connect(baseline) as db:
            db.execute('CREATE TABLE papers(id TEXT PRIMARY KEY)')
            db.execute("INSERT INTO papers VALUES('DOI:one')")
        self.data = {'schema': 'metabolic_corpus_profile_v1',
            'pins': {'pointer': str(self.pointer), 'pointer_sha256': sha(self.pointer),
                     'entity_release': 'e', 'quality_release': 'q', 'quality_config': str(self.quality),
                     'quality_config_sha256': sha(self.quality), 'quality_baseline': str(baseline)},
            'corpus': {'version': 'base', 'manifest': str(self.manifest), 'manifest_sha256': sha(self.manifest)},
            'limits': {'max_source_bytes': 1024*1024, 'max_output_chars': 6000, 'max_output_lines': 100}}
        self.profile = self.folder/'profile.json'
        write(self.profile, self.data)

    def service(self):
        return CorpusService(self.profile)

    def test_only_published_intersection_is_discoverable(self):
        result = self.service().find('coumarate cerevisiae')
        self.assertEqual([p['paper_id'] for p in result['papers']], ['DOI:one'])
        self.assertEqual(result['scope'], 'published_paper_metadata_only')
        self.assertFalse(result['used']['vector'])

    def test_body_terms_do_not_claim_metadata_matches(self):
        self.assertEqual(self.service().find('produced')['papers'], [])

    def test_doi_and_case_identifiers_resolve(self):
        service = self.service()
        self.assertEqual(service.find('P1')['papers'][0]['paper_id'], 'DOI:one')
        result = service.read('DOI:one', query='1.2 g/L')
        self.assertTrue(result['passage']['source_verified'])
        self.assertEqual(result['passage']['text'], self.source.read_text())
        self.assertFalse(result['used']['vector'])

    def test_source_change_after_cached_read_rejected(self):
        service = self.service()
        service.read('P1')
        self.source.write_text('wrong data')
        with self.assertRaises(CorpusError):
            service.read('P1')

    def test_publication_drift_fails_existing_service(self):
        service = self.service()
        write(self.pointer, {'entity_extension': {'release_id': 'new'}})
        with self.assertRaises(CorpusError):
            service.find('coumarate')
        with self.assertRaises(CorpusError):
            service.read('P1')

    def test_wrong_base_and_manifest_hash_rejected(self):
        self.data['corpus']['version'] = 'other'
        write(self.profile, self.data)
        with self.assertRaises(CorpusError):
            self.service()
        self.data['corpus']['version'] = 'base'
        self.data['corpus']['manifest_sha256'] = 'wrong'
        write(self.profile, self.data)
        with self.assertRaises(CorpusError):
            self.service()

    def test_missing_literal_is_not_global_absence(self):
        result = self.service().read('P1', query='absent')
        self.assertEqual(result['state'], 'no_literal_match')
        self.assertNotIn('passage', result)

    def test_unpublished_or_unknown_source_cannot_be_read(self):
        for identifier in ('DOI:unpublished', '../../secrets'):
            with self.assertRaises(CorpusError):
                self.service().read(identifier)

    def test_page_and_line_budgets(self):
        for kwargs in ({'limit': 11}, {'offset': 501}):
            with self.assertRaises(CorpusError):
                self.service().find('coumarate', **kwargs)
        for kwargs in ({'line_from': 1, 'line_to': 101}, {'query': 'x', 'line_from': 1},
                       {'start': 1, 'line_from': 1}, {'line_to': 4}, {'start': -1}):
            with self.assertRaises(CorpusError):
                self.service().read('P1', **kwargs)

    def test_reference_hits_are_explicit(self):
        result = self.service().read('P1', query='Other paper')
        self.assertTrue(result['matches'][0]['reference_section'])
        self.assertEqual(result['passage']['evidence_role'], 'reference_section')

    def test_long_line_can_be_continued_without_skipping(self):
        self.source.write_text('x'*9000 + '\nlast line\n')
        self.paper['source_sha256'] = sha(self.source)
        write(self.manifest, {'papers': [self.paper]})
        self.data['corpus']['manifest_sha256'] = sha(self.manifest)
        write(self.profile, self.data)
        service = self.service()
        first = service.read('P1')
        second = service.read('P1', start=first['next_start'])
        self.assertEqual(first['passage']['text'] + second['passage']['text'], self.source.read_text())

    def test_read_tool_registers_frozen_source_only_after_read(self):
        citations = []
        def cite(*args, **kwargs):
            citations.append(kwargs)
            return 'E1'
        with patch('app.corpus.service.configured', return_value=self.service()):
            tools = tool_specs(cite)
            tools['corpus_find_papers']['fn'](None, 'coumarate')
            self.assertEqual(citations, [])
            output = tools['corpus_read_source']['fn'](None, 'P1', query='1.2 g/L')
        self.assertIn('[E1]', output)
        payload = citations[0]['extra']
        self.assertEqual(payload['evidence_type'], 'published_source_passage')
        self.assertEqual(payload['snapshot']['passage']['text'], self.source.read_text())

    def test_disabled_vectors_are_unavailable_to_agent(self):
        from app.agent.tools import tools_for
        cfg = SimpleNamespace(neo4j_enabled=True, neo4j_semantic_enabled=False, corpus_enabled=True)
        with patch('app.config.get_settings', return_value=cfg):
            names = tools_for(SimpleNamespace(kb_mode='hybrid'))
        self.assertIn('corpus_find_papers', names)
        self.assertIn('corpus_read_source', names)
        self.assertIn('neo4j_read_record', names)
        self.assertNotIn('neo4j_semantic_search', names)
        self.assertNotIn('neo4j_read_passage', names)

    def test_cloud_key_alone_cannot_enable_embedding_calls(self):
        from app.kb.embed import embed_query, embed_texts, rerank
        cfg = SimpleNamespace(kb_vector_enabled=False, siliconflow_api_key='fixture')
        with patch('app.kb.embed.get_settings', return_value=cfg), patch('app.kb.embed._post') as post:
            self.assertIsNone(embed_query('query'))
            self.assertIsNone(embed_texts(['text']))
            self.assertIsNone(rerank('query', ['text']))
            post.assert_not_called()


if __name__ == '__main__':
    unittest.main()
