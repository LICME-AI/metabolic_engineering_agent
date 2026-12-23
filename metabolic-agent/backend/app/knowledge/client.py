"""No redirects, environment proxies, unbounded replies or local fallback."""
from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import logging
from urllib.parse import urlsplit

import httpx

from .contracts import API_VERSION, MAX_REQUEST_BYTES, OPERATIONS, KnowledgeError, Pins, canonical, sha256

log = logging.getLogger(__name__)


def validate_endpoint(url):
    if not isinstance(url,str) or any(ord(c)<33 or ord(c)==127 for c in url):
        raise KnowledgeError('知识 API 地址包含无效字符。')
    parsed=urlsplit(url)
    if (parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username is not None or
            parsed.password is not None or '?' in url or '#' in url or parsed.path not in {'','/'}):
        raise KnowledgeError('知识 API 地址必须是独立服务的根地址。')
    if parsed.port==0:raise KnowledgeError('知识 API 端口无效。')
    if parsed.scheme=='http':
        try:
            address=ipaddress.ip_address(parsed.hostname)
            valid=address.is_loopback and getattr(address,'scope_id',None) is None
        except ValueError:valid=False
        if not valid:raise KnowledgeError('明文 HTTP 只允许回环地址；跨机必须经隧道或 HTTPS。')
    return url.rstrip('/')


def validate_token(token):
    if not isinstance(token,str) or len(token)<32 or not token.isascii() or any(c.isspace() for c in token):
        raise KnowledgeError('知识服务 token 至少为 32 个无空白 ASCII 字符。')
    return token


def remote_enabled() -> bool:
    from ..config import get_settings
    return bool(getattr(get_settings(), 'knowledge_api_url', '').strip())


def expected_pins() -> Pins:
    from .releases.selection import selected_release
    selection=selected_release()
    if selection is not None:return selection.pins
    from ..config import get_settings
    s = get_settings()
    return Pins(entity_release=s.neo4j_entity_release, quality_release=s.neo4j_quality_release,
                corpus_version=s.knowledge_corpus_version,
                profile_fingerprint=s.knowledge_profile_fingerprint, demo_schema=s.demo_kb_schema)


class KnowledgeClient:
    def __init__(self, url, token, pins: Pins, *, timeout=40, max_bytes=1048576, transport=None, release_id=None):
        url=validate_endpoint(url);token=validate_token(token)
        if not 0 < timeout <= 45 or not 4096 <= max_bytes <= 2097152:
            raise KnowledgeError('知识服务请求预算不合法。')
        self.url, self.token, self.pins = url.rstrip('/'), token, pins
        self.timeout, self.max_bytes, self.transport = timeout, max_bytes, transport
        self.release_id=release_id

    @classmethod
    def configured(cls):
        from ..config import get_settings
        s = get_settings()
        from .releases.selection import selected_release
        selection=selected_release()
        pins=selection.pins if selection is not None else expected_pins()
        return cls(s.knowledge_api_url, s.knowledge_api_token, pins,
                   timeout=s.knowledge_timeout_seconds, max_bytes=s.knowledge_max_response_bytes,
                   release_id=selection.release_id if selection is not None else None)

    def query(self, operation: str, arguments: dict | None = None, *, kb_schema=None):
        if operation not in OPERATIONS:
            raise KnowledgeError('不支持的知识服务操作。')
        args = OPERATIONS[operation].model_validate(arguments or {}).model_dump()
        request = {'operation': operation, 'arguments': args, 'pins': self.pins.model_dump(),
                   'kb_schema': kb_schema}
        if self.release_id is not None:request['release_id']=self.release_id
        body = canonical(request)
        if len(body) > MAX_REQUEST_BYTES:
            raise KnowledgeError('知识服务请求超过上限。')
        try:
            content = asyncio.run(self._fetch(body))
            value = json.loads(content)
            if (not isinstance(value, dict) or value.get('api_version') != API_VERSION
                    or value.get('operation') != operation or value.get('pins') != self.pins.model_dump()
                    or value.get('requested_schema') != kb_schema or 'data' not in value
                    or not isinstance(value.get('sha256'), str)
                    or (self.release_id is not None and value.get('release_id')!=self.release_id)
                    or not hmac.compare_digest(sha256(value['data']), value['sha256'])):
                raise KnowledgeError('知识服务响应不符合版本、请求或内容哈希契约。')
            return value['data']
        except (httpx.HTTPError, ValueError, TypeError, TimeoutError, KnowledgeError) as exc:
            from .releases.diagnostics import safe_traceback
            log.error('Remote knowledge query failed:\n%s', safe_traceback(exc))
            raise KnowledgeError('知识库暂时不可用，或固定版本校验失败；未使用其他数据替代。') from exc

    async def _fetch(self, body):
        # A wall-clock limit also cancels a peer that continually drips small blocks.
        async with asyncio.timeout(self.timeout):
            async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=min(5, self.timeout)),
                                         trust_env=False, follow_redirects=False, transport=self.transport) as client:
                async with client.stream('POST', self.url + ('/v2/query' if self.release_id is not None else '/v1/query'), content=body,
                                         headers={'Authorization': 'Bearer ' + self.token,
                                                  'Content-Type': 'application/json'}) as response:
                    if response.status_code != 200:
                        raise KnowledgeError('知识库暂时不可用，或鉴权、参数、固定版本不匹配。')
                    content = bytearray()
                    async for block in response.aiter_bytes():
                        content.extend(block)
                        if len(content) > self.max_bytes:
                            raise KnowledgeError('知识服务返回超过大小预算。')
                    return bytes(content)
