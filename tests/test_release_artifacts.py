"""Reject incoherent publication artifacts before any live switch."""
import copy
import os
from pathlib import Path
import sys
import tempfile
import unittest
import json
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from release_tools.artifacts import file_hash,freeze_code,validate_pair


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.pointer={'schema':'qualified_knowledge_graph_v4','state':'accepted_effective_knowledge_graph',
            'quality_extension':{'release_id':'quality_a'},'papers':10,'records':20}
        self.entity={'release_id':'entity_b','base_quality_descriptor':{'release_id':'quality_a'}}
        self.quality={'release_id':'quality_a','papers':10,'records':20}
        self.profile={'pins':{'quality_release':'quality_a','entity_release':'entity_a'}}
        self.browse={'versions':{'entity_release':'entity_b','quality_release':'quality_a'}}

    def test_new_entity_layer_can_reuse_the_same_corpus_baseline(self):
        validate_pair(self.pointer,self.entity,self.quality,self.profile,self.browse)

    def test_old_browse_view_cannot_be_relabelled_as_a_new_entity_layer(self):
        self.browse['versions']['entity_release']='entity_a'
        with self.assertRaises(ValueError):validate_pair(self.pointer,self.entity,self.quality,self.profile,self.browse)

    def test_changed_scientific_baseline_is_not_an_entity_only_update(self):
        self.profile['pins']['quality_release']='other'
        with self.assertRaises(ValueError):validate_pair(self.pointer,self.entity,self.quality,self.profile,self.browse)

    def test_counts_and_unaccepted_pointer_are_rejected(self):
        for key,value in [('records',21),('state','candidate')]:
            pointer=copy.deepcopy(self.pointer);pointer[key]=value
            with self.assertRaises(ValueError):validate_pair(pointer,self.entity,self.quality,self.profile,self.browse)

    def test_code_freeze_excludes_env_data_and_user_files_and_detects_later_changes(self):
        folder=Path(tempfile.mkdtemp(dir=os.environ['DATA_DIR']))
        source=folder/'source';app=source/'metabolic-agent/backend/app';app.mkdir(parents=True)
        (app/'fixture.py').write_text('x=1\n');(app/'.env').write_text('fixture=do-not-copy')
        (source/'scripts').mkdir();(source/'data').mkdir();(source/'data/private.txt').write_text('fixture')
        hashes=freeze_code(source,folder/'frozen')
        self.assertEqual(set(hashes),{'metabolic-agent/backend/app/fixture.py'})
        frozen=folder/'frozen/metabolic-agent/backend/app/fixture.py'
        (app/'fixture.py').write_text('x=2\n')
        self.assertEqual(file_hash(frozen),hashes['metabolic-agent/backend/app/fixture.py'])
        self.assertFalse((folder/'frozen/data').exists())


