"""A retained accepted release is readable without following global entity activation."""
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))


class PinnedEntityGuardTests(unittest.TestCase):
    def setUp(self):
        from release_tools.pinned_reader import accepted_entity
        self.guard=accepted_entity
        self.quality={'release_id':'quality_a','manifest_sha256':'1'*64}
        self.manifest={'release_id':'entity_a','schema':'entity_identity_extension_v1','base_quality_descriptor':self.quality}
        raw=json.dumps(self.manifest,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
        self.sha=hashlib.sha256(raw).hexdigest()
        self.pointer={'state':'accepted_effective_knowledge_graph','schema':'qualified_knowledge_graph_v4',
            'quality_extension':self.quality,'entity_extension':{'release_id':'entity_a','manifest_sha256':self.sha}}
        self.row={'state':'accepted','sha':self.sha,'quality':'quality_a'}

    def test_accepted_retained_version_needs_no_global_entity_pointer(self):
        descriptor,manifest=self.guard(self.pointer,self.manifest,lambda identity:[self.row])
        self.assertEqual(descriptor['release_id'],'entity_a')
        self.assertEqual(manifest['base_quality_descriptor'],self.quality)

    def test_trial_or_unaccepted_database_version_is_rejected(self):
        for state in ['trial','prepared','unknown']:
            with self.subTest(state=state),self.assertRaises(ValueError):
                self.guard(self.pointer,self.manifest,lambda identity:[{**self.row,'state':state}])
        self.pointer['entity_extension']['trial_id']='candidate_a'
        with self.assertRaises(ValueError):self.guard(self.pointer,self.manifest,lambda identity:[self.row])

    def test_database_signature_and_scientific_baseline_must_match(self):
        for row in [{**self.row,'sha':'0'*64},{**self.row,'quality':'quality_b'}]:
            with self.assertRaises(ValueError):self.guard(self.pointer,self.manifest,lambda identity:[row])

    def test_manifest_or_pointer_tampering_is_rejected(self):
        self.manifest['release_id']='entity_b'
        with self.assertRaises(ValueError):self.guard(self.pointer,self.manifest,lambda identity:[self.row])
