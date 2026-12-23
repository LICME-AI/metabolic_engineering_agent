"""Bounded HTTP queries; publication changes fail closed instead of switching data."""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from pathlib import Path
import traceback
import time
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)


class Neo4jQueryError(RuntimeError):
    """An unavailable or incompatible published graph cannot be used as evidence."""


@dataclass(frozen=True)
class Connection:
    endpoint: str
    entity_release: str
    quality_release: str
    timeout: float = 25
    max_bytes: int = 524288
    pointer: Path | None = None
    query_python: Path | None = None
    query_script: Path | None = None
    pinned: bool = False

    @classmethod
    def configured(cls) -> Connection:
        from ..config import get_settings

        s = get_settings()
        if not s.neo4j_enabled:
            raise Neo4jQueryError("外部 Neo4j 查询尚未启用。")
        from ..knowledge.releases.selection import selected_release
        selected=selected_release() if getattr(s,'knowledge_api_url','') else None
        entity=selected.pins.entity_release if selected is not None else s.neo4j_entity_release
        quality=selected.pins.quality_release if selected is not None else s.neo4j_quality_release
        result = cls((getattr(s, 'knowledge_api_url', '') or s.neo4j_endpoint).rstrip('/'), entity, quality,
                     s.neo4j_timeout_seconds, s.neo4j_max_response_bytes, s.neo4j_pointer_path,
                     s.neo4j_query_python, s.neo4j_query_script, s.neo4j_pinned_release)
        parsed = urlsplit(result.endpoint)
        if (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment):
            raise Neo4jQueryError("Neo4j 查询服务地址配置不合法。")
        if not result.entity_release or not result.quality_release:
            raise Neo4jQueryError("Neo4j 必须配置固定实体版本和科学数据版本。")
        return result


class GraphClient:
    def __init__(self, config: Connection, transport: httpx.BaseTransport | None = None):
        self.config = config
        self.transport = transport

    def _pinned(self, arguments):
        from .records import _pointer_signature, _run
        signature = _pointer_signature(self.config)
        for path in [self.config.query_python, self.config.query_script]:
            if path is None or not path.is_absolute() or not path.is_file():
                raise Neo4jQueryError('固定发布的只读查询入口不可用。')
        raw = _run([str(self.config.query_python), '-B', str(self.config.query_script),
            '--pointer', str(self.config.pointer), *arguments], self.config.timeout, self.config.max_bytes)
        if _pointer_signature(self.config) != signature:
            raise Neo4jQueryError('固定发布指针在读取期间改变。')
        value = json.loads(raw)
        if not isinstance(value, dict): raise Neo4jQueryError('固定发布响应结构错误。')
        return value

    def _get(self, path: str, params: dict | None = None) -> dict:
        try:
            deadline = time.monotonic() + self.config.timeout
            with httpx.Client(timeout=min(10, self.config.timeout), trust_env=False,
                              follow_redirects=False, transport=self.transport) as client:
                with client.stream('GET', self.config.endpoint + path, params=params) as response:
                    response.raise_for_status()
                    content = bytearray()
                    for block in response.iter_bytes(chunk_size=16384):
                        if time.monotonic() > deadline:
                            raise Neo4jQueryError("Neo4j 查询超过总时间预算。")
                        content.extend(block)
                        if len(content) > self.config.max_bytes:
                            raise Neo4jQueryError("Neo4j 返回内容超出上限，请缩小查询窗口。")
            data = json.loads(content)
            if not isinstance(data, dict):
                raise Neo4jQueryError("Neo4j 查询响应结构不合法。")
            return data
        except (httpx.HTTPError, ValueError, Neo4jQueryError) as exc:
            log.error("Published graph HTTP query failed:\n%s", traceback.format_exc())
            raise Neo4jQueryError("Neo4j 查询失败或响应超出契约；没有退回其他版本。") from exc

    def search(self, query: str, limit: int = 3, kind: str | None = None,
               taxon: str | None = None, paper_offset: int = 0) -> dict:
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
            raise Neo4jQueryError("query 必须是 1 到 200 字的实体名或标识符。")
        if type(limit) is not int or not 1 <= limit <= 5:
            raise Neo4jQueryError("limit 必须是 1 到 5 的整数。")
        if type(paper_offset) is not int or not 0 <= paper_offset <= 500:
            raise Neo4jQueryError("paper_offset 必须是 0 到 500 的整数。")
        for name, value in [('kind', kind), ('taxon', taxon)]:
            if value is not None and (not isinstance(value, str) or not 1 <= len(value) <= 80):
                raise Neo4jQueryError(f"{name} 必须是 1 到 80 字的字符串。")
        params = {'q': query.strip(), 'limit': limit, 'release_id': self.config.entity_release,
                  'paper_offset': paper_offset}
        params.update({k: v for k, v in [('kind', kind), ('taxon', taxon)] if v})
        if self.config.pinned:
            arguments = ['--search', '--query=' + query.strip(), '--limit', str(limit), '--paper-offset', str(paper_offset)]
            if kind is not None: arguments.extend(['--kind', kind])
            if taxon is not None: arguments.extend(['--taxon', taxon])
            data = self._pinned(arguments)
        else:
            data = self._get('/search', params)
        if (data.get('release_id') != self.config.entity_release
                or data.get('quality_release_id') != self.config.quality_release
                or data.get('normalization_state') != ('accepted_pinned_entity_version' if self.config.pinned else 'accepted_current_entity_version')):
            raise Neo4jQueryError("Neo4j 返回的发布版本与固定配置不一致，已拒绝结果。")
        for name in ['entities', 'reference_entities', 'matched_mentions']:
            if not isinstance(data.get(name), list) or any(not isinstance(x, dict) for x in data[name]):
                raise Neo4jQueryError("Neo4j 查询结果字段不符合契约。")
        if len(data['matched_mentions']) > limit:
            raise Neo4jQueryError("Neo4j 查询窗口超出请求上限。")
        return data

    def status(self) -> dict:
        health = self._pinned(['--stats']) if self.config.pinned else self._get('/health')
        if health.get('state') != 'running':
            raise Neo4jQueryError("Neo4j 查询服务尚未就绪。")
        if self.config.pinned and (health.get('release_id') != self.config.entity_release or
                health.get('quality_release_id') != self.config.quality_release):
            raise Neo4jQueryError('固定图谱状态与要求版本不一致。')
        # This is liveness plus configured pins, not a complete graph readiness check.
        return {'enabled': True, 'state': 'running', 'read_only': True,
                'entity_release_id': self.config.entity_release,
                'quality_release_id': self.config.quality_release,
                'record_reader_enabled': all(p is not None and p.is_absolute() and p.is_file()
                                             for p in [self.config.pointer, self.config.query_python, self.config.query_script]),
                'scope': '仅连接存活；每次实际查询仍校验固定双版本。'}
