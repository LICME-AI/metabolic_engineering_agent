"""Full-library dispatch; no account database or database server is imported."""
import json,threading
from .store import Library
from .corpus import Corpus
from . import details,entities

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
        overview=library.overview();return {key:overview[key] for key in ['hosts','products','operations']}|{'papers':library.papers(limit=50)['items']}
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
        if arguments.get('chunk_type')=='source_passage':
            from .search import sources
            return {'hits':sources(library,corpus,arguments['query'],arguments.get('top_k',8),arguments.get('paper')),'used':{'vector':False,'full_library':True},'scope':'published_source_passages'}
        result=library.records(q=arguments['query'],paper=arguments.get('paper'),limit=arguments.get('top_k',8))
        hits=[]
        for card in result['items']:
            text=' | '.join(str(card.get(key) or '未提取') for key in ['paper_title','host','strain','product'])
            text+=' | '+json.dumps(card.get('modifications',[]),ensure_ascii=False)+' | '+json.dumps(card.get('measurements',[]),ensure_ascii=False)
            hits.append({'chunk_id':card['record_id'],'record_id':card['record_id'],'paper_id':card['paper_id'],'case_id':card['case_id'],
                'paper_title':card['paper_title'],'text':text,'chunk_type':'experiment_summary','source_kind':'extracted_record_summary',
                'score':None,'generated_hint':True,'_library_card':card})
        if arguments.get('chunk_type') is None:
            from .search import sources
            original_hits=sources(library,corpus,arguments['query'],min(3,arguments.get('top_k',8)),arguments.get('paper'))
            hits=hits[:max(1,arguments.get('top_k',8)-len(original_hits))]+original_hits
        return {'hits':hits,'used':{'vector':False,'full_library':True},'scope':'published_sources_and_extracted_records',
            'caveat':'这里是提取记录摘要，不是原文字面片段；科学结论需另读原文核对。'}
    if operation=='kb.find_entities':return entities.find(library,**arguments)
    if operation=='kb.get_entity':return entities.get(library,arguments['entity_id'])
    if operation=='kb.find_records_by_entity':return entities.records(library,**arguments)
    if operation=='kb.heatmap':return heatmap(library,arguments['group'])
    raise ValueError('Unsupported full-library operation')
