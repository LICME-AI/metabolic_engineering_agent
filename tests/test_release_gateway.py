"""Version routing remains stable when production activation moves forward."""
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest

from fastapi.testclient import TestClient
import httpx

from app.knowledge.contracts import API_VERSION, Pins, canonical, sha256


class ReleaseGatewayTests(unittest.TestCase):
    def setUp(self):
        from app.knowledge.releases.models import Bundle, Worker
        from app.knowledge.releases.store import Registry
        from app.knowledge.releases.gateway import create_gateway
        folder = Path(os.environ['DATA_DIR']) / 'gateway-tests'; folder.mkdir(parents=True, exist_ok=True)
        self.registry = Registry(Path(tempfile.mkdtemp(dir=folder)))
        self.token = secrets.token_urlsafe(40)
        self.a = Bundle.seal(source_release='source_a', papers=1, records=2,
            pins=Pins(entity_release='entity_a', quality_release='quality_a', corpus_version='corpus_a',
                profile_fingerprint='1'*64, demo_schema='demo_a'),
            components={key:'2'*64 for key in ['raw_baseline','quality_manifest','entity_manifest',
                'corpus_manifest','pointer','reader_code','browse_manifest']})
        values = self.a.model_dump(exclude={'release_id'}); values['pins']['entity_release'] = 'entity_b'
        values['components']['entity_manifest'] = '3'*64
        self.b = Bundle.seal(**values)
        self.calls = []; self.bad_hash = False; self.redirect = False; self.wrong_identity=False
        def handler(request):
            self.calls.append(request)
            if self.redirect: return httpx.Response(302, headers={'Location':'http://example.test/'})
            query = json.loads(request.content)
            data = {'worker_port':request.url.port}
            response = {'api_version':API_VERSION,'operation':query['operation'],'pins':query['pins'],
                'requested_schema':query.get('kb_schema'),'data':data,'sha256':'0'*64 if self.bad_hash else sha256(data),
                'release_id':self.b.release_id if self.wrong_identity else (self.a.release_id if request.url.port==18001 else self.b.release_id)}
            return httpx.Response(200,content=canonical(response),headers={'Content-Type':'application/json'})
        for bundle, port in [(self.a,18001),(self.b,18002)]:
            self.registry.stage(bundle,Worker(url=f'http://127.0.0.1:{port}',config_file='/private/worker.env'))
        self.registry.activate(self.a.release_id,expected_generation=0,probe=lambda b,w:{'passed':True,'pins':b.pins.model_dump()})
        self.client = TestClient(create_gateway(self.registry,self.token,transport=httpx.MockTransport(handler)))
        self.headers = {'Authorization':'Bearer '+self.token}

    def query(self, bundle, version=2):
        body = {'operation':'graph.status','arguments':{},'pins':bundle.pins.model_dump()}
        if version==2: body['release_id']=bundle.release_id
        return self.client.post('/v2/query' if version==2 else '/v1/query',json=body,headers=self.headers)

    def activate_b(self):
        self.registry.activate(self.b.release_id,expected_generation=1,probe=lambda b,w:{'passed':True,'pins':b.pins.model_dump()})

    def test_anonymous_metadata_and_queries_are_rejected(self):
        self.assertEqual(self.client.get('/v2/releases/active').status_code,401)
        self.assertEqual(self.client.post('/v2/query',json={}).status_code,401)

    def test_active_metadata_has_no_private_worker_fields(self):
        response = self.client.get('/v2/releases/active',headers=self.headers)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['release_id'],self.a.release_id)
        self.assertNotIn('/private/',response.text)
        self.assertNotIn('127.0.0.1',response.text)

    def test_legacy_requests_keep_their_pins_after_activation(self):
        self.activate_b()
        response = self.query(self.a,version=1)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['data']['worker_port'],18001)
        self.assertEqual(response.json()['pins'],self.a.pins.model_dump())

    def test_inflight_version_and_new_version_use_different_workers(self):
        self.activate_b()
        self.assertEqual(self.query(self.a).json()['data']['worker_port'],18001)
        response = self.query(self.b)
        self.assertEqual(response.json()['data']['worker_port'],18002)
        self.assertEqual(response.json()['release_id'],self.b.release_id)

    def test_actual_inflight_request_finishes_on_old_worker_during_activation(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app.knowledge.releases.gateway import create_gateway
        entered,finish=Event(),Event()
        def handler(request):
            if request.url.port==18001:
                entered.set()
                if not finish.wait(3):raise TimeoutError('fixture did not release the old request')
            query=json.loads(request.content);data={'worker_port':request.url.port}
            return httpx.Response(200,content=canonical({'api_version':API_VERSION,'operation':query['operation'],
                'pins':query['pins'],'requested_schema':query.get('kb_schema'),'data':data,'sha256':sha256(data),
                'release_id':self.a.release_id if request.url.port==18001 else self.b.release_id}))
        self.client=TestClient(create_gateway(self.registry,self.token,transport=httpx.MockTransport(handler)))
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.query,self.a)
            self.assertTrue(entered.wait(2))
            self.activate_b();finish.set();response=future.result(timeout=3)
        self.assertEqual(response.json()['data']['worker_port'],18001)
        self.assertEqual(self.query(self.b).json()['data']['worker_port'],18002)

    def test_worker_full_identity_is_not_replaced_by_the_gateway(self):
        self.wrong_identity=True
        self.assertEqual(self.query(self.a).status_code,502)

    def test_v2_requires_the_selected_view_and_requests_strict_reads(self):
        self.assertEqual(self.query(self.a).status_code,200)
        self.assertIs(json.loads(self.calls[-1].content).get('strict_view'),True)
        body={'release_id':self.a.release_id,'operation':'kb.get_record','arguments':{'record_id':'legacy'},
            'pins':self.a.pins.model_dump(),'kb_schema':'public'}
        self.assertEqual(self.client.post('/v2/query',json=body,headers=self.headers).status_code,409)

    def test_unpublished_candidate_cannot_be_queried(self):
        self.assertEqual(self.query(self.b).status_code,409)
        self.assertFalse(self.calls)

    def test_release_and_pin_mismatch_is_rejected_before_forwarding(self):
        body={'release_id':self.a.release_id,'operation':'graph.status','arguments':{},'pins':self.b.pins.model_dump()}
        response=self.client.post('/v2/query',json=body,headers=self.headers)
        self.assertEqual(response.status_code,409);self.assertFalse(self.calls)

    def test_hash_corruption_and_redirect_do_not_fall_back(self):
        self.bad_hash=True
        self.assertEqual(self.query(self.a).status_code,502)
        self.bad_hash=False;self.redirect=True
        self.assertEqual(self.query(self.a).status_code,502)
        self.assertTrue(all(r.url.port==18001 for r in self.calls))

    def test_gateway_has_no_remote_publish_endpoint(self):
        self.assertEqual(self.client.post('/v2/activate',json={},headers=self.headers).status_code,404)

    def test_oversized_requests_are_rejected(self):
        response=self.client.post('/v2/query',content=b'x'*17000,headers=self.headers)
        self.assertEqual(response.status_code,413)
