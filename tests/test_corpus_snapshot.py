"""A frozen pointer alias preserves profile identity without following upstream changes."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from app.corpus.scope import CorpusScope, CorpusError


class FrozenCorpusPointerTests(unittest.TestCase):
    def setUp(self):
        parent=Path(os.environ['DATA_DIR'])/'corpus-snapshot-tests';parent.mkdir(parents=True,exist_ok=True)
        self.root=Path(tempfile.mkdtemp(dir=parent))
        def write(name,value):
            p=self.root/name;p.write_text(json.dumps(value));p.chmod(0o600);return p
        self.original=write('upstream.json',{'entity_extension':{'release_id':'entity_a'},'quality_extension':{'release_id':'quality_a'}})
        self.snapshot=self.root/'frozen.json';self.snapshot.write_bytes(self.original.read_bytes());self.snapshot.chmod(0o600)
        quality=write('quality.json',{'input_release':'corpus_a'});manifest=write('manifest.json',{'papers':[]})
        baseline=write('baseline.fixture',{})
        sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
        self.profile=write('profile.json',{'schema':'metabolic_corpus_profile_v1','pins':{
            'pointer':str(self.original),'pointer_sha256':sha(self.original),'entity_release':'entity_a','quality_release':'quality_a',
            'quality_config':str(quality),'quality_config_sha256':sha(quality),'quality_baseline':str(baseline)},
            'corpus':{'version':'corpus_a','manifest':str(manifest),'manifest_sha256':sha(manifest)},
            'limits':{'max_source_bytes':1000,'max_output_chars':100,'max_output_lines':10}})

    def test_frozen_alias_survives_upstream_pointer_change(self):
        scope=CorpusScope(self.profile,pointer_snapshot=self.snapshot)
        self.original.write_text(json.dumps({'entity_extension':{'release_id':'entity_b'}}))
        scope.assert_current()
        self.assertEqual(scope.versions()['profile_fingerprint'],hashlib.sha256(self.profile.read_bytes()).hexdigest())

    def test_snapshot_still_rejects_changed_bytes(self):
        scope=CorpusScope(self.profile,pointer_snapshot=self.snapshot)
        self.snapshot.write_text('{}')
        with self.assertRaises(CorpusError):scope.assert_current()

    def test_legacy_scope_keeps_existing_pointer_guard(self):
        scope=CorpusScope(self.profile)
        self.original.write_text('{}')
        with self.assertRaises(CorpusError):scope.assert_current()
