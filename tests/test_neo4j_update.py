"""Operator release switching against synthetic publications and fake app control."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))

from app.neo4j.client import Neo4jQueryError
from app.neo4j.operator_config import rewrite, update_lock
from app.neo4j.operator_update import switch
from app.neo4j.publication import discover, fingerprint, probe


class FakeApplication:
    def __init__(self, running=True, active=0, versions=None, failures=0):
        self.is_running, self.active, self.versions, self.failures = running, active, versions, failures
        self.reloads = []

    def running(self):
        return self.is_running

    def health(self):
        return {'ok': True, 'active_runs': self.active, 'neo4j': self.versions}

    def reload(self, versions):
        self.reloads.append(versions)
        self.versions = versions
        if self.failures:
            self.failures -= 1
            raise RuntimeError('synthetic reload failure')


class UpdateTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / 'outputs/test-neo4j-update'
        parent.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(dir=parent))
        self.pointer = self.folder / 'current.json'
        self.entity_file, self.quality_file = self.folder / 'entity.json', self.folder / 'science.json'
        self.runtime_file = self.folder / 'runtime.json'
        self.quality = {'schema': 'kg_quality_v2', 'release_id': 'quality', 'records': 3, 'papers': 2}
        self.quality_desc = {'release_id': 'quality', 'manifest_path': str(self.quality_file),
                             'manifest_sha256': fingerprint(self.quality)}
        self.entity = {'schema': 'entity_identity_extension_v1', 'release_id': 'new',
                       'base_quality_descriptor': self.quality_desc, 'counts': {'mentions': 5}}
        self.entity_desc = {'release_id': 'new', 'manifest_path': str(self.entity_file),
                            'manifest_sha256': fingerprint(self.entity), 'config_path': str(self.runtime_file)}
        self.publication = {'state': 'accepted_effective_knowledge_graph', 'schema': 'qualified_knowledge_graph_v4',
                            'entity_extension': self.entity_desc, 'quality_extension': self.quality_desc}
        self.runtime = {'python_env': sys.prefix, 'current_pointer': str(self.pointer),
                        'service': {'host': '127.0.0.1', 'port': 12345}}
        self.persist()
        self.config = self.folder / 'server.env'
        self.values = {'DATA_DIR': str(self.folder / 'data'), 'PUBLIC_BASE_URL': 'http://127.0.0.1:1',
                       'SECRET_KEY': 'synthetic-original-secret', 'CUSTOM_SETTING': 'keep me',
                       'NEO4J_ENABLED': 'true', 'NEO4J_POINTER_PATH': str(self.pointer),
                       'NEO4J_QUERY_SCRIPT': str(Path(__file__).resolve()),
                       'NEO4J_QUERY_PYTHON': sys.executable, 'NEO4J_ENDPOINT': 'http://127.0.0.1:9999',
                       'NEO4J_ENTITY_RELEASE': 'old', 'NEO4J_QUALITY_RELEASE': 'quality'}
        self.config.write_text(''.join(k + '=' + json.dumps(v) + '\n' for k, v in self.values.items()))
        self.config.chmod(0o600)
        self.before = self.config.read_bytes()
        self.old = {'entity_release_id': 'old', 'quality_release_id': 'quality'}
        self.new = {'entity_release_id': 'new', 'quality_release_id': 'quality'}

    def persist(self):
        for path, value in [(self.pointer, self.publication), (self.entity_file, self.entity),
                            (self.quality_file, self.quality), (self.runtime_file, self.runtime)]:
            path.write_text(json.dumps(value))

    def validate(self, target, query):
        self.assertEqual(query, 'glucose')
        target.assert_current()
        return {'fixture': 'passed'}

    def execute(self, app=None, **kwargs):
        return switch(self.config, ROOT, application=app or FakeApplication(versions=self.old),
                      validator=kwargs.pop('validator', self.validate), **kwargs)

    def test_signed_compatible_publication(self):
        target = discover(self.values)
        self.assertEqual(target.versions, self.new)
        self.assertEqual(target.connection.endpoint, 'http://127.0.0.1:12345')

    def test_changed_manifest_rejected(self):
        self.entity_file.write_text('{"schema":"tampered"}')
        with self.assertRaises(Neo4jQueryError):
            self.execute()
        self.assertEqual(self.config.read_bytes(), self.before)

    def test_unpublished_pointer_rejected(self):
        self.publication['state'] = 'staged_decision'
        self.persist()
        with self.assertRaises(Neo4jQueryError):
            self.execute()

    def test_trial_descriptor_rejected(self):
        self.entity_desc['trial_id'] = 'synthetic-trial'
        self.persist()
        with self.assertRaises(Neo4jQueryError):
            self.execute()

    def test_incompatible_pair_rejected(self):
        self.entity['base_quality_descriptor'] = self.quality_desc | {'release_id': 'other'}
        self.entity_desc['manifest_sha256'] = fingerprint(self.entity)
        self.persist()
        with self.assertRaises(Neo4jQueryError):
            self.execute()

    def test_unknown_schema_rejected(self):
        self.entity['schema'] = 'unapproved-next-schema'
        self.entity_desc['manifest_sha256'] = fingerprint(self.entity)
        self.persist()
        with self.assertRaises(Neo4jQueryError):
            self.execute()

    def test_pointer_changes_after_discovery(self):
        target = discover(self.values)
        self.pointer.write_text('{}')
        with self.assertRaises(Neo4jQueryError):
            target.assert_current()

    def test_upgrade_preserves_secrets_and_backup(self):
        app = FakeApplication(versions=self.old)
        result = self.execute(app)
        values = dotenv_values(self.config)
        self.assertEqual(result['status'], 'updated')
        self.assertEqual(values['NEO4J_ENTITY_RELEASE'], 'new')
        for key in ['SECRET_KEY', 'CUSTOM_SETTING']:
            self.assertEqual(values[key], self.values[key])
        saved = Path(result['backup_path'])
        self.assertEqual(saved.read_bytes(), self.before)
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertEqual(app.reloads, [self.new])

    def test_repeat_is_noop(self):
        app = FakeApplication(versions=self.old)
        self.execute(app)
        content, modified = self.config.read_bytes(), self.config.stat().st_mtime_ns
        result = self.execute(app)
        self.assertEqual(result['status'], 'up_to_date')
        self.assertEqual(self.config.read_bytes(), content)
        self.assertEqual(self.config.stat().st_mtime_ns, modified)
        self.assertEqual(len(app.reloads), 1)

    def test_check_does_not_apply(self):
        app = FakeApplication(versions=self.old)
        result = self.execute(app, check_only=True)
        self.assertEqual(result['status'], 'checked')
        self.assertEqual(self.config.read_bytes(), self.before)
        self.assertEqual(app.reloads, [])

    def test_active_run_blocks_switch(self):
        app = FakeApplication(active=1, versions=self.old)
        with self.assertRaises(RuntimeError):
            self.execute(app)
        self.assertEqual(self.config.read_bytes(), self.before)
        self.assertEqual(app.reloads, [])

    def test_probe_failure_never_changes_config(self):
        def fail(*args):
            raise RuntimeError('synthetic failed preflight')
        with self.assertRaises(RuntimeError):
            self.execute(validator=fail)
        self.assertEqual(self.config.read_bytes(), self.before)

    def test_external_config_edit_not_overwritten(self):
        def edit(*args):
            self.config.write_bytes(self.before + b'EXTERNAL_EDIT=keep\n')
            return {}
        with self.assertRaises(RuntimeError):
            self.execute(validator=edit)
        self.assertIn(b'EXTERNAL_EDIT=keep', self.config.read_bytes())

    def test_failed_reload_restores_old_configuration(self):
        app = FakeApplication(versions=self.old, failures=1)
        with self.assertLogs('app.neo4j.operator_update', logging.ERROR):
            with self.assertRaisesRegex(RuntimeError, '配置恢复=True，应用恢复=True'):
                self.execute(app)
        self.assertEqual(self.config.read_bytes(), self.before)
        self.assertEqual(app.reloads, [self.new, self.old])

    def test_recovery_failure_is_explicit(self):
        app = FakeApplication(versions=self.old, failures=2)
        with self.assertLogs('app.neo4j.operator_update', logging.ERROR):
            with self.assertRaisesRegex(RuntimeError, '应用恢复=False'):
                self.execute(app)
        self.assertEqual(self.config.read_bytes(), self.before)

    def test_post_reload_probe_failure_restores_old_release(self):
        app = FakeApplication(versions=self.old)
        calls = []
        def validate(target, query):
            calls.append(query)
            if len(calls) == 2:
                raise RuntimeError('synthetic post-reload data failure')
            return {}
        with self.assertLogs('app.neo4j.operator_update', logging.ERROR):
            with self.assertRaisesRegex(RuntimeError, '配置恢复=True，应用恢复=True'):
                self.execute(app, validator=validate)
        self.assertEqual(self.config.read_bytes(), self.before)
        self.assertEqual(app.reloads, [self.new, self.old])

    def test_stopped_service_is_not_started(self):
        app = FakeApplication(running=False)
        result = self.execute(app)
        self.assertEqual(result['status'], 'configured_service_stopped')
        self.assertEqual(app.reloads, [])

    def test_current_config_but_old_runtime_reloads(self):
        app = FakeApplication(versions=self.old)
        self.execute(app)
        before = self.config.read_bytes()
        app.versions = None
        result = self.execute(app)
        self.assertEqual(result['status'], 'reloaded')
        self.assertFalse(result['configuration_modified'])
        self.assertEqual(self.config.read_bytes(), before)

    def test_duplicate_connection_key_is_not_silently_shadowed(self):
        with self.assertRaises(ValueError):
            rewrite(b'NEO4J_ENTITY_RELEASE=a\nNEO4J_ENTITY_RELEASE=b\n', {'NEO4J_ENTITY_RELEASE': 'new'})

    def test_concurrent_operator_is_blocked(self):
        with update_lock(Path(self.values['DATA_DIR'])):
            with self.assertRaises(BlockingIOError):
                self.execute()

    def test_failed_record_preflight_is_not_accepted(self):
        target = discover(self.values)
        with patch('app.neo4j.publication.GraphClient') as client, \
             patch('app.neo4j.publication.read_record', return_value={'state': 'not_found'}):
            client.return_value.search.return_value = {'matched_mentions': [{'record_id': 'r'}]}
            with self.assertRaises(Neo4jQueryError):
                probe(target, 'glucose')


if __name__ == '__main__':
    unittest.main()
