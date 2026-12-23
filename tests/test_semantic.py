"""Version, provenance and worker isolation contracts; no GPU or graph writes."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
from app.semantic.contracts import SemanticError, chunk_hash, file_hash, profile_fingerprint, vector_valid
from app.semantic.scope import Scope
from app.semantic.evidence import EvidenceStore
from app.semantic.graph import GraphRetriever
from app.semantic.encoder import QueryEncoder
from app.semantic.process import JsonWorker


def write(path, value):
    path.write_text(json.dumps(value))


class Fixture(unittest.TestCase):
    def setUp(self):
        base = ROOT / 'outputs/test-semantic'
        base.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(dir=base))
        self.source = self.folder / 'source.md'
        self.source.write_text('菌株 A produced 1.2 g/L at 48 h.\n')
        self.pointer = self.folder / 'pointer.json'
        write(self.pointer, {'entity_extension': {'release_id': 'entity'}, 'quality_extension': {'release_id': 'quality'}})
        self.quality = self.folder / 'quality.json'
        write(self.quality, {'input_release': 'base', 'neo4j': {}})
        self.manifest = self.folder / 'manifest.json'
        write(self.manifest, {'evidence_batches': ['published'], 'papers': [
            {'paper_id': 'DOI:paper', 'case_id': 'P1', 'title': 'Paper', 'source_path': str(self.source),
             'source_sha256': file_hash(self.source)}]})
        self.baseline = self.folder / 'baseline.sqlite'
        with sqlite3.connect(self.baseline) as db:
            db.execute('CREATE TABLE papers(id TEXT PRIMARY KEY,split TEXT)')
            db.execute("INSERT INTO papers VALUES('DOI:paper','application')")
        self.lookup = self.folder / 'lookup.sqlite'
        self.chunk = {'rag_chunk_id': 'rag_123', 'chunk_type': 'source_passage',
            'chunk_text': self.source.read_text(), 'embedding_model': 'Qwen/Qwen3-Embedding-4B',
            'embedding_dim': 1024, 'import_run_id': 'published', 'validation_status': 'candidate',
            'metadata': {'paper_id': 'DOI:paper', 'article_case_id': 'P1', 'model_revision': 'revision',
                         'source_sha256': file_hash(self.source),
                         'source_intervals': [{'start': 0, 'end': len(self.source.read_text())}]}}
        self.chunk['chunk_hash'] = chunk_hash(self.chunk)
        with sqlite3.connect(self.lookup) as db:
            db.execute('CREATE TABLE chunks(rag_chunk_id TEXT PRIMARY KEY,payload TEXT)')
            db.execute('INSERT INTO chunks VALUES(?,?)', ('rag_123', json.dumps(self.chunk)))
        self.profile_path = self.folder / 'profile.json'
        self.data = {'schema': 'metabolic_semantic_profile_v1',
            'pins': {'pointer': str(self.pointer), 'pointer_sha256': file_hash(self.pointer),
                     'entity_release': 'entity', 'quality_release': 'quality',
                     'quality_config': str(self.quality), 'quality_config_sha256': file_hash(self.quality),
                     'quality_baseline': str(self.baseline)},
            'corpus': {'version': 'base', 'manifest': str(self.manifest), 'manifest_sha256': file_hash(self.manifest),
                       'lookup': str(self.lookup), 'index_name': 'fixed_index', 'label': 'FixedLabel'},
            'model': {'model_id': 'Qwen/Qwen3-Embedding-4B', 'revision': 'revision', 'dimension': 1024,
                      'local_path': str(self.folder), 'query_prefix': 'Instruction\nQuery: ', 'document_prefix': '',
                      'normalize_embeddings': True, 'max_tokens': 8192, 'cpu_threads': 4,
                      'device': 'cuda:0', 'gpu_uuid': 'GPU-fixture', 'min_free_gpu_bytes': 1000,
                      'gpu_memory_fraction': .2, 'file_fingerprints': {}},
            'runtime': {'encoder_python': sys.executable, 'graph_python': sys.executable, 'cache_dir': str(self.folder),
                        'device_lock': str(self.folder / 'device.lock')},
            'limits': {'max_source_bytes': 1024 * 1024, 'candidate_count': 128,
                       'max_query_chars': 500, 'transaction_seconds': 12},
            'compatibility_receipt': str(self.folder / 'compat.json')}
        self.persist()
        self.node = {'rag_chunk_id': 'rag_123', 'paper_id': 'DOI:paper', 'chunk_hash': self.chunk['chunk_hash'],
                     'model': 'Qwen/Qwen3-Embedding-4B', 'revision': 'revision', 'dimension': 1024,
                     'corpus_version': 'published', 'chunk_type': 'source_passage', 'score': .9}

    def persist(self):
        write(self.profile_path, self.data)
        write(Path(self.data['compatibility_receipt']), {'status': 'passed',
            'profile_fingerprint': profile_fingerprint(self.data),
            'encoder_code_sha256': file_hash(ROOT / 'metabolic-agent/backend/app/semantic/encoder.py')})

    def scope(self):
        return Scope(self.profile_path)

    def test_frozen_profile_is_accepted(self):
        self.assertEqual(self.scope().versions()['corpus_version'], 'base')

    def test_changed_publication_is_rejected(self):
        scope = self.scope()
        write(self.pointer, {'entity_extension': {'release_id': 'new'}})
        with self.assertRaises(SemanticError):
            scope.assert_current()

    def test_changed_manifest_is_rejected(self):
        write(self.manifest, {'papers': [], 'evidence_batches': []})
        with self.assertRaises(SemanticError):
            self.scope()

    def test_incompatible_base_release_is_rejected(self):
        write(self.quality, {'input_release': 'other', 'neo4j': {}})
        self.data['pins']['quality_config_sha256'] = file_hash(self.quality)
        self.persist()
        with self.assertRaises(SemanticError):
            self.scope()

    def test_missing_or_wrong_compatibility_receipt_is_rejected(self):
        write(Path(self.data['compatibility_receipt']), {'status': 'passed', 'profile_fingerprint': 'other'})
        with self.assertRaises(SemanticError):
            self.scope()

    def test_query_protocol_change_invalidates_receipt(self):
        self.data['model']['query_prefix'] = 'changed'
        write(self.profile_path, self.data)
        with self.assertRaises(SemanticError):
            self.scope()

    def test_oversized_candidate_budget_is_rejected(self):
        self.data['limits']['candidate_count'] = 1000000
        self.persist()
        with self.assertRaises(SemanticError):
            self.scope()

    def test_original_source_and_candidate_status_round_trip(self):
        store = EvidenceStore(self.scope())
        try:
            result = store.recover(self.node)
            self.assertEqual(result['text'], self.source.read_text())
            self.assertTrue(result['source_verified'])
            self.assertEqual(result['scientific_status'], 'not_independently_scientifically_accepted')
        finally:
            store.close()

    def test_vector_to_text_hash_mismatch_is_rejected(self):
        store = EvidenceStore(self.scope())
        try:
            with self.assertRaises(SemanticError):
                store.recover(self.node | {'chunk_hash': 'wrong'})
        finally:
            store.close()

    def test_model_revision_mismatch_is_rejected(self):
        store = EvidenceStore(self.scope())
        try:
            with self.assertRaises(SemanticError):
                store.recover(self.node | {'revision': 'another-model'})
        finally:
            store.close()

    def test_lookup_key_cannot_return_a_different_chunk_identity(self):
        changed = deepcopy(self.chunk)
        changed['rag_chunk_id'] = 'rag_other'
        changed['chunk_hash'] = chunk_hash(changed)
        with sqlite3.connect(self.lookup) as db:
            db.execute('UPDATE chunks SET payload=? WHERE rag_chunk_id=?', (json.dumps(changed), 'rag_123'))
        store = EvidenceStore(self.scope())
        try:
            with self.assertRaisesRegex(SemanticError, '编号'):
                store.recover(self.node | {'chunk_hash': changed['chunk_hash']})
        finally:
            store.close()

    def test_changed_source_is_rejected_after_cache_fill(self):
        store = EvidenceStore(self.scope())
        try:
            store.recover(self.node)
            self.source.write_text('different data')
            with self.assertRaises(SemanticError):
                store.recover(self.node)
        finally:
            store.close()

    def test_wrong_batch_is_rejected(self):
        store = EvidenceStore(self.scope())
        try:
            with self.assertRaises(SemanticError):
                store.recover(self.node | {'corpus_version': 'unpublished'})
        finally:
            store.close()

    def test_graph_search_skips_unpublished_nodes_and_uses_fixed_index(self):
        graph = GraphRetriever.__new__(GraphRetriever)
        graph.scope = self.scope()
        graph.store = EvidenceStore(graph.scope)
        graph.query = MagicMock(return_value=[self.node | {'corpus_version': 'unpublished'},
                                             self.node | {'paper_id': 'DOI:outside'}, self.node])
        try:
            result = graph.search([1.] + [0.] * 1023, 3)
            self.assertEqual(len(result['hits']), 1)
            self.assertEqual(result['excluded']['outside_corpus_batch'], 1)
            self.assertEqual(result['excluded']['outside_published_paper'], 1)
            self.assertEqual(graph.query.call_args.args[1]['index'], 'fixed_index')
            self.assertIn('db.index.vector.queryNodes', graph.query.call_args.args[0])
        finally:
            graph.store.close()

    def test_encoder_uses_prefix_truncation_and_left_padding_without_downloads(self):
        fake_torch = SimpleNamespace(float16='float16', set_num_threads=MagicMock(),
            __version__='2.7.1+cu126', version=SimpleNamespace(cuda='12.6'),
            cuda=SimpleNamespace(is_available=lambda: True, mem_get_info=lambda device: (100000, 1000000),
                                 set_per_process_memory_fraction=MagicMock()))
        model = MagicMock()
        model.tokenizer.encode.return_value = [1, 2]
        model.encode.return_value = np.asarray([[1.] + [0.] * 1023])
        constructor = MagicMock(return_value=model)
        with patch.dict(sys.modules, {'torch': fake_torch, 'sentence_transformers': SimpleNamespace(SentenceTransformer=constructor)}), \
                patch('app.semantic.encoder.subprocess.check_output', return_value='0, 0'):
            encoder = QueryEncoder(self.scope())
            encoder.encode('中文问题')
            self.assertEqual(model.encode.call_args.args[0], ['Instruction\nQuery: 中文问题'])
            self.assertEqual(model.encode.call_args.kwargs['truncate_dim'], 1024)
            self.assertTrue(model.encode.call_args.kwargs['normalize_embeddings'])
            encoder.encode('document', query=False)
            self.assertEqual(model.encode.call_args.args[0], ['document'])
            self.assertEqual(constructor.call_args.kwargs['tokenizer_kwargs'], {'padding_side': 'left'})
            self.assertTrue(constructor.call_args.kwargs['local_files_only'])
            encoder.close()

    def test_worker_environment_contains_no_site_credentials(self):
        import os
        scope = self.scope()
        with patch.dict(os.environ, {'LLM_API_KEY': 'fixture-secret', 'KIMI_API_KEY': 'fixture-secret'}), \
             patch('app.semantic.process.subprocess.Popen') as process:
            process.return_value.poll.return_value = None
            process.return_value.stderr.readline.return_value = b''
            worker = JsonWorker(scope, 'encoder')
            worker._readline = MagicMock(return_value={'type': 'ready', 'profile_fingerprint': scope.fingerprint})
            worker._start(99999999999)
        environment = process.call_args.kwargs['env']
        self.assertFalse('LLM_API_KEY' in environment)
        self.assertFalse('KIMI_API_KEY' in environment)
        self.assertEqual(environment['CUDA_VISIBLE_DEVICES'], 'GPU-fixture')
        self.assertEqual(environment['HF_HUB_OFFLINE'], '1')


class VectorTests(unittest.TestCase):
    def test_zero_nonfinite_wrong_dimension_and_boolean_vectors_rejected(self):
        for vector in [[0.] * 1024, [1.], [float('nan')] + [0.] * 1023, [True] + [0.] * 1023]:
            with self.assertRaises(SemanticError):
                vector_valid(vector, 1024)

    def test_status_does_not_claim_readiness_when_profile_fails(self):
        from app.semantic import service
        with patch('app.config.get_settings', return_value=SimpleNamespace(neo4j_semantic_enabled=True)), \
                patch.object(service, 'configured', side_effect=SemanticError('version drift')):
            with self.assertLogs('app.semantic.service', 'ERROR'):
                state = service.status_snapshot()
        self.assertTrue(state['enabled'])
        self.assertFalse(state['verified'])

    def test_disabled_status_does_not_load_model(self):
        from app.semantic import service
        with patch('app.config.get_settings', return_value=SimpleNamespace(neo4j_semantic_enabled=False)), \
                patch.object(service, 'configured') as configured:
            self.assertEqual(service.status_snapshot(), {'enabled': False, 'verified': False})
            configured.assert_not_called()

    def test_historical_semantic_citation_uses_frozen_text_without_current_graph(self):
        from app.routers import chat
        from app.models import Citation
        passage = {'case_id': 'P1', 'paper_id': 'DOI:old', 'title': 'Old paper', 'text': 'Frozen old evidence',
                   'start': 12, 'end': 31, 'line_start': 2, 'line_end': 2, 'total_lines': 9,
                   'total_chars': 99, 'source_sha256': 'old-source-hash'}
        snapshot = {'versions': {'entity_release': 'old'}, 'passage': passage}
        row = Citation(tag='E1', kind='neo4j', ref_id='old-id', title='Old paper', quote=passage['text'],
            location='old location', paper_id='DOI:old', record_id='',
            extra={'evidence_type': 'semantic_source_passage', 'snapshot': snapshot,
                   'entity_release_id': 'old', 'quality_release_id': 'old-quality'})
        db = MagicMock()
        db.scalar.return_value = row
        with patch.object(chat, 'own_conv', return_value=SimpleNamespace(id='conv')), \
                patch('app.semantic.service.configured', side_effect=SemanticError('new publication')) as current:
            result = chat.citation_detail('conv', 'E1', SimpleNamespace(id='user'), db)
        self.assertEqual(result['source']['text'], passage['text'])
        self.assertEqual(result['source']['source_sha256'], 'old-source-hash')
        self.assertTrue(result['source']['frozen_snapshot'])
        current.assert_not_called()


if __name__ == '__main__':
    unittest.main()
