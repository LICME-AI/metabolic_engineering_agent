"""Contract and failure tests; fixtures never connect to or modify a real graph."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))

from app.neo4j.client import Connection, GraphClient, Neo4jQueryError
from app.neo4j.records import _run, read_record
from app.agent.neo4j_tools import tool_specs


def response(**changes):
    value = {'release_id': 'stable', 'quality_release_id': 'quality',
             'normalization_state': 'accepted_current_entity_version',
             'entities': [], 'reference_entities': [], 'matched_mentions': []}
    return value | changes


class HttpContractTests(unittest.TestCase):
    def client(self, data, status=200, max_bytes=4096):
        def serve(request):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(request.url.params['release_id'], 'stable')
            self.assertEqual(request.url.params['q'], 'glucose')
            return httpx.Response(status, json=data)
        return GraphClient(Connection('http://graph.invalid', 'stable', 'quality', max_bytes=max_bytes),
                           httpx.MockTransport(serve))

    def test_exact_pins_and_empty_result(self):
        data = self.client(response()).search('glucose', limit=1)
        self.assertEqual(data['matched_mentions'], [])
        self.assertEqual(data['release_id'], 'stable')

    def test_new_entity_version_rejected(self):
        with self.assertRaises(Neo4jQueryError):
            self.client(response(release_id='new-unapproved')).search('glucose')

    def test_wrong_science_version_rejected(self):
        with self.assertRaises(Neo4jQueryError):
            self.client(response(quality_release_id='different')).search('glucose')

    def test_unpublished_response_rejected(self):
        with self.assertRaises(Neo4jQueryError):
            self.client(response(normalization_state='staged_decision')).search('glucose')

    def test_unavailable_is_not_empty_success(self):
        with self.assertLogs('app.neo4j.client', logging.ERROR):
            with self.assertRaises(Neo4jQueryError):
                self.client({'error': 'unavailable'}, 503).search('glucose')

    def test_bad_schema_rejected(self):
        with self.assertRaises(Neo4jQueryError):
            self.client(response(matched_mentions='invalid')).search('glucose')

    def test_payload_and_window_caps(self):
        with self.assertLogs('app.neo4j.client', logging.ERROR):
            with self.assertRaises(Neo4jQueryError):
                self.client(response(extra='x' * 6000)).search('glucose')
        with self.assertRaises(Neo4jQueryError):
            self.client(response(matched_mentions=[{}, {}])).search('glucose', 1)

    def test_parameters_do_not_become_urls_or_shell(self):
        for changes in [{'query': ''}, {'query': 'x' * 201}, {'limit': True}, {'limit': 6}, {'paper_offset': -1}]:
            args = {'query': 'glucose'} | changes
            with self.assertRaises(Neo4jQueryError):
                self.client(response()).search(**args)


class RecordContractTests(unittest.TestCase):
    def setUp(self):
        folder = ROOT / 'outputs/test-neo4j'
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(dir=folder))
        self.pointer = self.folder / 'pointer.json'
        self.pointer.write_text(json.dumps({'entity_extension': {'release_id': 'stable'},
                                             'quality_extension': {'release_id': 'quality'}}))
        self.config = Connection('http://graph.invalid', 'stable', 'quality', pointer=self.pointer,
                                 query_python=Path(sys.executable), query_script=Path(__file__).resolve())
        self.row = {'record_id': 'r', 'original': {'value': 0},
                    'normalization': {'entity_release_id': 'stable', 'quality_release_id': 'quality'}}

    def read(self, content):
        return patch('app.neo4j.records._run', return_value=content)

    def test_exact_record_and_zero_value_preserved(self):
        with self.read(json.dumps(self.row).encode()):
            result = read_record(self.config, 'r')
        self.assertEqual(result['record']['original']['value'], 0)

    def test_not_found_is_explicit(self):
        with self.read(b''):
            self.assertEqual(read_record(self.config, 'missing')['state'], 'not_found')

    def test_pointer_change_blocks_execution(self):
        self.pointer.write_text('{"entity_extension":{"release_id":"new"}}')
        with self.read(b'') as run, self.assertLogs('app.neo4j.records', logging.ERROR):
            with self.assertRaises(Neo4jQueryError):
                read_record(self.config, 'r')
        run.assert_not_called()

    def test_pointer_changed_during_read_rejects_result(self):
        def change(*args):
            self.pointer.write_text('{"entity_extension":{"release_id":"new"}}')
            return json.dumps(self.row).encode()
        with patch('app.neo4j.records._run', side_effect=change), self.assertLogs('app.neo4j.records', logging.ERROR):
            with self.assertRaises(Neo4jQueryError):
                read_record(self.config, 'r')

    def test_wrong_record_or_version_never_falls_back(self):
        for row in [self.row | {'record_id': 'other'}, self.row | {'normalization': {}}]:
            with self.read(json.dumps(row).encode()), self.assertLogs('app.neo4j.records', logging.ERROR):
                with self.assertRaises(Neo4jQueryError):
                    read_record(self.config, 'r')

    def test_reader_timeout_and_output_budget(self):
        with self.assertRaises(Neo4jQueryError):
            _run([sys.executable, '-c', 'import time; time.sleep(2)'], 0.1, 4096)
        with self.assertRaises(Neo4jQueryError):
            _run([sys.executable, '-c', 'print("x" * 10000)'], 2, 1024)

    def test_model_credentials_are_not_forwarded_to_reader(self):
        with patch.dict('os.environ', {'SECRET_KEY': 'synthetic', 'DEEPSEEK_API_KEY': 'synthetic'}):
            result = _run([sys.executable, '-c',
                           'import os,json; print(json.dumps([k for k in ("SECRET_KEY","DEEPSEEK_API_KEY") if k in os.environ]))'],
                          2, 4096)
        self.assertEqual(json.loads(result), [])


class ToolEvidenceTests(unittest.TestCase):
    def test_connection_configuration_stays_in_backend(self):
        from app.agent import sandbox

        with patch.dict('os.environ', {'NEO4J_ENDPOINT': 'synthetic', 'NEO4J_POINTER_PATH': 'synthetic'}), \
             patch('app.agent.sandbox.get_settings', return_value=SimpleNamespace(sandbox_driver='local')), \
             patch('app.agent.sandbox.subprocess.Popen') as spawn:
            sandbox.spawn_runner('synthetic', Path('.'))
        self.assertNotIn('NEO4J_ENDPOINT', spawn.call_args.kwargs['env'])
        self.assertNotIn('NEO4J_POINTER_PATH', spawn.call_args.kwargs['env'])

    def test_snapshot_and_ambiguous_state_are_preserved(self):
        saved = []
        def cite(ctx, kind, ref, **kwargs):
            saved.append((kind, ref, kwargs))
            return 'E1'
        payload = response(matched_mentions=[{'raw_name': 'same-name', 'status': 'ambiguous',
                                               'effective_entity_id': None, 'record_id': 'r'}])
        config = Connection('http://graph.invalid', 'stable', 'quality')
        with patch('app.agent.neo4j_tools.Connection.configured', return_value=config), \
             patch('app.agent.neo4j_tools.GraphClient.search', return_value=payload):
            result = tool_specs(cite)['neo4j_search']['fn'](SimpleNamespace(), 'same-name')
        self.assertIn('[E1]', result)
        self.assertIn('ambiguous', result)
        self.assertEqual(saved[0][2]['extra']['snapshot'], payload)
        self.assertEqual(saved[0][2]['extra']['entity_release_id'], 'stable')
        self.assertLess(len(saved[0][1]), 200)


if __name__ == '__main__':
    unittest.main()
