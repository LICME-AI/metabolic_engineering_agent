"""One public search contract for browser, Agent tools and release-bound clients."""
import json
import sqlite3
import time
from .ranked import build_plan, record_set, plans, reason
from .passages import ranked_sources
from .query_plan import QueryError, Plan
from .grounding import filter_info
from ..knowledge.contracts import KnowledgeError


def interrupted(error):
    return getattr(error,'sqlite_errorcode',None)==sqlite3.SQLITE_INTERRUPT


def timeout(info,channel):
    info['channels'][channel]='timeout'
    info['partial']=True
    info['notes'].append(('原文' if channel=='source' else '记录')+'检索超时。未完成部分不能视为零命中。')


def search(library,query,*,search_type='all',paper_offset=0,offset=0,limit=20,source_limit=5,
           include_papers=True,**filters):
    if not 0<=offset<=1000000 or not 1<=limit<=200 or not 0<=paper_offset<=100000:
        raise KnowledgeError('分页参数无效。')
    library.assert_current()
    try:
        plan=build_plan(library,query)
    except QueryError as error:
        info=Plan().info()
        info.update(invalid=True,notes=[str(error)])
        empty=dict(total=None,offset=0,has_more=False,items=[])
        library.assert_current()
        return dict(search_info=info,source_hits=[],papers=empty,records=dict(empty,limit=limit,search_info=info))
    info=plan.info()
    if plan.role and plan.entities:
        info['notes'].append('按指定角色统计同一实体的记录，包括该实体的其他已确认写法。')
    channels=info['channels']
    if getattr(plan,'identity_timeout',False):
        channels['entities']='timeout'
        info['partial']=True
    if not info['partial']:
        try:
            details=filter_info(library,filters)
            info['entities'].extend(details['entities'])
            info['notes'].extend(details['notes'])
        except sqlite3.OperationalError as err:
            if not interrupted(err):
                raise
            info['notes'].append('未能取得全部筛选项名称。')
    empty={'items':[],'total':0,'has_more':False,'offset':0}
    records=dict(empty,limit=limit)
    papers=dict(empty)
    hits=[]
    if search_type!='source':
        try:
            deadline=time.monotonic()+8
            for stage,mode in plans(plan):
                records,papers=record_set(library,stage,filters,offset,limit,paper_offset,include_papers,deadline=deadline)
                if records['total'] or records['limited']:
                    if mode!='all':
                        info['notes'].append(reason(mode))
                        for card in records['items']:
                            card['search_match']=reason(mode)
                    break
            channels['records']='ok' if records['total'] else 'empty'
            if records['limited']:
                channels['records']='limited'
                info['partial']=True
                info['notes'].append('仅核对了部分原始字段。记录数为已确认的下限。')
        except sqlite3.OperationalError as error:
            if not interrupted(error):
                raise
            timeout(info,'records')
            records=dict(empty,total=None,limit=limit)
            papers=dict(empty,total=None)
    if search_type!='records':
        try:
            hits,limited=ranked_sources(library,library.corpus,plan,source_limit,
                {k:v for k,v in filters.items() if k in ('paper','host','product','featured')})
            channels['source']='ok' if hits else 'empty'
            if limited:
                channels['source']='limited'
                info['partial']=True
                info['notes'].append('原文仅核对排序靠前的候选片段。')
            if hits and (plan.role or filters.get('host') or filters.get('product')):
                info['notes'].append('角色筛选限定原文所在的论文，单个片段中的角色仍需核对。')
            if not hits and (plan.paper or plan.record) and all(p.kind in ('paper','doi') for p in plan.parts):
                channels['source']='identifier'
                info['notes'].append('编号用于定位记录。查原文时请同时输入关键词。')
            if any(hit['match_mode']!='all' for hit in hits):
                info['notes'].append('已分组返回相关候选。请核对每条命中依据，不能从共现判断因果或方向。')
        except sqlite3.OperationalError as error:
            if not interrupted(error):
                raise
            timeout(info,'source')
    library.assert_current()
    info['notes']=list(dict.fromkeys(info['notes']))
    records['search_info']=info
    return {'records':records,'papers':papers,'source_hits':hits,'search_info':info}


def agent_search(library,arguments):
    k=arguments.get('top_k',8)
    mode={'source_passage':'source','experiment_summary':'records'}.get(arguments.get('chunk_type'),'all')
    result=search(library,arguments['query'],search_type=mode,paper=arguments.get('paper'),
                  limit=k,source_limit=k if mode=='source' else min(k,3),include_papers=False)
    summaries=[]
    for card in result['records']['items']:
        text=' | '.join(str(card.get(key) or '未提取') for key in ['paper_title','host','strain','product'])
        text+=' | '+json.dumps(card.get('modifications',[]),ensure_ascii=False)+' | '+json.dumps(
            card.get('matched_measurements') or card.get('measurements',[]),ensure_ascii=False)
        summaries.append({'chunk_id':card['record_id'],'record_id':card['record_id'],'paper_id':card['paper_id'],
            'case_id':card['case_id'],'paper_title':card['paper_title'],'text':text,
            'chunk_type':'experiment_summary','source_kind':'extracted_record_summary','search_match':card['search_match'],
            'score':None,'generated_hint':True,'_library_card':card})
    originals=result['source_hits']
    if summaries and k>1:
        originals=originals[:k-1]
    hits=(summaries[:k-len(originals)]+originals)[:k]
    return {'hits':hits,'used':{'vector':False,'full_library':True},'scope':'published_sources_and_extracted_records',
            'search_info':result['search_info'],'caveat':'提取记录与原文片段是候选。请逐项核对出处和比较条件。'}
