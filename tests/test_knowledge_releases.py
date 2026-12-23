"""Immutable release registration and controlled activation, using synthetic metadata."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from app.knowledge.contracts import Pins


class ReleaseStoreTests(unittest.TestCase):
    def setUp(self):
        parent = Path(os.environ.get('DATA_DIR', Path(__file__).resolve().parents[1] / 'outputs')) / 'release-tests'
        parent.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix='registry-', dir=parent))
        from app.knowledge.releases.models import Bundle, Worker
        from app.knowledge.releases.store import Registry
        self.Bundle, self.Worker = Bundle, Worker
        self.registry = Registry(self.root)

    def bundle(self, entity='entity_a', quality='quality_a', raw='a'):
        pins = Pins(entity_release=entity, quality_release=quality, corpus_version='corpus_a',
                    profile_fingerprint='1' * 64, demo_schema='demo_a')
        return self.Bundle.seal(pins=pins, source_release='source_a', papers=12, records=34,
            components={'raw_baseline': raw * 64, 'quality_manifest': '2' * 64,
                'entity_manifest': ('3' if entity == 'entity_a' else '4') * 64,
                'corpus_manifest': '5' * 64, 'pointer': '6' * 64,
                'reader_code': '7' * 64, 'browse_manifest': '8' * 64})

    def worker(self, port=18001):
        return self.Worker(url=f'http://127.0.0.1:{port}', config_file='/private/worker.env')

    @staticmethod
    def probe(bundle, worker):
        return {'passed': True, 'pins': bundle.pins.model_dump()}

    def activate(self, bundle, generation):
        self.registry.stage(bundle, self.worker(18001 + generation))
        return self.registry.activate(bundle.release_id, expected_generation=generation, probe=self.probe)

    def test_bundle_id_is_content_addressed(self):
        self.assertEqual(self.bundle().release_id, self.bundle().release_id)
        self.assertNotEqual(self.bundle().release_id, self.bundle('entity_b').release_id)

    def test_staged_release_is_not_public(self):
        a = self.bundle(); self.registry.stage(a, self.worker())
        with self.assertRaises(ValueError): self.registry.public(a.release_id)
        with self.assertRaises(ValueError): self.registry.active()

    def test_activation_retains_old_release_for_inflight_queries(self):
        a, b = self.bundle(), self.bundle('entity_b')
        self.activate(a, 0); self.activate(b, 1)
        self.assertEqual(self.registry.active().release_id, b.release_id)
        self.assertEqual(self.registry.public(a.release_id).release_id, a.release_id)
        self.assertEqual(self.registry.for_pins(a.pins).release_id, a.release_id)

    def test_legacy_identical_pins_remain_bound_to_the_first_published_reader(self):
        a=self.bundle();values=a.model_dump(exclude={'release_id'});values['components']['reader_code']='f'*64
        b=type(a).seal(**values)
        self.activate(a,0);self.activate(b,1)
        self.assertEqual(self.registry.for_pins(a.pins).release_id,a.release_id)
        self.assertEqual(self.registry.public(b.release_id).release_id,b.release_id)

    def test_rollback_rechecks_and_restores_previous_release(self):
        a, b = self.bundle(), self.bundle('entity_b')
        self.activate(a, 0); self.activate(b, 1)
        state = self.registry.activate(a.release_id, expected_generation=2, probe=self.probe, rollback=True)
        self.assertEqual(state['generation'], 3)
        self.assertEqual(self.registry.active().release_id, a.release_id)

    def test_stale_publisher_cannot_override_another_activation(self):
        a, b = self.bundle(), self.bundle('entity_b')
        self.activate(a, 0); self.registry.stage(b, self.worker(18002))
        with self.assertRaises(ValueError): self.registry.activate(b.release_id, expected_generation=0, probe=self.probe)
        self.assertEqual(self.registry.active().release_id, a.release_id)

    def test_two_concurrent_publishers_cannot_both_commit_the_same_generation(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        a,b=self.bundle(),self.bundle('entity_b')
        self.registry.stage(a,self.worker());self.registry.stage(b,self.worker(18002))
        barrier=Barrier(2)
        def publish(bundle):
            barrier.wait(timeout=3)
            try:
                self.registry.activate(bundle.release_id,expected_generation=0,probe=self.probe)
                return True
            except ValueError:return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(publish,[a,b]))
        self.assertEqual(results.count(True),1)
        self.assertEqual(self.registry.state()['generation'],1)

    def test_readonly_registry_open_does_not_create_a_missing_directory(self):
        from app.knowledge.releases.store import Registry
        absent=self.root/'absent'
        with self.assertRaises(FileNotFoundError):Registry(absent,create=False)
        self.assertFalse(absent.exists())

    def test_failed_probe_leaves_active_release_unchanged(self):
        a, b = self.bundle(), self.bundle('entity_b')
        self.activate(a, 0); self.registry.stage(b, self.worker(18002))
        with self.assertRaises(ValueError): self.registry.activate(b.release_id, expected_generation=1, probe=lambda *args: {'passed': False})
        self.assertEqual(self.registry.active().release_id, a.release_id)

    def test_wrong_worker_pins_cannot_be_activated(self):
        a, b = self.bundle(), self.bundle('entity_b')
        self.activate(a, 0); self.registry.stage(b, self.worker(18002))
        with self.assertRaises(ValueError):
            self.registry.activate(b.release_id, expected_generation=1, probe=lambda *args: {'passed': True, 'pins': a.pins.model_dump()})

    def test_entity_only_activation_rejects_scientific_baseline_changes(self):
        a, b = self.bundle(), self.bundle('entity_b', quality='quality_b')
        self.activate(a, 0); self.registry.stage(b, self.worker(18002))
        with self.assertRaises(ValueError): self.registry.activate(b.release_id, expected_generation=1, probe=self.probe)

    def test_entity_only_activation_rejects_changed_original_records(self):
        a, b = self.bundle(), self.bundle('entity_b', raw='b')
        self.activate(a, 0); self.registry.stage(b, self.worker(18002))
        with self.assertRaises(ValueError): self.registry.activate(b.release_id, expected_generation=1, probe=self.probe)

    def test_manifest_tampering_is_rejected(self):
        a = self.bundle(); self.registry.stage(a, self.worker())
        path = self.root / 'entries' / a.release_id / 'manifest.json'
        value = json.loads(path.read_text()); value['records'] += 1
        path.write_text(json.dumps(value))
        with self.assertRaises(ValueError): self.registry.load(a.release_id)

    def test_registered_manifest_is_not_overwritten(self):
        a = self.bundle(); self.registry.stage(a, self.worker())
        with self.assertRaises(FileExistsError): self.registry.stage(a, self.worker(18002))

    def test_valid_manifest_in_the_wrong_directory_is_rejected(self):
        a,b=self.bundle(),self.bundle('entity_b')
        self.activate(a,0);self.registry.stage(b,self.worker(18002))
        path=self.registry.entry(a.release_id)/'manifest.json'
        path.write_text(json.dumps(b.model_dump()))
        with self.assertRaises(ValueError):self.registry.load(a.release_id)
        with self.assertRaises(ValueError):self.registry.active()
        with self.assertRaises(ValueError):self.registry.public(a.release_id)

    def test_entity_update_rejects_changed_source_corpus_but_not_new_profile_fingerprint(self):
        a=self.bundle();self.activate(a,0)
        for field in ('corpus_manifest','corpus_version'):
            values=self.bundle('entity_b').model_dump(exclude={'release_id'})
            if field=='corpus_manifest':values['components'][field]='3'*64
            else:values['pins'][field]='different_corpus'
            b=type(a).seal(**values);self.registry.stage(b,self.worker(18002))
            with self.assertRaises(ValueError):self.registry.activate(b.release_id,expected_generation=1,probe=self.probe)
        self.assertEqual(self.registry.active(),a)

    def test_interrupted_staging_does_not_occupy_the_final_identity(self):
        from unittest.mock import patch
        from app.knowledge.releases import store
        a,b=self.bundle(),self.bundle('entity_b');self.activate(a,0)
        original=store.private_json
        def write(path,value,**kwargs):
            if path.name=='runtime.json':raise OSError('fixture interrupted stage')
            return original(path,value,**kwargs)
        with patch.object(store,'private_json',side_effect=write),self.assertRaises(OSError):self.registry.stage(b,self.worker(18002))
        self.assertEqual(self.registry.active(),a)
        self.registry.stage(b,self.worker(18002))
        self.assertEqual(self.registry.load(b.release_id),b)

    def test_public_manifest_contains_no_worker_configuration(self):
        a = self.bundle(); self.activate(a, 0)
        value = self.registry.public(a.release_id).model_dump()
        self.assertNotIn('url', value); self.assertNotIn('config_file', value)
        self.assertNotIn('/private/', json.dumps(value))

    def test_unknown_id_and_unpublished_rollback_are_rejected(self):
        a = self.bundle(); self.registry.stage(a, self.worker())
        with self.assertRaises(ValueError): self.registry.public('../other')
        with self.assertRaises(ValueError): self.registry.activate(a.release_id, expected_generation=0, probe=self.probe, rollback=True)

    def test_worker_urls_reject_remote_scope_and_control_characters(self):
        for url in ['http://example.test:8000', 'http://127.0.0.1:0', 'http://[::1%lo]:8000', 'http://127.0.0.1:8000\n']:
            with self.subTest(url=url), self.assertRaises(ValueError): self.Worker(url=url, config_file='/private/worker.env')
