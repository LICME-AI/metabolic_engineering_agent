"""Web-facing semantic operations; exact graph reads remain independent tools."""
import threading
import logging
import traceback
from pathlib import Path

from .contracts import SemanticError
from .process import JsonWorker
from .scope import Scope

_service = None
_guard = threading.Lock()
log = logging.getLogger(__name__)


class SemanticService:
    def __init__(self, path, timeout=60):
        self.scope = Scope(path)
        self.encoder = JsonWorker(self.scope, 'encoder', timeout)
        self.graph = JsonWorker(self.scope, 'graph', timeout)

    def search(self, query, limit=3, paper_id=None):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= self.scope.data['limits']['max_query_chars']:
            raise SemanticError('请提供长度在允许范围内的自然语言查询。')
        if type(limit) is not int or not 1 <= limit <= 5:
            raise SemanticError('一次语义检索最多返回 5 条原文。')
        self.scope.assert_current()
        vector = self.encoder.call('query', text=query.strip())['vector']
        result = self.graph.call('search', vector=vector, limit=limit, paper_id=paper_id)
        self.scope.assert_current()
        return result | {'query': query, 'used': {'vector': True, 'source_hash_verification': True}}

    def read(self, chunk_id):
        self.scope.assert_current()
        result = self.graph.call('read', chunk_id=chunk_id)
        self.scope.assert_current()
        return result

    def close(self):
        self.encoder.close()
        self.graph.close()


def configured():
    from ..config import get_settings
    global _service
    settings = get_settings()
    if not settings.neo4j_enabled or not settings.neo4j_semantic_enabled or settings.neo4j_semantic_profile is None:
        raise SemanticError('正式图谱语义检索尚未启用。')
    with _guard:
        path = settings.neo4j_semantic_profile
        if _service is None:
            _service = SemanticService(path, settings.neo4j_semantic_timeout_seconds)
        elif _service.scope.path != path:
            _service.close()
            _service = SemanticService(path, settings.neo4j_semantic_timeout_seconds)
        if (_service.scope.pins['entity_release'] != settings.neo4j_entity_release or
                _service.scope.pins['quality_release'] != settings.neo4j_quality_release):
            raise SemanticError('语义检索配置与应用固定图谱版本不同。')
        return _service


def close_workers():
    global _service
    with _guard:
        if _service is not None:
            _service.close()
            _service = None


def status_snapshot():
    from ..config import get_settings
    if not get_settings().neo4j_semantic_enabled:
        return {'enabled': False, 'verified': False}
    try:
        service = configured()
        service.scope.assert_current()
        return {'enabled': True, 'verified': True, 'model': service.scope.model['model_id'],
                'versions': service.scope.versions(), 'encoder_loaded': service.encoder.process is not None}
    except (SemanticError, OSError, ValueError, KeyError) as exc:
        log.error('Semantic configuration status failed:\n%s', traceback.format_exc())
        return {'enabled': True, 'verified': False, 'model': '本地编码器', 'error': str(exc)}
