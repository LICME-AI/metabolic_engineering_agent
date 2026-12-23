"""Published graph tools share the host's run token, budget and citation registry."""
from __future__ import annotations

import hashlib
import json

from ..neo4j.client import Connection, GraphClient
from ..knowledge.backend import graph_record, graph_search, graph_status


def tool_specs(cite):
    def passage_evidence(ctx, versions, passage):
        payload = {'versions': versions, 'passage': passage}
        digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                           allow_nan=False).encode()).hexdigest()
        tag = cite(ctx, 'neo4j', versions['entity_release'] + ':' + digest,
            title=passage['title'], quote=passage['text'], paper_id=passage['paper_id'],
            location=f"原文 · {passage.get('case_id') or passage['paper_id']} · 第 {passage['line_start']}–{passage['line_end']} 行",
            extra={'backend': 'neo4j', 'entity_release_id': versions['entity_release'],
                   'quality_release_id': versions['quality_release'], 'snapshot_sha256': digest,
                   'evidence_type': 'semantic_source_passage', 'snapshot': payload})
        return (f"[{tag}] {passage['paper_id']}《{passage['title']}》\n"
                f"片段={passage['chunk_id']}；原文第{passage['line_start']}–{passage['line_end']}行；"
                f"来源hash已核验；相似度={passage.get('similarity')}（不是科学支持度）\n" + passage['text'])

    def semantic(ctx, query: str, limit: int = 3, paper_id: str | None = None):
        from ..semantic.service import configured
        result = configured().search(query, limit, paper_id)
        head = ('固定正式语料原文语义检索，模型和来源指纹已核验。返回是有限候选，不代表全库最高产量。'
                '必须区分宿主、培养条件与测量单位；原文段落角色尚未分类，可能含背景或参考文献。'
                '参考文献条目不能当被引论文的实验正文，须再查原论文或记录。\n' +
                json.dumps(result['versions'], ensure_ascii=False) + '\n')
        if not result['hits']:
            return head + '本次有限候选中没有满足发布范围和来源条件的原文；这不证明全库没有相关研究。'
        return head + '\n\n'.join(passage_evidence(ctx, result['versions'], hit) for hit in result['hits'])

    def read_passage(ctx, chunk_id: str):
        from ..semantic.service import configured
        result = configured().read(chunk_id)
        if result['state'] != 'found':
            return '固定原文索引中不存在该片段。'
        return passage_evidence(ctx, result['versions'], result['passage'])

    def evidence(ctx, payload: dict, evidence_type: str, preview: dict) -> str:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        config = Connection.configured()
        quote = json.dumps({'entity_release_id': config.entity_release,
                            'quality_release_id': config.quality_release, **preview},
                           ensure_ascii=False, indent=2)
        tag = cite(ctx, 'neo4j', f'{config.entity_release}:{digest}', title='Neo4j 固定版本查询',
                   quote=quote, location=f'Neo4j · {config.entity_release}',
                   extra={'backend': 'neo4j', 'entity_release_id': config.entity_release,
                          'quality_release_id': config.quality_release, 'snapshot_sha256': digest,
                          'evidence_type': evidence_type, 'snapshot': payload})
        clipped = quote[:5400]
        tail = '\n（展示已截断；引用详情保留查询快照。）' if len(quote) > 5400 else ''
        return (f'[{tag}] Neo4j 固定版本查询。实体版本={config.entity_release}；科学数据版本={config.quality_release}。\n'
                '身份准入不是科学结论验收；歧义、来源范围和 typed 关系不能当作同一实体。当前窗口不是全库统计。\n'
                + clipped + tail)

    def search(ctx, query: str, limit: int = 3, kind: str | None = None,
               taxon: str | None = None, paper_offset: int = 0) -> str:
        payload = graph_search(Connection.configured(), query, limit, kind, taxon, paper_offset)
        preview = {'entities': [{k: x.get(k) for k in ['entity_id', 'name', 'kind', 'authority', 'level']}
                                for x in payload['entities']],
                   'references': payload['reference_entities'],
                   'mentions': [{k: x.get(k) for k in ['raw_name', 'local_id', 'status', 'matched_relation', 'retrieval_links', 'field_path',
                                                      'role', 'record_id', 'paper_id', 'effective_entity_id']}
                                for x in payload['matched_mentions']], 'paper_offset': paper_offset}
        return evidence(ctx, payload, 'identity_and_reported_mentions', preview)

    def record(ctx, record_id: str) -> str:
        payload = graph_record(Connection.configured(), record_id)
        if payload['state'] == 'not_found':
            return '固定 Neo4j 版本中没有该记录；未使用本地样例替代。'
        row = payload['record']
        preview = {'record_id': record_id, 'paper_id': row.get('paper_id'),
                   'original': row.get('original'), 'normalization': row.get('normalization')}
        return evidence(ctx, payload, 'reported_observation_not_independently_revalidated', preview)

    def status(ctx) -> str:
        return json.dumps(graph_status(Connection.configured()), ensure_ascii=False)

    def schema(properties, required):
        return {'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}

    return {
        'neo4j_semantic_search': {'fn': semantic, 'group': 'graph', 'requires_neo4j': True,
            'requires_semantic': True,
            'description': '在用户已有正式文献向量库检索原文证据。用于中文或英文自然语言的产量、改造策略、条件和路线问题；不是只查24篇展示样例。优先用完整问题或清楚的英文短语，返回原文、论文、行号与E引用。相似度不是科学支持度，结果不是全库最高值。需要看原片段时用neo4j_read_passage，精确实体和实验记录继续用其他Neo4j工具。',
            'schema': schema({'query': {'type': 'string', 'minLength': 1, 'maxLength': 500},
                              'limit': {'type': 'integer', 'minimum': 1, 'maximum': 5},
                              'paper_id': {'type': 'string', 'maxLength': 200}}, ['query'])},
        'neo4j_read_passage': {'fn': read_passage, 'group': 'graph', 'requires_neo4j': True,
            'requires_semantic': True,
            'description': '按neo4j_semantic_search返回的chunk_id回查同一固定版本的原文片段，校验片段及来源SHA并登记冻结引用；不是从当前新版本覆盖旧引用。',
            'schema': schema({'chunk_id': {'type': 'string', 'minLength': 1, 'maxLength': 104}}, ['chunk_id'])},
        'neo4j_search': {'fn': search, 'group': 'graph', 'requires_neo4j': True,
            'description': '查询用户正在优化之前的固定 Neo4j 正式版本。query 填单个英文实体名或原始 ID，例如 glucose；返回真实实体、来源提及及 E 引用。保留歧义和局部身份，不代表科学准确性验收。按返回的 record_id 用 neo4j_read_record 回读记录。',
            'schema': schema({'query': {'type': 'string', 'minLength': 1, 'maxLength': 200},
                              'limit': {'type': 'integer', 'minimum': 1, 'maximum': 5},
                              'kind': {'type': 'string', 'maxLength': 80},
                              'taxon': {'type': 'string', 'maxLength': 80},
                              'paper_offset': {'type': 'integer', 'minimum': 0, 'maximum': 500}}, ['query'])},
        'neo4j_read_record': {'fn': record, 'group': 'graph', 'requires_neo4j': True,
            'description': '按 neo4j_search 返回的 record_id 只读回查同一固定版本的原始实验记录、测量与实体身份。来源与候选边界保留；不修改图谱。',
            'schema': schema({'record_id': {'type': 'string', 'minLength': 1, 'maxLength': 200}}, ['record_id'])},
        'neo4j_status': {'fn': status, 'group': 'graph', 'requires_neo4j': True,
            'description': '查看外部 Neo4j 只读查询连接状态和固定版本。仅连接状态，不是科学证据或全库统计。',
            'schema': schema({}, [])},
    }
