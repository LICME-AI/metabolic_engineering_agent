"""Protocol contracts for real-provider routing; fixtures never call external APIs."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
from app.agent import llm
from app.agent import sandbox
from app.agent.endpoints import api_endpoint
from app import runtime

FIXTURE_KEY = 'unit-test-credential'


class EndpointTests(unittest.TestCase):
    def test_coding_root_version_and_trailing_slash(self):
        for base in ['https://api.kimi.com/coding', 'https://api.kimi.com/coding/',
                     'https://api.kimi.com/coding/v1', 'https://api.kimi.com/coding/v1/']:
            self.assertEqual(api_endpoint(base, 'messages'), 'https://api.kimi.com/coding/v1/messages')
            self.assertEqual(api_endpoint(base, 'chat/completions'), 'https://api.kimi.com/coding/v1/chat/completions')

    def test_legacy_deepseek_root_is_preserved(self):
        self.assertEqual(api_endpoint('https://api.deepseek.com/anthropic', 'messages'),
                         'https://api.deepseek.com/anthropic/v1/messages')
        self.assertEqual(api_endpoint('https://api.deepseek.com', 'chat/completions'),
                         'https://api.deepseek.com/v1/chat/completions')

    def test_ambiguous_or_secret_bearing_urls_are_rejected(self):
        for base in ['file:///tmp/model', 'https://user:secret@example.test',
                     'https://example.test?key=bad', 'https://example.test/#section']:
            with self.assertRaises(ValueError):
                api_endpoint(base, 'messages')


class ProviderContractTests(unittest.IsolatedAsyncioTestCase):
    def transport(self, handler):
        original = httpx.AsyncClient
        return patch.object(llm.httpx, 'AsyncClient', side_effect=lambda **kw:
                            original(transport=httpx.MockTransport(handler), **kw))

    async def test_native_protocol_preserves_tools_thinking_and_stream(self):
        payload = {'model': 'kimi-for-coding', 'messages': [{'role': 'assistant', 'content': [
            {'type': 'thinking', 'thinking': 'retained', 'signature': 'fixture'},
            {'type': 'tool_use', 'id': 't1', 'name': 'kb_search', 'input': {'q': 'yeast'}}]},
            {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': '[E1] evidence'}]}],
            'stream': True, 'max_tokens': 8192, 'thinking': {'type': 'enabled', 'budget_tokens': 1024}}
        response_bytes = llm.sse('content_block_delta', {'type': 'content_block_delta',
                                    'delta': {'type': 'text_delta', 'text': '结论 [E1]'}})
        def handler(request):
            self.assertEqual(str(request.url), 'https://api.kimi.com/coding/v1/messages')
            self.assertEqual(json.loads(request.content), payload)
            self.assertEqual(request.headers['x-api-key'], FIXTURE_KEY)
            self.assertEqual(request.headers['user-agent'], 'metabolic-agent/0.1')
            return httpx.Response(200, content=response_bytes, headers={'content-type': 'text/event-stream'})
        upstream = {'base_url': 'https://api.kimi.com/coding/v1', 'api_key': FIXTURE_KEY, 'api_format': 'anthropic'}
        with patch.object(llm, 'get_settings', return_value=SimpleNamespace(llm_mock=False)), self.transport(handler):
            result = b''.join([b async for b in llm.stream_messages(payload, upstream)])
        self.assertEqual(result, response_bytes)

    async def test_missing_key_fails_before_network(self):
        with patch.object(llm, 'get_settings', return_value=SimpleNamespace(llm_mock=False)), \
                patch.object(llm.httpx, 'AsyncClient') as client:
            with self.assertRaises(llm.UpstreamError):
                _ = [b async for b in llm.stream_messages({}, {'base_url': 'https://api.kimi.com/coding/v1',
                      'api_key': '', 'api_format': 'anthropic'})]
            client.assert_not_called()

    async def test_auth_error_is_not_retried_and_key_is_redacted(self):
        calls = []
        def handler(request):
            calls.append(request.url)
            return httpx.Response(401, text='Invalid key: ' + FIXTURE_KEY)
        with patch.object(llm, 'get_settings', return_value=SimpleNamespace(llm_mock=False)), self.transport(handler):
            with self.assertRaises(llm.UpstreamError) as error:
                _ = [b async for b in llm.stream_messages({}, {'base_url': 'https://api.kimi.com/coding/v1',
                      'api_key': FIXTURE_KEY, 'api_format': 'anthropic'})]
        self.assertEqual(len(calls), 1)
        self.assertNotIn(FIXTURE_KEY, str(error.exception))

    async def test_model_discovery_versioned_base(self):
        def handler(request):
            self.assertEqual(str(request.url), 'https://api.kimi.com/coding/v1/models')
            return httpx.Response(200, json={'data': [{'id': 'kimi-for-coding'}]})
        with self.transport(handler):
            models = await llm.list_models({'base_url': 'https://api.kimi.com/coding/v1', 'api_key': FIXTURE_KEY})
        self.assertEqual(models, ['kimi-for-coding'])

    async def test_model_discovery_stops_on_permission_or_quota_error(self):
        for status in [401, 403, 429]:
            calls = []
            def handler(request):
                calls.append(request.url)
                return httpx.Response(status, json={'error': 'fixture'})
            with self.transport(handler):
                with self.assertRaises(llm.UpstreamError):
                    await llm.list_models({'base_url': 'https://api.kimi.com/coding/v1', 'api_key': FIXTURE_KEY})
            self.assertEqual(len(calls), 1)

    async def test_mock_connection_tests_do_not_claim_real_success(self):
        from app.routers import admin, models
        for module, function, body in [(admin, admin.admin_test_provider, admin.ProviderIn()),
                                       (models, models.test_model, models.TestIn(model='kimi-for-coding'))]:
            patches = [patch.object(module, 'get_settings', return_value=SimpleNamespace(llm_mock=True)),
                       patch.object(module, 'get_provider', return_value={'base_url': 'https://fixture.test',
                            'api_key': FIXTURE_KEY, 'api_format': 'anthropic'})]
            with patches[0], patches[1], patch.object(module, 'get_cfg', return_value={'model': {'default': 'kimi-for-coding'}}):
                result = await function(body, SimpleNamespace(is_admin=True), None) if module is models else await function(body, None)
            self.assertFalse(result['ok'])
            self.assertTrue(result['mock'])


class ConfigurationTests(unittest.TestCase):
    def test_subscription_uses_zero_rmb_estimate(self):
        self.assertEqual(runtime.cost_of({'input': 100000, 'output': 8000, 'cache_read': 80000},
                         {'input': 0.0, 'output': 0.0, 'cache_read': 0.0}), 0)

    def test_real_provider_credentials_do_not_reach_agent_subprocess(self):
        import os
        credentials = {'LLM_API_KEY': FIXTURE_KEY, 'KIMI_API_KEY': FIXTURE_KEY,
                       'MOONSHOT_API_KEY': FIXTURE_KEY, 'DEEPSEEK_API_KEY': FIXTURE_KEY}
        with patch.dict(os.environ, credentials), \
                patch.object(sandbox, 'get_settings', return_value=SimpleNamespace(sandbox_driver='local')), \
                patch.object(sandbox.subprocess, 'Popen') as process:
            sandbox.spawn_runner('fixture-user', ROOT)
        environment = process.call_args.kwargs['env']
        for name in credentials:
            self.assertFalse(name in environment, name + ' must stay in backend')

    def test_generic_provider_configuration_has_priority_and_is_not_exposed(self):
        settings = SimpleNamespace(llm_base_url='https://api.kimi.com/coding/v1', llm_api_key=FIXTURE_KEY,
                                   deepseek_base_url='https://legacy.invalid', deepseek_api_key='', llm_api_format='anthropic')
        with patch.object(runtime, 'get_settings', return_value=settings), patch.object(runtime, '_provider_saved', return_value={}):
            provider = runtime.get_provider()
            view = runtime.provider_view()
        self.assertEqual(provider['base_url'], settings.llm_base_url)
        self.assertEqual(provider['api_key'], FIXTURE_KEY)
        self.assertTrue(view['key_set'])
        self.assertNotIn(FIXTURE_KEY, json.dumps(view))


if __name__ == '__main__':
    unittest.main()
