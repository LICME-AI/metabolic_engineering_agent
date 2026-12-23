"""One run/request keeps its release even if the active release changes."""
import secrets
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from app.knowledge.contracts import API_VERSION, Pins, canonical, sha256, KnowledgeError
from app.knowledge.client import KnowledgeClient, expected_pins


def manifest(entity):
    from app.knowledge.releases.models import Bundle
    return Bundle.seal(source_release='source_a',papers=1,records=2,
        pins=Pins(entity_release=entity,quality_release='quality_a',corpus_version='corpus_a',
            profile_fingerprint='1'*64,demo_schema='demo_'+entity),
        components={key:'2'*64 for key in ['raw_baseline','quality_manifest','entity_manifest',
            'corpus_manifest','pointer','reader_code','browse_manifest']})


class ReleaseSelectionTests(unittest.TestCase):
    def setUp(self):
        self.a,self.b=manifest('entity_a'),manifest('entity_b')

    def test_scope_keeps_old_pins_and_new_scopes_see_new_activation(self):
        from app.knowledge.releases.selection import release_scope, selected_release
        settings=SimpleNamespace(knowledge_release_mode='registry')
        with patch('app.config.get_settings',return_value=settings), patch('app.knowledge.releases.selection.fetch_active',return_value=self.b):
            with release_scope(self.a):
                self.assertEqual(expected_pins().entity_release,'entity_a')
                self.assertEqual(selected_release().release_id,self.a.release_id)
            self.assertEqual(selected_release().release_id,self.b.release_id)

    def test_release_objects_cannot_be_mutated_in_place(self):
        with self.assertRaises(ValueError):self.a.pins.entity_release='other'
        with self.assertRaises(ValueError):self.a.components.entity_manifest='0'*64

    def test_pinned_mode_does_not_fetch_dynamic_metadata(self):
        from app.knowledge.releases.selection import selected_release
        with patch('app.config.get_settings',return_value=SimpleNamespace(knowledge_release_mode='pinned')), patch('app.knowledge.releases.selection.fetch_active') as fetch:
            self.assertIsNone(selected_release());fetch.assert_not_called()

    def test_versioned_transport_sends_and_checks_release_identity(self):
        calls=[]
        def handler(request):
            body=__import__('json').loads(request.content);calls.append(body)
            data={'answer':'fixture'}
            return httpx.Response(200,content=canonical({'api_version':API_VERSION,'operation':body['operation'],
                'pins':body['pins'],'requested_schema':body.get('kb_schema'),'data':data,'sha256':sha256(data),
                'release_id':self.a.release_id}))
        client=KnowledgeClient('http://127.0.0.1:18001',secrets.token_urlsafe(40),self.a.pins,
            transport=httpx.MockTransport(handler),release_id=self.a.release_id)
        self.assertEqual(client.query('graph.status'),{'answer':'fixture'})
        self.assertEqual(calls[0]['release_id'],self.a.release_id)

    def test_wrong_release_response_is_rejected(self):
        def handler(request):
            data={'answer':'fixture'}
            return httpx.Response(200,content=canonical({'api_version':API_VERSION,'operation':'graph.status',
                'pins':self.a.pins.model_dump(),'requested_schema':None,'data':data,'sha256':sha256(data),'release_id':self.b.release_id}))
        client=KnowledgeClient('http://127.0.0.1:18001',secrets.token_urlsafe(40),self.a.pins,
            transport=httpx.MockTransport(handler),release_id=self.a.release_id)
        with self.assertRaises(KnowledgeError):client.query('graph.status')

    def test_mcp_callbacks_use_the_run_release_not_new_active(self):
        from app.agent.mcp import _handle
        from app.knowledge.releases.selection import bound_release
        ctx=SimpleNamespace(knowledge_release=self.a)
        observed=[]
        def invoke(*args):
            observed.append(bound_release());return 'ok',False
        with patch('app.agent.mcp.call_tool',side_effect=invoke):
            _handle(ctx,{'id':1,'method':'tools/call','params':{'name':'kb_overview'}})
        self.assertEqual(observed,[self.a])
        self.assertIsNone(bound_release())

    def test_snapshot_saves_release_and_replays_without_active_lookup(self):
        from app.knowledge.releases.selection import release_scope
        from app.knowledge.snapshots import freeze_citation,replay_citation
        with release_scope(self.a):
            extra=freeze_citation('record','quote','title','paper','record',{})
        with patch('app.knowledge.releases.selection.fetch_active',side_effect=AssertionError('must remain offline')):
            detail=replay_citation({},extra)
        self.assertEqual(detail['knowledge_release_id'],self.a.release_id)

    def test_citation_identity_is_versioned_but_material_is_unchanged(self):
        from app.knowledge.releases.selection import release_scope,citation_identity
        with release_scope(self.a):a=citation_identity('record','record-1',{})
        with release_scope(self.b):b=citation_identity('record','record-1',{})
        self.assertNotEqual(a[0],b[0]);self.assertLess(len(a[0]),180)
        self.assertEqual(a[1]['original_ref_id'],'record-1')
        with release_scope(self.a):self.assertEqual(citation_identity('material','file-1',{}),('file-1',{}))

    def test_async_dependency_binds_sync_route_and_allows_explicit_retained_version(self):
        from fastapi import Depends,FastAPI
        from fastapi.testclient import TestClient
        from app.knowledge.releases.selection import release_dependency,bound_release
        app=FastAPI()
        @app.get('/fixture',dependencies=[Depends(release_dependency)])
        def fixture():return {'release':bound_release().release_id,'entity':expected_pins().entity_release}
        with patch('app.config.get_settings',return_value=SimpleNamespace(knowledge_release_mode='registry')), \
                patch('app.knowledge.releases.selection.fetch_release',return_value=self.a) as fetch:
            response=TestClient(app).get('/fixture',headers={'X-Knowledge-Release':self.a.release_id})
        self.assertEqual(response.json(),{'release':self.a.release_id,'entity':'entity_a'})
        self.assertEqual(response.headers['X-Knowledge-Release'],self.a.release_id)
        fetch.assert_called_once_with(self.a.release_id)

    def test_failed_release_selection_returns_503_without_private_diagnostics(self):
        from fastapi import Depends,FastAPI
        from fastapi.testclient import TestClient
        from app.knowledge.releases.selection import release_dependency
        app=FastAPI()
        @app.get('/fixture',dependencies=[Depends(release_dependency)])
        def fixture():return {'unexpected':True}
        with patch('app.config.get_settings',return_value=SimpleNamespace(knowledge_release_mode='registry')), \
                patch('app.knowledge.releases.selection.fetch_release',side_effect=KnowledgeError('sensitive-fixture')):
            response=TestClient(app).get('/fixture')
        self.assertEqual(response.status_code,503);self.assertNotIn('sensitive-fixture',response.text)