class ReconstructedSealTests(unittest.TestCase):
    def setUp(self):
        from app.knowledge.contracts import sha256
        from app.knowledge.releases.models import Worker
        from app.knowledge.releases.store import private_json
        from release_tools.artifacts import write_config,reconstruct
        self.folder=Path(tempfile.mkdtemp(dir=os.environ['DATA_DIR']))
        f=self.folder
        def write(name,value):
            path=f/name;private_json(path,value);return path
        self.baseline=f/'baseline.sqlite';self.baseline.write_bytes(b'fixture original records')
        corpus=write('corpus.json',{'fixture':'corpus'})
        config=write('quality-config.json',{'input_release':'corpus_a'})
        upstream=f/'upstream';upstream.mkdir();(upstream/'frozen.py').write_text('x=1\n')
        quality={'schema':'kg_quality_v2','release_id':'quality_a','papers':1,'records':2}
        qpath=write('quality-manifest.json',quality)
        qdescriptor={'release_id':'quality_a','manifest_path':str(qpath),'manifest_sha256':sha256(quality)}
        entity={'schema':'entity_identity_extension_v1','release_id':'entity_a','base_quality_descriptor':qdescriptor,
            'code_sha256':{'frozen.py':file_hash(upstream/'frozen.py')}}
        epath=write('entity-manifest.json',entity)
        pointer={'schema':'qualified_knowledge_graph_v4','state':'accepted_effective_knowledge_graph',
            'release_id':'source_a','papers':1,'records':2,'quality_extension':qdescriptor,
            'entity_extension':{'release_id':'entity_a','manifest_path':str(epath),'manifest_sha256':sha256(entity),'skill_dir':str(upstream)}}
        ppath=write('pointer.json',pointer)
        profile={'schema':'metabolic_corpus_profile_v1','pins':{'entity_release':'entity_a','quality_release':'quality_a',
            'pointer':str(ppath),'pointer_sha256':file_hash(ppath),'quality_baseline':str(self.baseline),
            'quality_config':str(config),'quality_config_sha256':file_hash(config)},
            'corpus':{'version':'corpus_a','manifest':str(corpus),'manifest_sha256':file_hash(corpus)}}
        profile_path=write('profile.json',profile)
        code=f/'code';(code/'scripts').mkdir(parents=True)
        (code/'scripts/query_pinned_graph.py').write_text('pass\n')
        (code/'metabolic-agent/backend/app').mkdir(parents=True)
        (code/'metabolic-agent/backend/app/fixture.py').write_text('pass\n')
        self.config={'CORPUS_PROFILE':str(profile_path),'CORPUS_POINTER_SNAPSHOT':str(ppath),
            'NEO4J_POINTER_PATH':str(ppath),'NEO4J_PINNED_RELEASE':'true','NEO4J_ENTITY_RELEASE':'entity_a',
            'NEO4J_QUALITY_RELEASE':'quality_a','NEO4J_QUERY_SCRIPT':str(code/'scripts/query_pinned_graph.py'),
            'NEO4J_QUERY_PYTHON':sys.executable,'DEMO_KB_SCHEMA':'demo_a',
            'KNOWLEDGE_BUNDLE_MANIFEST':str(f/'manifest.json'),'KNOWLEDGE_API_TOKEN':'x'*40}
        write_config(f/'worker.env',self.config)
        self.browse={'versions':{'entity_release':'entity_a','quality_release':'quality_a'}}
        self.bundle,artifacts=reconstruct(f,self.config,self.browse)
        self.worker=Worker(url='http://127.0.0.1:18001',config_file=str(f/'worker.env'))
        write('manifest.json',self.bundle.model_dump());write('runtime.json',self.worker.model_dump())
        write('prepared.json',{'artifacts':artifacts,'code_root':str(code),'pointer':str(ppath)})

    def validate(self):
        from release_tools.artifacts import validate_prepared
        with patch('release_tools.artifacts.browse_manifest',return_value=self.browse):
            return validate_prepared(self.folder,self.bundle,self.worker)

    def test_complete_reconstructed_inputs_pass(self):self.validate()

    def test_omitting_a_required_file_does_not_disable_its_check(self):
        path=self.folder/'prepared.json';value=json.loads(path.read_bytes());value['artifacts'].pop(str(self.baseline))
        path.write_text(json.dumps(value))
        with self.assertRaises(ValueError):self.validate()

    def test_new_python_file_in_frozen_code_is_detected(self):
        (self.folder/'code/scripts/extra.py').write_text('pass\n')
        with self.assertRaises(ValueError):self.validate()

    def test_valid_manifest_with_a_wrong_public_component_is_rejected(self):
        values=self.bundle.model_dump(exclude={'release_id'});values['components']['raw_baseline']='f'*64
        self.bundle=type(self.bundle).seal(**values)
        (self.folder/'manifest.json').write_text(json.dumps(self.bundle.model_dump()))
        with self.assertRaises(ValueError):self.validate()

    def test_profile_pin_mismatch_is_rejected(self):
        path=self.folder/'profile.json';value=json.loads(path.read_bytes());value['pins']['entity_release']='other'
        path.write_text(json.dumps(value))
        with self.assertRaises(ValueError):self.validate()
