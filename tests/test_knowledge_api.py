"""Meaningful remote boundary failures; no live database, model or knowledge writes."""
from __future__ import annotations

import json
import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
from app.knowledge.api import create_app
from app.knowledge.client import KnowledgeClient
from app.knowledge.contracts import API_VERSION, KnowledgeError, Pins, Query, canonical, sha256
from app.knowledge.service import KnowledgeService
from app.knowledge.snapshots import freeze_citation, replay_citation

TOKEN = 'test-only-knowledge-service-token-00000000'
PINS = Pins(entity_release='e', quality_release='q', corpus_version='c',
            profile_fingerprint='a' * 64, demo_schema='demo_fixture')


def request(operation='graph.search', arguments=None):
    return {'operation': operation, 'arguments': {'query': 'glucose'} if arguments is None else arguments,
            'pins': PINS.model_dump(), 'kb_schema': None}


def envelope(data, operation='graph.search', **changes):
    return {'api_version': API_VERSION, 'operation': operation, 'pins': PINS.model_dump(),
            'requested_schema': None, 'data': data, 'sha256': sha256(data)} | changes


class DummyService:
    pins = PINS

    def __init__(self):
        self.called = 0

    def execute(self, query):
        self.called += 1
        return envelope({'record_id': 'r', 'value': 0}, operation=query.operation)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.service = DummyService()
        self.client = TestClient(create_app(TOKEN, self.service, max_response_bytes=4096))
        self.headers = {'Authorization': 'Bearer ' + TOKEN}

    def test_anonymous_and_wrong_token_are_rejected_before_query(self):
        for headers in ({}, {'Authorization': 'Bearer wrong'}):
            self.assertEqual(self.client.post('/v1/query', json=request(), headers=headers).status_code, 401)
            self.assertEqual(self.client.get('/v1/capabilities', headers=headers).status_code, 401)
        self.assertEqual(self.service.called, 0)

    def test_health_does_not_claim_readiness(self):
        value = self.client.get('/health').json()
        self.assertEqual(value['readiness'], 'use_authenticated_query')
        self.assertNotIn('pins', value)

    def test_valid_query_and_zero_preserved(self):
        value = self.client.post('/v1/query', json=request(), headers=self.headers)
        self.assertEqual(value.status_code, 200)
        self.assertEqual(value.json()['data']['value'], 0)
        self.assertEqual(value.headers['cache-control'], 'no-store')

    def test_large_request_is_rejected_without_dispatch(self):
        result = self.client.post('/v1/query', content=b' ' * 17000, headers=self.headers)
        self.assertEqual(result.status_code, 413)
        self.assertEqual(self.service.called, 0)

    def test_invalid_json_is_not_a_successful_empty_result(self):
        self.assertEqual(self.client.post('/v1/query', content=b'{', headers=self.headers).status_code, 422)

    def test_exceptions_do_not_expose_private_paths(self):
        with patch.object(self.service, 'execute', side_effect=RuntimeError('/private/path')):
            response = self.client.post('/v1/query', json=request(), headers=self.headers)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('/private/path', response.text)

    def test_large_response_is_rejected(self):
        with patch.object(self.service, 'execute', return_value=envelope({'x': 'x' * 5000})):
            self.assertEqual(self.client.post('/v1/query', json=request(), headers=self.headers).status_code, 413)


class ClientTests(unittest.TestCase):
    def client(self, value=None, status=200, **kwargs):
        def transport(req):
            self.assertEqual(req.headers['Authorization'], 'Bearer ' + TOKEN)
            self.assertEqual(req.url.path, '/v1/query')
            return httpx.Response(status, json=value or envelope({'value': 0}))
        return KnowledgeClient('http://127.0.0.1:10001', TOKEN, PINS,
                               transport=httpx.MockTransport(transport), **kwargs)

    def test_remote_result_preserves_zero(self):
        self.assertEqual(self.client().query('graph.search', {'query': 'x'}), {'value': 0})

    def test_wrong_versions_hash_operation_and_schema_are_rejected(self):
        for changes in ({'pins': PINS.model_dump() | {'entity_release': 'other'}},
                        {'sha256': '0' * 64}, {'operation': 'graph.record'},
                        {'requested_schema': 'public'}, {'api_version': 'unknown'}):
            with self.subTest(changes=changes), self.assertRaises(KnowledgeError):
                self.client(envelope({'x': 1}, **changes)).query('graph.search', {'query': 'x'})

    def test_network_error_and_redirect_are_not_empty_results(self):
        with self.assertRaises(KnowledgeError):
            self.client(status=307).query('graph.status')
        client = self.client()
        def fail(req):
            raise httpx.ConnectError('offline')
        client.transport = httpx.MockTransport(fail)
        with self.assertRaises(KnowledgeError):
            client.query('graph.status')

    def test_size_limit(self):
        with self.assertRaises(KnowledgeError):
            self.client(envelope({'x': 'a' * 6000}), max_bytes=4096).query('graph.search', {'query': 'x'})

    def test_wall_clock_timeout_cancels_a_slow_peer(self):
        async def slow(request):
            await asyncio.sleep(1)
            return httpx.Response(200, json=envelope({}))
        client = KnowledgeClient('http://127.0.0.1:10001', TOKEN, PINS, timeout=0.02,
                                 transport=httpx.MockTransport(slow))
        with self.assertRaises(KnowledgeError):
            client.query('graph.status')

    def test_no_arbitrary_code_or_unbounded_parameters(self):
        for operation, args in [('cypher', {}), ('graph.search', {'query': 'x', 'limit': 6}),
                                ('graph.search', {'query': 'x', 'limit': True}),
                                ('graph.search', {'query': 'x', 'path': '/etc/passwd'})]:
            with self.subTest(operation=operation, args=args), self.assertRaises((KnowledgeError, ValidationError)):
                self.client().query(operation, args)

    def test_plaintext_remote_and_url_credentials_are_rejected(self):
        for url in ['http://82.0.0.1:9000', 'http://localhost:9000', 'https://u:p@example.com',
                    'https://example.com/redirect', 'https://example.com?token=x']:
            with self.subTest(url=url), self.assertRaises(KnowledgeError):
                KnowledgeClient(url, TOKEN, PINS)


