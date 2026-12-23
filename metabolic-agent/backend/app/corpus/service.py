"""Configured, thread-safe access to paper metadata and verified raw text."""
import logging
import threading
import traceback

from .catalog import PaperCatalog
from .reader import SourceReader
from .scope import CorpusError, CorpusScope

_service = None
_lock = threading.RLock()
log = logging.getLogger(__name__)


class CorpusService:
    def __init__(self, path, pointer_snapshot=None):
        self.scope = CorpusScope(path, pointer_snapshot=pointer_snapshot)
        self.catalog = PaperCatalog(self.scope)
        self.reader = SourceReader(self.catalog)

    def find(self, query, limit=5, offset=0):
        with _lock:
            return self.catalog.find(query, limit, offset)

    def read(self, paper_id, query=None, line_from=None, line_to=None, start=None):
        with _lock:
            return self.reader.read(paper_id, query, line_from, line_to, start)


def configured():
    from ..config import get_settings
    from ..knowledge.client import remote_enabled
    if remote_enabled():
        from ..knowledge.backend import RemoteCorpus
        return RemoteCorpus()
    global _service
    s = get_settings()
    if not s.neo4j_enabled or not s.corpus_enabled or s.corpus_profile is None:
        raise CorpusError('正式原文非向量工具尚未启用。')
    if s.knowledge_catalog_manifest is not None:
        from ..library.service import configured as full
        return full().corpus
    with _lock:
        if (_service is None or _service.scope.path != s.corpus_profile or
                _service.scope.pointer_snapshot != s.corpus_pointer_snapshot):
            _service = CorpusService(s.corpus_profile, pointer_snapshot=s.corpus_pointer_snapshot)
        if (_service.scope.pins['entity_release'] != s.neo4j_entity_release or
                _service.scope.pins['quality_release'] != s.neo4j_quality_release):
            raise CorpusError('正式原文和网站图谱版本不同。')
        _service.scope.assert_current()
        return _service


def status_snapshot():
    from ..config import get_settings
    from ..knowledge.client import KnowledgeClient, remote_enabled
    if remote_enabled():
        return KnowledgeClient.configured().query('corpus.status')
    if not get_settings().corpus_enabled:
        return {'enabled': False, 'vector': False}
    try:
        service = configured()
        return {'enabled': True, 'verified': True, 'vector': False,
                'eligible_paper_count': len(service.catalog.papers), 'versions': service.scope.versions(),
                'scope': 'paper_metadata_discovery_and_per_paper_source_reading'}
    except (CorpusError, OSError, ValueError, KeyError) as exc:
        log.error('Published source status failed:\n%s', traceback.format_exc())
        return {'enabled': True, 'verified': False, 'vector': False, 'error': str(exc)}
