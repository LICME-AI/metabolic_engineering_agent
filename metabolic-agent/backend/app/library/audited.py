"""Read the signed occurrence edition. Historical candidate lists never enter this module."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import json
import re
import sqlite3

from ..knowledge.contracts import KnowledgeError

VIEWS = frozenset({'species', 'category', 'role', 'type', 'cells', 'strain', 'cell_type', 'common'})
QUICK = ('562', '4932', '1718', '1423', '4952', '303', '460519')
DIRECT = 'direct'
XREF = {'HGNC:9376':'NCBIGene:5562', 'OMIM:602739':'NCBIGene:5562',
        'MIM:602739':'NCBIGene:5562', 'Ensembl:ENSG00000132356':'NCBIGene:5562',
        'PubChem:284':'CHEBI:30751'}
LOCAL = re.compile(r'(local|mention):([a-f0-9]{32,64})\Z')


def available(library):
    return bool(getattr(library, 'manifest', {}).get('occurrence_database'))


def dbread(path):
    db = sqlite3.connect(Path(path).as_uri()+'?mode=ro&immutable=1', uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    db.executescript('pragma query_only=on;pragma temp_store=memory;pragma cache_size=-10000;pragma threads=0;')
    return db


def verify(library):
    info=library.manifest
    target=Path(info['occurrence_database'])
    if target != Path(info['decisions']).parent/'audited.sqlite':
        raise KnowledgeError('查询文件与本版身份目录不同。')
    if not info.get('occurrence_sha256') or info.get('edition')!='V7.8':
        raise KnowledgeError('查询版本缺少核查元数据。')
    with closing(dbread(info['decisions'])) as src, library.connect() as db:
        identity=dict(src.execute('select key,value from provenance'))
        audit=dict(db.execute('select key,value from meta'))
        if (identity['release']!=info['versions']['entity_release'] or
            identity['quality']!=info['versions']['quality_release'] or
            identity['sha256']!=info['occurrence_sha256'] or audit['audit_sha256']!=identity['sha256']):
            raise KnowledgeError('文献、实体与核查记录的版本不符。')


def material_filter(library, value, role):
    if not available(library):
        return None
    if role=='product' and re.fullmatch(r'product:[0-9a-f]{24}',value):
        return 'r.product_key=?',[value]
    if role=='host' and value in ('NCBITaxon:469008','NCBITaxon:511693'):
        return 'r.rid IN (SELECT rid FROM facet_members WHERE view=? AND code=?)',['strain','BL21(DE3)' if value.endswith('469008') else 'BL21']
    if role=='host' and not value.startswith(('facet:','NCBITaxon:')) and hasattr(library,'connect'):
        from .grounding import key
        with library.connect() as db:
            for view in ('strain','cells','species','common','cell_type'):
                found=db.execute("select code from facets where view=? and (code=? or lower(label)=?) limit 2",
                                 (view,value,key(value))).fetchall()
                if len(found)==1:
                    return 'r.rid IN (SELECT rid FROM facet_members WHERE view=? AND code=?)',[view,found[0][0]]
    if role=='host' and value.startswith('facet:'):
        _,view,code=value.split(':',2) if value.count(':')>=2 else ('','','')
        if view not in VIEWS or not code:
            raise KnowledgeError('分类筛选条件无效。')
        return 'r.rid IN (SELECT rid FROM facet_members WHERE view=? AND code=?)',[view,code]
    return None


def meta(library, name):
    with library.connect() as db:
        result=db.execute('select value from meta where key=?',(name,)).fetchone()
        if not result:
            raise KnowledgeError('该版缺少分类汇总。')
        return json.loads(result[0])


def overview(library, result, featured):
    suffix='_featured' if featured else ''
    if not featured:
        with library.connect() as db:
            groups={row['code']:row for row in db.execute(
                "select code,label,n from facets where view='species' and code in ("+','.join('?' for _ in QUICK)+')',QUICK)}
        result['hosts']=[{'id':'NCBITaxon:'+code,'name':'NCBITaxon:'+code,'label':groups[code]['label'],
                          'records':groups[code]['n']} for code in QUICK if code in groups]
    result['products']=[dict(x,label=x['name']) for x in meta(library,'products'+suffix)]
    result['operations']=[] if featured else meta(library,'operations')
    result['field_coverage']=meta(library,'field_coverage'+suffix)
    result['dataset'].update(label='代谢工程知识库 V7.8',edition='V7.8')
    result['package_version']='V7.8'
    result['counts']['measurements']=library.manifest['scope_counts']['measurements'] if not featured else None
    if not featured:
        with library.connect() as db, closing(dbread(library.manifest['source_database'])) as source:
            for item in result['papers']:
                pid=item['paper_id']
                item['evidence']=db.execute("select coalesce(sum(json_extract(preview,'$.evidence_count')),0) from records where paper=?",(pid,)).fetchone()[0]
                item['chunks']=source.execute('select count(*) from chunks where paper=?',(pid,)).fetchone()[0]
                item['verified_on_import']=bool(item['source_available'] and item['chunks'])
    result['scope_counts']=dict(library.manifest['scope_counts'])
    result['scope_counts']['unit']='whole_release'
    result['caveat']='按文献原字段计数。直接身份和分类、来源、并列检索分开，独立提及保留原名。'
    return result


def facets(library):
    with library.connect() as db:
        groups={}
        for view,code,label,n,papers,metric in db.execute(
                'select view,code,label,n,papers,with_metric from facets order by view,n desc,label'):
            if view in VIEWS:
                groups.setdefault(view,[]).append([code,label,n,papers,metric])
    return groups


def annotations(library, rid):
    with closing(dbread(library.manifest['occurrence_database'])) as db:
        entries=db.execute("""select pos,mid,metric,tag,location,layer,current_role,review_no,
                         answer,reviewed_role,reviewed_label,conflict_preserved from measurements
                         where rid=? order by pos""",(rid,))
        return [{k:r[k] for k in r.keys() if r[k] is not None} for r in entries]


def local_entities(library, q, kind, limit):
    if not q or limit<=0:
        return []
    from .grounding import key
    with closing(dbread(library.manifest['occurrence_database'])) as db:
        args=[]
        identifier=LOCAL.fullmatch(q)
        if identifier:
            where='n.mid=?';args.append('mention:'+identifier[2])
        else:
            where="n.word=? and n.relation in ('local','context','source_taxon','parallel')"
            args.append(key(q))
        if kind:
            where+=' and coalesce(t.kind,n.kind)=?';args.append(kind)
        sql="""select n.mid,n.raw,n.relation,n.r,coalesce(t.kind,n.kind) kind
               from node n left join type_label t using(seq) where """+where+" limit ?"
        return [dict(entity_id='local:'+r['mid'][8:],type=r['kind'],name=r['raw'],identity_level='occurrence',
                     source='文献原名' if r['r'] else '参考目录',status=r['relation'],record_count=int(bool(r['r'])),
                     names=[],aliases=[]) for r in db.execute(sql,(*args,min(limit,200)))]


def local_detail(library, key):
    match=LOCAL.fullmatch(key)
    if not match:return None
    with closing(dbread(library.manifest['occurrence_database'])) as db:
        row=db.execute("""select mention_id,local_id,lookup_kind,raw,relation,current_reference,
             record_id,source_id,paper,doi,role,path,review,seq from lookup where mention_id=?""",('mention:'+match[2],)).fetchone()
        if row is None:return None
        refs=[dict(z) for z in db.execute(
              'select a.ref,a.relation,g.label,g.taxon from active_links a join registry g using(ref) where a.seq=?',(row['seq'],))]
    cards=[]
    if row['record_id']:
        item=library.locate(row['record_id'])
        if item:cards.append(json.loads(item['preview']))
    info={k:row[k] for k in ('mention_id','source_id','doi','relation','current_reference','review','role')}
    return dict(entity=dict(entity_id=row['local_id'],name=row['raw'],type=row['lookup_kind'],identity_level='occurrence',
                   source='原始提及',record_count=len(cards),field_path=row['path'],**info),
                records=cards,links=refs,assertions=[],has_more=False,caveat='按单次提及回溯，保留原文命名。')


def detail_extras(db,identity,rows):
    links=[dict(t) for t in db.execute('select src,rel,dst,via from external where src=? or dst=? order by rel limit 30',(identity,identity))]
    groups=dict(db.execute("""select relation,count(distinct record) from links
                            where entity=? group by relation""",(identity,)))
    for row in rows:
        row['entity_links']=[dict(z) for z in db.execute(
            'select relation,mid,role from links where entity=? and record=? order by mid limit 30',(identity,row['record_id']))]
    return dict(cross_references=links,by_relation=groups,
                caveat='直接身份仅见 direct，同一记录中的其他关系按类别、来源或检索线索理解。')


def short_targets(db, q, role, terms='aliases'):
    """When a literal short spelling is attested, use only its own typed targets."""
    from .grounding import key
    if terms not in ('a','aliases') or len(q)>7 or not q.strip() or ':' in q:
        return None
    where='t.search_key=?' + (' AND t.role=?' if role else '')
    args=(key(q),role) if role else (key(q),)
    if not db.execute('SELECT 1 FROM '+terms+'.terms t WHERE '+where+' LIMIT 1',args).fetchone():
        return None
    if db.execute('SELECT 1 FROM '+terms+'.terms t WHERE '+where+' AND t.raw=? LIMIT 1',(*args,q)).fetchone():
        where+=' AND t.raw=?'
        args=(*args,q)
    keys={r[0] for r in db.execute('SELECT DISTINCT t.entity FROM '+terms+'.terms t WHERE '+where+
                                   ' AND t.entity IS NOT NULL LIMIT 100',args)}
    keys.update(r[0] for r in db.execute('SELECT e.entity FROM '+terms+'.extra e JOIN '+terms+'.terms t ON e.id=t.id WHERE '+where,args))
    return keys


def select_names(library, db, q, kind, limit):
    """Exact references and paper-scoped aliases take precedence over prefix matches."""
    from .grounding import canonical_key, key
    keys=set()
    if q:
        explicit=canonical_key(q)
        if db.execute('select 1 from names where id=?',(explicit,)).fetchone():
            keys.add(explicit)
        else:
            short=short_targets(db,q,None)
            if short is not None:
                keys=short
                if not keys:
                    return []
            else:
                keys.update(r[0] for r in db.execute('select id from names where search_name=? limit 200',(key(q),)))
                keys.update(r[0] for r in db.execute("""select distinct entity from aliases.terms
                  where search_key=? and entity is not null limit 200""",(key(q),)))
                keys.update(r[0] for r in db.execute("""select e.entity from aliases.extra e join aliases.terms t on e.id=t.id
                    where t.search_key=?""",(key(q),)))
    params=[];where=[]
    if keys:
        where.append('id in ('+','.join('?' for _ in keys)+')')
        params.extend(sorted(keys))
    elif q:
        where.append('search_name>=? and search_name<?')
        params.extend([key(q),key(q)+'\U0010ffff'])
    if kind:
        where.append('kind=?');params.append(kind)
    sql='select * from names'+(' where '+' and '.join(where) if where else '')+' order by id limit ?'
    return db.execute(sql,(*params,min(limit,200))).fetchall()


def chemical_literal(library, label):
    """A matching catalog spelling helps interpret a name plus a notation.

    It supplies no identity, aliases or additional identifiers. In particular a
    short form, superseded decision or reported ID cannot trigger this path.
    """
    if not available(library) or not re.fullmatch(r'[a-zA-Z][a-zA-Z-]{6,70}',label):
        return False
    from .grounding import key
    with closing(dbread(library.manifest['occurrence_database'])) as db:
        row=db.execute("""select 1 from node n cross join typed_reference t using(seq)
             cross join registry g on g.ref=t.ref
             where n.word=? and n.kind='Compound' and n.relation='local' and n.family is null
             and t.link='catalogue_only' and g.kind='Compound' and g.ref glob 'CHEBI:*'
             and lower(g.label)=? limit 1""",(key(label),key(label))).fetchone()
        return row is not None