class DispatchTests(unittest.TestCase):
    def service(self):
        service = KnowledgeService.__new__(KnowledgeService)
        service.pins = PINS
        return service

    def test_version_changes_during_read_reject_result(self):
        service = self.service()
        other = PINS.model_copy(update={'quality_release': 'changed'})
        with patch.object(service, 'current_pins', side_effect=[PINS, other]), \
             patch.object(service, 'dispatch', return_value={'x': 1}), self.assertRaises(KnowledgeError):
            service.execute(Query.model_validate(request()))

    def test_unknown_operation_and_schema_never_dispatch(self):
        service = self.service()
        for change in [{'operation': 'run_sql'}, {'kb_schema': 'demo_unapproved'},
                       {'pins': PINS.model_dump() | {'entity_release': 'other'}}]:
            with patch.object(service, 'current_pins', return_value=PINS), \
                 patch.object(service, 'dispatch') as dispatch, self.assertRaises(KnowledgeError):
                service.execute(Query.model_validate(request() | change))
            dispatch.assert_not_called()

    def test_remote_kb_never_opens_local_knowledge_session(self):
        from app.kb import service
        with patch('app.knowledge.client.remote_enabled', return_value=True), \
             patch('app.knowledge.client.KnowledgeClient.configured') as configured, \
             patch('app.kb.dataset.read_session') as local:
            configured.return_value.query.return_value = {'record_id': 'r'}
            self.assertEqual(service.get_record(None, 'r'), {'record_id': 'r'})
            self.assertEqual(configured.return_value.query.call_args.args[0], 'kb.get_record')
            local.assert_not_called()

    def test_graph_record_does_not_use_local_cli_in_remote_mode(self):
        from app.knowledge.backend import graph_record
        with patch('app.knowledge.backend.remote_enabled', return_value=True), \
             patch('app.knowledge.backend.KnowledgeClient.configured') as remote, \
             patch('app.neo4j.records.read_record') as local:
            remote.return_value.query.return_value = {'state': 'found'}
            self.assertEqual(graph_record(None, 'r'), {'state': 'found'})
            local.assert_not_called()


class SnapshotTests(unittest.TestCase):
    def test_legacy_saved_quote_is_available_when_source_service_is_offline(self):
        from app.routers.chat import citation_detail
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        row = SimpleNamespace(quote='previously saved quote', kind='source', record_id='',
                              extra={'case_id': 'P1', 'start': 0, 'end': 1})
        db = MagicMock()
        db.scalar.return_value = row
        with patch('app.routers.chat.own_conv'), \
             patch('app.routers.chat.manager.citation_dict', return_value={'tag': 'E1'}), \
             patch('app.kb.service.read_source', side_effect=KnowledgeError('offline')):
            result = citation_detail('conv', 'E1', SimpleNamespace(), db)
        self.assertEqual(result['quote'], 'previously saved quote')
        self.assertTrue(result['knowledge_unavailable'])

    def test_saved_source_replays_offline_with_generated_ranges(self):
        source = {'text': 'fixture', 'generated_ranges': [{'start': 0, 'end': 7}], 'focus': None}
        with patch('app.knowledge.snapshots.expected_pins', return_value=PINS):
            extra = freeze_citation('source', 'fixture', 'title', 'p', '', {'_knowledge_source': source})
        with patch('app.knowledge.client.KnowledgeClient.configured', side_effect=AssertionError('offline')):
            detail = replay_citation({}, json.loads(json.dumps(extra)))
        self.assertEqual(detail['source']['generated_ranges'], source['generated_ranges'])
        self.assertTrue(detail['frozen_snapshot'])
        self.assertEqual(detail['knowledge_versions'], PINS.model_dump())

    def test_mutated_snapshot_is_rejected(self):
        with patch('app.knowledge.snapshots.expected_pins', return_value=PINS):
            extra = freeze_citation('record', 'zero', 'title', 'p', 'r', {'_knowledge_record': {'value': 0}})
        self.assertEqual(replay_citation({}, extra)['record']['value'], 0)
        extra['knowledge_snapshot']['record']['value'] = 1
        with self.assertRaises(KnowledgeError):
            replay_citation({}, extra)

    def test_service_credentials_are_not_forwarded_to_agent(self):
        from app.agent import sandbox
        from types import SimpleNamespace
        with patch.dict('os.environ', {'KNOWLEDGE_API_TOKEN': TOKEN}), \
             patch('app.agent.sandbox.get_settings', return_value=SimpleNamespace(sandbox_driver='local')), \
             patch('app.agent.sandbox.subprocess.Popen') as spawn:
            sandbox.spawn_runner('fixture', ROOT)
        self.assertNotIn('KNOWLEDGE_API_TOKEN', spawn.call_args.kwargs['env'])
