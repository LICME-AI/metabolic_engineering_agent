from contextlib import contextmanager
import json,sqlite3,time
from pathlib import Path
from ..knowledge.contracts import KnowledgeError
from . import audited


@contextmanager
def connection(library):
    path=Path(library.manifest['entity_database']);db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2);db.row_factory=sqlite3.Row
    if library.manifest.get('term_database'):db.execute('ATTACH DATABASE ? AS aliases',(Path(library.manifest['term_database']).as_uri()+'?mode=ro',))
    db.execute('PRAGMA query_only=ON');db.execute('PRAGMA cache_size=-8192');deadline=time.monotonic()+5;db.set_progress_handler(lambda:int(time.monotonic()>deadline),10000)
    try:yield db
    finally:db.close()


def find(library,q='',type=None,limit=20):
    where=[];args=[]
    if audited.available(library) and audited.LOCAL.fullmatch(q or ''):return audited.local_entities(library,q,type,limit)
    if audited.available(library):q=audited.XREF.get(q,q)
    if q:
        from .grounding import canonical_key,key
        normalized=key(q)
        condition='id=? OR (search_name>=? AND search_name<?)'
        args.extend([canonical_key(q),normalized,normalized+'\U0010ffff'])
        if library.manifest.get('term_database'):
            condition+=' OR id IN (SELECT DISTINCT entity FROM aliases.terms WHERE search_key=? AND entity IS NOT NULL LIMIT 500)'
            args.append(normalized)
        where.append('('+condition+')')
    if type:where.append('kind=?');args.append(type)
    with connection(library) as db:
        if audited.available(library):rows=audited.select_names(library,db,q,type,limit)
        else:rows=db.execute('SELECT * FROM names'+(' WHERE '+' AND '.join(where) if where else '')+' ORDER BY id LIMIT ?',args+[min(limit,200)]).fetchall()
    found=[{'entity_id':r['id'],'type':r['kind'],'name':r['name'],'identity_level':r['level'],'source':r['authority'],
        'status':'published_identity_not_scientific_validation','record_count':None,'names':[],'aliases':[]} for r in rows]


    if audited.available(library):
        for item in found:item['status']='reference_target'
        if q and not found:found.extend(audited.local_entities(library,q,type,min(3,limit-len(found))))
    return found


def get(library,identity):
    if audited.available(library):
        if audited.LOCAL.fullmatch(identity):return audited.local_detail(library,identity)
        identity=audited.XREF.get(identity,identity)
    with connection(library) as db:
        row=db.execute('SELECT * FROM names WHERE id=?',(identity,)).fetchone()
        if row is None:return None
        ids=[r[0] for r in db.execute('SELECT DISTINCT record FROM links WHERE entity=? ORDER BY record LIMIT 20',(identity,))]
        count=db.execute('SELECT count(DISTINCT record) FROM links WHERE entity=?',(identity,)).fetchone()[0]
    cards=[]
    for rid in ids:
        item=library.locate(rid)
        if item:cards.append(json.loads(item['preview']))
    result={'entity':{'entity_id':identity,'name':row['name'],'type':row['kind'],'source':row['authority'],'identity_level':row['level'],'record_count':count},
        'records':cards,'assertions':[],'has_more':count>len(ids),'caveat':'身份归一化和关联记录不构成科学因果或正确性验收。'}


    if audited.available(library):
        with connection(library) as db:result.update(audited.detail_extras(db,identity,cards))
        result['entity']['taxon']=row['taxon']
    return result


def records(library,name_or_id,limit=20):
    matches=find(library,name_or_id,limit=5)
    identity=next((m['entity_id'] for m in matches if m['entity_id']==name_or_id),None) or (matches[0]['entity_id'] if len(matches)==1 else None)
    if identity is None:return []
    result=get(library,identity);return (result or {}).get('records',[])[:limit]
