"""Full-library dispatch; no account database or database server is imported."""
import json,threading
from .store import Library
from .corpus import Corpus
from . import details,entities,audited

_instance=None
_lock=threading.RLock()


def configured():
    from ..config import get_settings
    global _instance
    s=get_settings()
    with _lock:
        if _instance is None or _instance.path!=s.knowledge_catalog_manifest:
            _instance=Library(s.knowledge_catalog_manifest)
            _instance.corpus=Corpus(_instance,s.corpus_profile,s.corpus_pointer_snapshot)
        _instance.assert_current();return _instance


def heatmap(library,group):
    if audited.available(library):
        return {**audited.meta(library,'heat_'+group),'field_coverage':audited.meta(library,'field_coverage')}
    col={'paper':'paper','host':'host','product':'product'}[group]
    with library.connect() as db:
        rows=db.execute('SELECT '+col+" AS label,count(*) AS n,sum(json_extract(preview,'$.known_count')) AS k,sum(json_extract(preview,'$.leaf_count')) AS total FROM records GROUP BY "+col+' ORDER BY n DESC LIMIT 50').fetchall()
    return {'group':group,'columns':[{'key':'reported_nonempty','label':'提取非空字段'}],
        'rows':[{'key':r['label'],'label':r['label'] or '未提取','records':r['n'],'cells':[{'known':r['k'],'total':r['total']}]} for r in rows],
        'limited_to':50,'caveat':'提取字段填充率，不是科学可信度；仅显示记录最多的50个分组。'}


def dispatch(operation,arguments):
    library=configured();corpus=library.corpus
    if operation=='library.browse':return library.browse(**arguments)
    if operation=='kb.overview':
        result=library.overview();result['vector_status']='not_embedded_lexical';return result
    if operation=='kb.facets':
        overview=library.overview()
        out={key:overview[key] for key in ['hosts','products','operations']}|{'papers':library.papers(limit=50)['items']}
        if audited.available(library):out['dimensions']=audited.facets(library)
        return out
    if operation=='kb.list_records':return library.records(**arguments)
    if operation=='kb.get_record':return details.record(library,corpus,arguments['record_id'])
    if operation=='kb.list_papers':return library.papers(limit=50)['items']
    if operation=='kb.get_paper':
        result=library.paper(arguments['key'])
        if result:
            records=library.records(paper=result['paper_id'],limit=20);result.update(records=records['items'],record_count=records['total'],has_more=records['has_more'],sha_ok=None)
        return result
    if operation=='kb.read_source':return details.source(corpus,**arguments)
    if operation=='kb.get_evidence':return details.evidence(library,corpus,arguments['evidence_id'])
    if operation=='kb.search_chunks':
        from .retrieval import agent_search
        return agent_search(library,arguments)
    if operation=='kb.find_entities':return entities.find(library,**arguments)
    if operation=='kb.get_entity':return entities.get(library,arguments['entity_id'])
    if operation=='kb.find_records_by_entity':return entities.records(library,**arguments)
    if operation=='kb.heatmap':return heatmap(library,arguments['group'])
    raise ValueError('Unsupported full-library operation')
