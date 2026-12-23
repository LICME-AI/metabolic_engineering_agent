"""Fresh-review regressions for identity, admission and cross-request boundaries."""
import importlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.knowledge.contracts import KnowledgeError,Query
from test_release_selection import manifest


class ReviewTests(unittest.TestCase):
    def test_metadata_reader_enforces_stream_size_before_full_buffering(self):
        import httpx
        from release_tools.probe import read_capabilities
        class Large(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'x'*4097
                raise AssertionError('oversized stream must stop immediately')
        with self.assertRaises(ValueError):
            read_capabilities('http://127.0.0.1:18001','x'*40,maximum=4096,
                transport=httpx.MockTransport(lambda request:httpx.Response(200,stream=Large())))

    def test_metadata_reader_has_a_total_time_limit(self):
        import asyncio,httpx
        from release_tools.probe import read_capabilities
        class Slow(httpx.AsyncByteStream):
            async def __aiter__(self):
                await asyncio.sleep(.1);yield b'{}'
        with self.assertRaises(TimeoutError):
            read_capabilities('http://127.0.0.1:18001','x'*40,timeout=.01,
                transport=httpx.MockTransport(lambda request:httpx.Response(200,stream=Slow())))

    def test_probe_rejects_another_worker_identity_even_with_identical_pins(self):
        from app.knowledge.releases.models import Worker
        from release_tools.probe import probe
        a=manifest('entity_a');values=a.model_dump(exclude={'release_id'});values['components']['reader_code']='f'*64;b=type(a).seal(**values)
        worker=Worker(url='http://127.0.0.1:18001',config_file='/private/worker.env')
        capabilities={'api_version':a.api_version,'pins':a.pins.model_dump(),'read_only':True,'release_id':b.release_id}
        with patch('release_tools.probe.validate_prepared',return_value={'KNOWLEDGE_API_TOKEN':'x'*40}), \
                patch('release_tools.probe.read_capabilities',return_value=capabilities,create=True),self.assertRaises(ValueError):
            probe(a,worker,token='x'*40)

    def test_null_and_wrong_id_details_do_not_pass_semantic_readback(self):
        from release_tools.probe import verify_readback
        for data in (None,{}, {'entity':{'entity_id':'wrong'}}):
            with self.assertRaises(ValueError):verify_readback(data,('entity','entity_id'),'known')
        verify_readback({'entity':{'entity_id':'known'}},('entity','entity_id'),'known')

    def test_one_matrix_request_keeps_one_release_for_both_records(self):
        from unittest.mock import MagicMock
        from app.routers import evidence
        from app.security import current_user
        from app.db import get_db
        from app.knowledge.releases.selection import bound_release
        a,b=manifest('entity_a'),manifest('entity_b');seen=[]
        db=MagicMock();db.scalars.return_value=[SimpleNamespace(id='item1',ref_id='record1',note='',snapshot={}),
            SimpleNamespace(id='item2',ref_id='record2',note='',snapshot={})]
        app=FastAPI();app.include_router(evidence.router)
        app.dependency_overrides[current_user]=lambda:SimpleNamespace(id='fixture')
        app.dependency_overrides[get_db]=lambda:db
        def record(*args):seen.append(bound_release().release_id);return {}
        with patch('app.config.get_settings',return_value=SimpleNamespace(knowledge_release_mode='registry')), \
                patch('app.knowledge.releases.selection.fetch_release',side_effect=[a,b]) as fetch, \
                patch('app.kb.service.get_record',side_effect=record):
            response=TestClient(app).get('/api/evidence/matrix')
        self.assertEqual(response.status_code,200);self.assertEqual(seen,[a.release_id,a.release_id]);fetch.assert_called_once()

    def test_versioned_evidence_matrix_replays_saved_values_when_gateway_is_offline(self):
        from unittest.mock import MagicMock
        from app.routers import evidence
        from app.security import current_user
        from app.db import get_db
        db=MagicMock();db.scalars.return_value=[SimpleNamespace(id='saved',ref_id='r1',note='',snapshot={
            '_knowledge_release_id':'kbr_'+'a'*64,'measurements':[{'parameter':'yield','value':0,'unit':'g/g'}],
            'conditions':{'temperature':0,'aerobic':False}})]
        app=FastAPI();app.include_router(evidence.router)
        app.dependency_overrides[current_user]=lambda:SimpleNamespace(id='fixture')
        app.dependency_overrides[get_db]=lambda:db
        with patch('app.knowledge.releases.selection.fetch_release',side_effect=AssertionError('offline')) as fetch:
            response=TestClient(app).get('/api/evidence/matrix')
        self.assertEqual(response.status_code,200);fetch.assert_not_called()
        row=response.json()['rows'][0]
        self.assertEqual(row['knowledge_release_id'],'kbr_'+'a'*64)
        self.assertIn('0 g/g',row['cells']['values']['value'])
        self.assertIn('aerobic=False',row['cells']['conditions']['value'])

    def test_saved_detail_and_report_are_owned_and_replay_without_online_knowledge(self):
        import datetime
        from unittest.mock import MagicMock
        from app.routers import evidence
        from app.security import current_user
        from app.db import get_db
        original='kbr_'+'a'*64
        item=SimpleNamespace(id='owned',user_id='fixture',kind='record',ref_id='r1',title='Frozen record',note='',project_id='',
            created_at=datetime.datetime.now(datetime.timezone.utc),snapshot={'record_id':'r1','_knowledge_release_id':original,
            'measurements':[{'parameter':'yield','value':0,'unit':'g/g'}]})
        other=SimpleNamespace(user_id='someone-else')
        db=MagicMock();db.get.side_effect=lambda model,identity:item if identity=='owned' else other;db.scalars.return_value=[item]
        app=FastAPI();app.include_router(evidence.router)
        app.dependency_overrides[current_user]=lambda:SimpleNamespace(id='fixture',username='fixture',display_name='')
        app.dependency_overrides[get_db]=lambda:db
        with patch('app.knowledge.releases.selection.fetch_release',side_effect=AssertionError('offline')) as fetch:
            client=TestClient(app);detail=client.get('/api/evidence/owned/snapshot')
            self.assertEqual(detail.status_code,200);self.assertEqual(detail.json()['snapshot']['_knowledge_release_id'],original)
            self.assertEqual(client.get('/api/evidence/foreign/snapshot').status_code,404)
            report=client.post('/api/evidence/report',json={'format':'md','save':False})
        self.assertEqual(report.status_code,200);self.assertIn('0 g/g',report.text);fetch.assert_not_called()

    def test_gateway_credential_mismatch_cannot_advance_generation(self):
        import os,tempfile
        from app.knowledge.releases.store import Registry
        from app.knowledge.releases.models import Worker
        from release_tools.artifacts import write_config
        from release_tools.probe import probe
        folder=Path(tempfile.mkdtemp(dir=os.environ['DATA_DIR']));registry=Registry(folder)
        config=folder/'auth.env';write_config(config,{'KNOWLEDGE_API_TOKEN':'a'*40});registry.bind_auth(config)
        a,b=manifest('entity_a'),manifest('entity_b');worker=Worker(url='http://127.0.0.1:18001',config_file='/private/worker.env')
        registry.stage(a,worker);registry.stage(b,worker)
        registry.activate(a.release_id,expected_generation=0,probe=lambda b,w:{'passed':True,'pins':b.pins.model_dump()})
        with patch('release_tools.probe.validate_prepared',return_value={'KNOWLEDGE_API_TOKEN':'b'*40}), \
                self.assertRaises(ValueError):
            registry.activate(b.release_id,expected_generation=1,probe=lambda b,w:probe(b,w,token=registry.gateway_token()))
        self.assertEqual(registry.active(),a);self.assertEqual(registry.state()['generation'],1)

    def test_changed_gateway_secret_is_detected_before_another_activation(self):
        import os,tempfile
        from app.knowledge.releases.store import Registry
        from release_tools.artifacts import write_config
        folder=Path(tempfile.mkdtemp(dir=os.environ['DATA_DIR']));registry=Registry(folder)
        config=folder/'auth.env';write_config(config,{'KNOWLEDGE_API_TOKEN':'a'*40});registry.bind_auth(config)
        config.write_text('KNOWLEDGE_API_TOKEN='+ 'b'*40+'\n')
        with self.assertRaises(ValueError):registry.gateway_token()

    def test_consumer_selection_does_not_require_the_linux_operator_store(self):
        from app.knowledge.releases import selection
        try:
            with patch.dict(sys.modules,{'app.knowledge.releases.store':None}):importlib.reload(selection)
        finally:importlib.reload(selection)

    def test_worker_capabilities_advertise_the_full_self_identity(self):
        from app.knowledge.api import create_app
        bundle=manifest('entity_a')
        service=SimpleNamespace(pins=bundle.pins,release_id=bundle.release_id)
        response=TestClient(create_app('x'*40,service)).get('/v1/capabilities',headers={'Authorization':'Bearer '+'x'*40})
        self.assertEqual(response.json().get('release_id'),bundle.release_id)

    def test_withdrawal_blocks_all_three_live_read_families_without_affecting_snapshots(self):
        from app.knowledge.service import KnowledgeService
        bundle=manifest('entity_a');service=KnowledgeService.__new__(KnowledgeService)
        service.pins=bundle.pins;service.current_pins=lambda:bundle.pins
        service.admission=SimpleNamespace(check=lambda:(_ for _ in ()).throw(KnowledgeError('withdrawn fixture')))
        with patch.object(service,'dispatch',return_value={}) as dispatch:
            for operation in ('graph.status','corpus.status','kb.overview'):
                with self.assertRaises(KnowledgeError):service.execute(Query(operation=operation,pins=bundle.pins))
        dispatch.assert_not_called()

    def test_evidence_matrix_and_workspace_routes_bind_a_request_release(self):
        from app.routers import evidence,workspace
        from app.knowledge.releases.selection import release_dependency
        def dependency_names(router):
            return {item.call.__name__ for route in router.routes for item in route.dependant.dependencies}
        self.assertIn(release_dependency.__name__,dependency_names(evidence.router))
        self.assertIn(release_dependency.__name__,dependency_names(workspace.router))

    def test_v2_dataset_read_does_not_fall_back_to_public_legacy_data(self):
        from contextlib import contextmanager
        from app.kb import dataset
        observed=[]
        @contextmanager
        def session(schema):
            observed.append(schema);yield schema
        def get_record(db,record_id):return {'record_id':record_id} if db=='public' else None
        routed=dataset.routed(get_record)
        with patch.object(dataset,'read_session',side_effect=session),patch('app.knowledge.client.remote_enabled',return_value=False):
            with dataset.use_dataset('demo_fixture'):
                self.assertIsNotNone(routed(None,'legacy'))
                observed.clear()
                with dataset.legacy_read_scope(False):self.assertIsNone(routed(None,'legacy'))
        self.assertEqual(observed,['demo_fixture'])
