"""Read-only dispatch to existing bounded, version-checked query functions."""
from __future__ import annotations

from fastapi.encoders import jsonable_encoder

from .contracts import API_VERSION, OPERATIONS, KnowledgeError, Pins, Query, sha256


class KnowledgeService:
    def __init__(self):
        from ..config import get_settings
        s = get_settings()
        if s.knowledge_api_url:
            raise KnowledgeError('知识 API 服务端必须使用本地查询模式，禁止远程递归。')
        if s.knowledge_catalog_manifest is None:
            if not s.database_url or 'default_transaction_read_only' not in s.database_url:
                raise KnowledgeError('知识 API 须显式配置数据库只读连接，不自动启动或初始化数据库。')
            if s.kb_vector_enabled or s.neo4j_semantic_enabled:
                raise KnowledgeError('本版本知识 API 仅支持已选定的非向量读取。')
            from ..db import engine
            from sqlalchemy import text
            with engine.connect() as connection:
                if connection.execute(text('SHOW default_transaction_read_only')).scalar() != 'on':
                    raise KnowledgeError('知识 API 数据库连接未启用默认只读事务。')
        self.pins = self.current_pins()
        self.release_id=None;self.admission=None
        if s.knowledge_bundle_manifest is not None:
            from pathlib import Path
            from .releases.models import Bundle,Worker
            from .releases.store import read_json
            from release_tools.artifacts import validate_prepared
            folder=Path(s.knowledge_bundle_manifest).parent
            expected=folder/'code/metabolic-agent/backend/app/knowledge/service.py'
            if Path(__file__).resolve()!=expected.resolve():raise KnowledgeError('Worker启动入口与已冻结读取代码不同。')
            bundle=Bundle.verified(read_json(folder/'manifest.json'))
            worker=Worker.model_validate(read_json(folder/'runtime.json'))
            validate_prepared(folder,bundle,worker)
            if self.pins.model_dump()!=bundle.pins.model_dump():raise KnowledgeError('Worker实际版本与完整身份不一致。')
            self.release_id=bundle.release_id
        if s.neo4j_pinned_release:
            from .releases.admission import Admission
            self.admission=Admission(s);self.admission.check()

    def close(self):
        if self.admission is not None:self.admission.close()

    @staticmethod
    def current_pins():
        from ..config import get_settings
        from ..corpus.service import configured
        from ..neo4j.client import Connection
        from ..neo4j.records import _pointer_signature
        s = get_settings()
        _pointer_signature(Connection.configured())
        versions = configured().scope.versions()
        return Pins(**versions, demo_schema=s.demo_kb_schema)

    def execute(self, request: Query):
        if request.operation not in OPERATIONS:
            raise KnowledgeError('不支持该知识服务操作。')
        if request.pins != self.pins or self.current_pins() != self.pins:
            raise KnowledgeError('固定知识版本或语料指纹不同，拒绝查询。')
        if request.kb_schema not in {None, 'public', self.pins.demo_schema}:
            raise KnowledgeError('不允许读取未配置的展示版本。')
        from ..config import get_settings
        if get_settings().knowledge_catalog_manifest is not None and request.kb_schema not in {None,self.pins.demo_schema}:
            raise KnowledgeError('全量读取不允许替换成其他展示数据。')
        arguments = OPERATIONS[request.operation].model_validate(request.arguments).model_dump()
        admission=getattr(self,'admission',None)
        if admission is not None:admission.check()
        from ..config import get_settings
        if get_settings().knowledge_catalog_manifest is not None:
            data = self.dispatch(request.operation,arguments,request.kb_schema)
        else:
            from ..kb.dataset import legacy_read_scope
            with legacy_read_scope(not request.strict_view):
                data = self.dispatch(request.operation, arguments, request.kb_schema)
        if self.current_pins() != self.pins:
            raise KnowledgeError('查询期间知识版本改变，拒绝返回。')
        if admission is not None:admission.check()
        data = jsonable_encoder(data)
        if get_settings().knowledge_catalog_manifest is not None:
            from ..library.details import public
            data=public(data)
            if isinstance(data,dict) and request.operation.startswith(('kb.','library.')):
                data.setdefault('_kb_schema',self.pins.demo_schema)
                data['_knowledge_release_id']=self.release_id
                data['_knowledge_pins']=self.pins.model_dump()
        return {'api_version': API_VERSION, 'operation': request.operation,
                'pins': self.pins.model_dump(), 'requested_schema': request.kb_schema,
                'data': data, 'sha256': sha256(data)}

    @staticmethod
    def dispatch(operation, arguments, schema):
        if operation.startswith('graph.'):
            from ..neo4j.client import Connection, GraphClient
            from ..neo4j.records import read_record
            connection = Connection.configured()
            actions = {'graph.status': GraphClient(connection).status,
                       'graph.search': GraphClient(connection).search,
                       'graph.record': lambda record_id: read_record(connection, record_id)}
            return actions[operation](**arguments)
        if operation.startswith('corpus.'):
            from ..corpus.service import configured, status_snapshot
            actions = {'corpus.status': status_snapshot, 'corpus.find': configured().find,
                       'corpus.read': configured().read}
            return actions[operation](**arguments)
        from ..config import get_settings
        if get_settings().knowledge_catalog_manifest is not None:
            from ..library.service import dispatch
            return dispatch(operation,arguments)
        from ..kb import service
        from ..kb.dataset import use_dataset
        # All entries are explicit read functions. No SQL, paths or method names from callers.
        actions = {'kb.overview': service.overview, 'kb.facets': service.facets,
                   'kb.search_chunks': service.search_chunks, 'kb.list_records': service.list_records,
                   'kb.get_record': service.get_record, 'kb.list_papers': service.list_papers,
                   'kb.get_paper': service.get_paper, 'kb.read_source': service.read_source,
                   'kb.get_evidence': service.get_evidence, 'kb.find_entities': service.find_entities,
                   'kb.get_entity': service.get_entity, 'kb.find_records_by_entity': service.find_records_by_entity,
                   'kb.heatmap': service.heatmap}
        if operation == 'kb.search_chunks':
            arguments['use_vector'] = False
        with use_dataset(schema or service.get_settings().demo_kb_schema):
            return actions[operation](None, **arguments)
