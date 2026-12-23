"""Reported record details and source-checked quote clues, with private paths removed."""
import hashlib,json,re
from .evidence import extracted_evidence
from .quote_location import locate_quote, location_candidate


def public(value):
    if isinstance(value,list):return [public(item) for item in value]
    if isinstance(value,dict):
        result={}
        bibliography={'paper_id','case_id','doi','pmid','pmcid','title','article_title','journal','year','publication_year','url','uri','type','source_type'}
        passage_keys={'text','start','end','line_start','line_end','total_chars','total_lines','focus','generated_ranges',
            'evidence','source_sha256','source_verified','source_kind','chunk_hash','chunk_id','scientific_status',
            'location_status','reported_source_location','reported_quote','quote_verified'}
        for key,item in value.items():
            if key=='field_path' and isinstance(item,str) and re.fullmatch(r'[A-Za-z0-9_.\[\]-]+',item):result[key]=item;continue
            if re.search(r'(?:^|_)(?:paths?|files?|filenames?|filepaths?|dirs?|folders?|workdir|root|input_project)$',key):continue
            if key=='source' and isinstance(item,dict):
                allowed=bibliography|passage_keys if item.get('source_kind')=='published_source_text' and item.get('source_verified') is True else bibliography
                item={k:v for k,v in item.items() if k.casefold() in allowed}
            if key in {'source','catalogue','database','resource','index'} and isinstance(item,str) and (item.startswith(('/','file:')) or re.match(r'^[A-Za-z]:[\\/]',item) or ('://' not in item and re.search(r'[\\/]|\.(?:sqlite3?|jsonl?|md|csv)$',item))):continue
            result[key]=public(item)
        return result
    return value


def field_rows(value,prefix=''):
    if isinstance(value,dict):
        for key,item in value.items():yield from field_rows(item,prefix+'.'+key if prefix else key)
    elif isinstance(value,list):
        for i,item in enumerate(value):yield from field_rows(item,prefix+f'[{i}]')
    else:yield {'path':prefix,'label':prefix,'value':value,'status':'reported' if value is not None and value!='' else 'not_extracted','evidence':[]}


def record(library,corpus,identity):
    row=library.locate(identity)
    if row is None:return None
    data=library.original(identity);card=json.loads(row['preview']);fields=public(data['original']['fields'])
    entries,evidence_status=extracted_evidence(fields)
    clues=[dict(entry,evidence_id='libev:'+identity+':'+str(entry['position'])) for entry in entries]
    return {**card,'measurements':fields.get('measurements') or [],
        'modifications':[{'gene':m.get('gene_name'),'operation':m.get('operation')} for m in fields.get('genetic_modifications') or [] if isinstance(m,dict)],
        'conditions':(fields.get('biological_context') or {}).get('culture_conditions') or {},'control':fields.get('comparisons') or {},
        'total_leaf_count':card.get('leaf_count'),'fields':fields,'rows':list(field_rows(fields)),'reported_evidence':clues,
        'evidence_count':len(clues),'reported_evidence_count':len(clues),'evidence_status':evidence_status,
        'normalization':public([dict(item,reference_id=item.get('canonical_id')) for item in library.decisions(data)]),'source_available':bool(library.paper(card['paper_id'])['source_available']),
        'original_sha256':row['original_sha'],'source_kind':'frozen_extraction_record','field_support_status':{},
        'caveat':'原始科学字段保持提取值；身份映射和自动提取不构成独立科学验收。'}


def source(corpus,paper,*,start=None,end=None,line_from=None,line_to=None,pad=300):
    if start is not None:
        metadata=corpus.catalog.resolve(paper);text=corpus.reader.source(metadata)
        if start>=len(text) or (end is not None and end<=start):raise ValueError('原文字符范围无效。')
        focus_end=min(len(text),end if end is not None else start+6000)
        first=max(0,start-pad);last=min(len(text),focus_end+pad,first+6000);excerpt=text[first:last]
        result={k:metadata[k] for k in ['paper_id','case_id','title','source_sha256']}
        result.update(text=excerpt,start=first,end=last,line_start=text.count('\n',0,first)+1,line_end=text.count('\n',0,max(first,last-1))+1,
            total_chars=len(text),total_lines=text.count('\n')+1,source_verified=True,source_kind='published_source_text',
            chunk_hash=hashlib.sha256(excerpt.encode()).hexdigest(),chunk_id='source_'+hashlib.sha256((metadata['source_sha256']+':'+str(first)+':'+str(last)).encode()).hexdigest()[:24],
            scientific_status='not_independently_scientifically_accepted',focus={'start':start,'end':min(focus_end,last)},generated_ranges=[],evidence=[],sha_ok=True)
        return result
    if end is not None:raise ValueError('字符终点必须同时提供起点。')
    result=corpus.read(paper,line_from=line_from or 1,line_to=line_to or ((line_from or 1)+79))
    if result['state']!='found':return None
    passage=result['passage'];result=dict(passage)
    if end is not None and passage['start']<end<passage['end']:
        result['text']=passage['text'][:end-passage['start']];result['end']=end
    result.update(focus={'start':start if start is not None else result['start'],'end':end if end is not None else result['end']},
        generated_ranges=[],evidence=[],sha_ok=True)
    return result


def evidence(library,corpus,identity):
    if not identity.startswith('libev:'):return None
    try:rid,position=identity[6:].rsplit(':',1);position=int(position)
    except (ValueError,TypeError):return None
    row=record(library,corpus,rid)
    if row is None:return None
    span=next((entry for entry in row['reported_evidence'] if entry['position']==position),None)
    if span is None:return None
    quote=span['quote'];result={**span,'evidence_id':identity,'record_id':rid,
        'scientific_status':'not_independently_scientifically_accepted','location_status':'not_located'}
    original_source=None
    if row['source_available']:
        paper=corpus.catalog.resolve(row['paper_id']);text=corpus.reader.source(paper)
        matched=locate_quote(text,quote)
        candidate=matched or location_candidate(text,span.get('source_location'))
        if candidate:
            start=candidate['start'];end=matched['end'] if matched else min(len(text),start+1500)
            original_source=source(corpus,row['paper_id'],start=start,end=end)
            original_source.update(location_status=candidate['method'],reported_source_location=span.get('source_location'),
                reported_quote=quote,quote_verified=bool(matched))
            result.update(verified=bool(matched),start=start,end=end,source_kind='published_source_text',location_status=candidate['method'])
        else:result['location_status']='quote_and_reported_location_not_found'
    else:result['location_status']='source_not_in_published_reader'
    return {'evidence':result,'record':{key:row[key] for key in ['record_id','paper_id','case_id','paper_title']},'source':original_source,
        'evidence_status':row['evidence_status'],
        'caveat':'原文引句及位置来自提取物；格式匹配或位置候选不代表字段语义或科学结论已独立验收。'}
