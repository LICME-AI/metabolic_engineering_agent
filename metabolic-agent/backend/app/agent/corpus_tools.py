"""Non-vector discovery and primary source tools for the evidence workflow."""
import hashlib
import json


def tool_specs(cite):
    def find(ctx, query, limit=5, offset=0):
        from ..corpus.service import configured
        return json.dumps(configured().find(query, limit, offset), ensure_ascii=False)

    def read(ctx, paper_id, query=None, line_from=None, line_to=None, start=None):
        from ..corpus.service import configured
        result = configured().read(paper_id, query, line_from, line_to, start)
        if result['state'] != 'found':
            return json.dumps(result, ensure_ascii=False)
        passage, versions = result['passage'], result['versions']
        payload = {'versions': versions, 'passage': passage}
        digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                           allow_nan=False).encode()).hexdigest()
        tag = cite(ctx, 'neo4j', versions['entity_release'] + ':' + digest,
            title=passage['title'], quote=passage['text'], paper_id=passage['paper_id'],
            location=f"原文 · {passage.get('case_id') or passage['paper_id']} · 第 {passage['line_start']}–{passage['line_end']} 行",
            extra={'backend': 'neo4j', 'entity_release_id': versions['entity_release'],
                   'quality_release_id': versions['quality_release'], 'snapshot_sha256': digest,
                   'evidence_type': 'published_source_passage', 'snapshot': payload})
        context = {k: result.get(k) for k in ('versions', 'matches', 'outline', 'next_line', 'next_start')}
        return (f"[{tag}] {passage['paper_id']}《{passage['title']}》第{passage['line_start']}–{passage['line_end']}行\n"
                f"来源hash已核验；段落角色={passage['evidence_role']}。这是原文，不等于独立科学验收。"
                'References不能作为被引论文的实验正文；相邻宿主或产物不能直接外推。\n' +
                passage['text'] + '\n阅读定位信息：' + json.dumps(context, ensure_ascii=False))

    def schema(properties, required):
        return {'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}

    common = {'group': 'graph', 'requires_neo4j': True, 'requires_corpus': True}
    return {
        'corpus_find_papers': common | {'fn': find,
            'description': '在正式语料与当前图谱发布的论文交集中按标题/DOI/编号发现论文，不用向量。query填简短英文关键词，如coumaric cerevisiae，多个词都须匹配标题或标识符；无命中可减少词或查别名。返回只是文献线索，不是正文证据。按paper_id用corpus_read_source读原文；不是仅24篇样例，也不是全库正文关键词检索。',
            'schema': schema({'query': {'type': 'string', 'minLength': 1, 'maxLength': 200},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 10},
                'offset': {'type': 'integer', 'minimum': 0, 'maximum': 500}}, ['query'])},
        'corpus_read_source': common | {'fn': read,
            'description': '阅读正式论文同一发布版本的原文，核验来源hash并登记E引用。不用向量。paper_id填发现或图谱返回的DOI/论文编号；query可在该论文全文查一个原文词语并返回上下文及其他命中行号，也可用line_from/line_to读至多100行。start可按字符续读被截断的长表格。query、行号、start三种方式互斥。返回大纲和References标记，必须核对实验宿主、产物、数值、条件，不把文献线索当成实验证据。',
            'schema': schema({'paper_id': {'type': 'string', 'minLength': 1, 'maxLength': 200},
                'query': {'type': 'string', 'minLength': 1, 'maxLength': 160},
                'line_from': {'type': 'integer', 'minimum': 1},
                'line_to': {'type': 'integer', 'minimum': 1},
                'start': {'type': 'integer', 'minimum': 0}}, ['paper_id'])},
    }
