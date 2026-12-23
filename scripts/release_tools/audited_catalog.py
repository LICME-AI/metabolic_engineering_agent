"""Build fresh library, terms and full text from a verified occurrence graph.

A candidate is not publishable until its receipt is sealed against the accepted
pointer. The previous catalog supplies only immutable input locations, paper
metadata and the explicitly chosen featured set.
"""
from __future__ import annotations

from collections import Counter, OrderedDict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import unicodedata

from app.library.details import public, field_rows
from app.library.evidence import extracted_evidence
from app.library.projection import digest, project, full_filter_texts
from .library_build import guard

FILTERS = {'species':'species', 'cells':'cell_ref', 'strain':'material',
           'type':'axis', 'category':'category', 'role':'role_hint',
           'common':'keyword', 'cell_type':'display'}
TYPED = ('direct', 'form', 'search', 'class', 'taxon', 'cell_line')


def encode(item):
    return json.dumps(item, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def key(value):
    return ' '.join(unicodedata.normalize('NFKC', value or '').casefold().split())


def require(ok, clue):
    if not ok:
        raise ValueError(clue)


def fresh(directory, name, stamp):
    path = directory/name
    require(not path.exists(), 'A staged index already exists')
    db = sqlite3.connect(path, uri=True)
    db.executescript('pragma journal_mode=delete; pragma synchronous=normal; pragma cache_size=-245760;'
                     'pragma temp_store=memory; pragma threads=0; create table meta(key text primary key,value text);')
    db.executemany('insert into meta values(?,?)', [('audit_sha256', stamp), ('stage', 'unpublished')])
    db.row_factory = sqlite3.Row
    guard(db, directory)
    return db


def attach(db, **paths):
    for name, path in paths.items():
        require(name in {'audit', 'old', 'decisions', 'names'}, 'Unexpected source')
        db.execute('attach database ? as '+name, (Path(path).resolve().as_uri()+'?mode=ro&immutable=1',))
        db.execute('pragma '+name+'.cache_size=-165000')


def entity_catalog(directory, audit, decisions, original, stamp, check):
    with closing(fresh(directory, 'entity-index.sqlite', stamp)) as db:
        attach(db, audit=audit, decisions=decisions)
        require(dict(db.execute('select * from decisions.provenance'))['sha256']==stamp, 'Different entity source')
        db.executescript("""
          create table names(id text primary key,name text,search_name text,kind text,level text,authority text,taxon text);
          insert into names select g.ref,g.label,k.folded,g.kind,g.level,g.authority,g.taxon
            from audit.registry g join decisions.labels k on k.id=g.ref;
          create index name_search on names(search_name,id);
          create table links(entity text,record text,role text,path text,relation text,mid text,
             primary key(entity,record,mid)) without rowid;
          insert into links select a.ref,r.rid,n.role,n.path,a.relation,n.mid
              from audit.active_links a join audit.node n using(seq) join audit.records r using(r);
          create index links_record on links(record,entity);
          create table external as select src,rel,dst,via from audit.typed_links;
          create index external_src on external(src);
          create index external_dst on external(dst);
          analyze main;
        """)
        types = dict(db.execute('select kind,count(*) from names group by kind'))
        n = db.execute('select count(*) from links').fetchone()[0]
        require(not db.execute('select 1 from links l left join names e on e.id=l.entity where e.id is null limit 1').fetchone(), 'Broken catalog target')
        db.commit()
        check()
        print('reference directory', sum(types.values()), n, flush=True)
    with closing(fresh(directory,'term-index.sqlite',stamp)) as db:
        attach(db, audit=audit, old=original)
        db.executescript("""create table terms(id text primary key,record_id text,paper text,role text,kind text,
                              search_key text,entity text,relation text,raw text);
            create table extra(id text,entity text,relation text,primary key(id,entity)) without rowid;
            insert into extra select n.mid,p.ref,'parallel' from audit.parallel p join audit.node n using(seq);
        """)
        db.create_function('fold',1,key,deterministic=True)
        for start in range(1,3368614,90000):
            db.execute("""insert into terms select n.mid,r.rid,v.paper,n.role,coalesce(t.kind,n.kind),fold(n.raw),
                  case when n.relation in ('direct','form','search','class','taxon','cell_line') then n.ref end,
                  n.relation,n.raw
                from audit.node n not indexed cross join audit.records r using(r)
                cross join old.records v on v.rowid=r.r and v.rid=r.rid
                left join audit.type_label t using(seq) where n.seq>=? and n.seq<?""",(start,start+90000))
            db.commit()
            check()
        db.executescript("""create index by_entity_role_record on terms(entity,role,record_id);
          create index by_search_record on terms(search_key,record_id);
          create index by_search_entity on terms(search_key,entity,role);
          create index by_record on terms(record_id);
          create index by_paper_record on terms(paper,record_id);
          analyze main;""")
        k=db.execute('select count(*) from terms').fetchone()[0]
        require(k==2747882, 'Incomplete literature key set')
        db.commit()
        return dict(entities=sum(types.values()),entity_links=n,entity_types=types,terms=k)


def host_fields(h):
    label = h['display'] or h['raw'] or None
    if h['species']:
        return label, 'NCBITaxon:'+h['species']
    if h['cell_ref']:
        return h['cell_line'], h['cell_ref']
    return label, 'raw:'+digest([h['axis'],label])[:24]


def project_card(original, title, entries, h):
    """Project reported fields only with the active decisions for this record."""
    selected={}
    by_role={}
    for v in entries:
        if v['role'] not in ('host','strain','product'):
            continue
        direct=v['relation']=='direct'
        selected[v['mid']]={'canonical':{'name':v['label'],'level':v['level']} if direct else None,
            'canonical_id':v['ref'] if direct else None, 'status':'resolved_reference' if direct else 'independent_mention'}
        by_role[v['role']]=v
    card, _=project(original,selected,title)
    for role,item in card['identities'].items():
        v=by_role.get(role)
        if not v:continue
        item.update(local_id='local:'+v['mid'][8:],relation=v['relation'],search_ref=v['ref'],lookup_name=v['label'])
    label,host_key=host_fields(h)
    card['host']=str(label)[:600] if label else None
    card['host_context']={k:h[k] for k in ('axis','category','species','species_name','cell_ref','material','role_hint','cell_origin','has_production_metric')}
    card['host_key']=host_key
    return card,host_key


def dimensions(db):
    """Each member is selected by its own key. Products use the exact display value."""
    for suffix,where in [('', ''),('_featured','where featured=1')]:
        hosts=[dict(id=value,name=label,records=n) for value,label,n in db.execute(
             "select host_key,coalesce(species_name,nullif(host,'')),count(*) from records "+
             (where+' and ' if where else 'where ')+"host is not null and host!='' group by host_key,2 order by 3 desc,1 limit 30")]
        products=[dict(id=code,name=label,records=n) for code,label,n in db.execute(
             'select product_key,product,count(*) from records '+(where+' and ' if where else 'where ')+
             "product is not null and product!='' group by product_key,product order by 3 desc,2 limit 32")]
        for name,values in [('hosts',hosts),('products',products)]:
            db.execute('insert into meta values(?,?)',(name+suffix,encode(values)))
    db.executescript("""create table facets(view text,code text,label text,n integer,papers integer,with_metric integer,
        primary key(view,code,label)) without rowid;
        insert into facets select view,code,label,n,papers,with_metric from audit.host_rollup where view!='legacy';
        create index facets_n on facets(view,n desc,label);
        create table facet_members(view text,code text,rid text,primary key(view,code,rid)) without rowid;""")
    for view,col in FILTERS.items():
        gate=(" and axis='细胞类型'" if view=='cell_type' else '')
        db.execute("insert into facet_members select ?,"+col+",r.rid from audit.hosts h join audit.records r using(r) where "+
                   col+"!=''"+gate,(view,))
        db.commit()
    mismatch=db.execute("""select count(*) from facets f where n!=(select count(*) from facet_members m
                    where m.view=f.view and m.code=f.code)""").fetchone()[0]
    require(not mismatch,'Facet totals do not match detail filters')


def build_records(directory, audit, catalog, stamp, check):
    handles=OrderedDict()
    issues={};groups={'all':Counter(),'featured':Counter()}
    start=time.monotonic()
    with closing(fresh(directory,'library.sqlite',stamp)) as db, closing(fresh(directory,'record-search.sqlite',stamp)) as fts:
        attach(db, audit=audit, old=catalog['database'])
        db.executescript("""create table papers(id text primary key,case_id text,title text,source integer,n integer,
            source_path text,source_sha text,canonical_id text);
            insert into papers select id,case_id,title,source,n,source_path,source_sha,canonical_id from old.papers;
            create table records(rid text primary key,paper text,case_id text,host text,host_key text,product text,strain text,
                   genes text,operations text,preview text,shard text,off integer,size integer,original_sha text,featured integer,
                   species_name text,product_key text);
            create virtual table search using fts5(body,content='',tokenize='unicode61 remove_diacritics 2');
            create table measured_review(mid text primary key,rid text,position int,review_no int,answer text,
                      reviewed_label text,reviewed_role text,conflict_preserved int);
            insert into measured_review select mid,rid,pos,review_no,answer,reviewed_label,reviewed_role,conflict_preserved
              from audit.measurements where review_no is not null;
            create index rreview on measured_review(rid,position);
        """)
        fts.execute("create virtual table search using fts5(body,content='',tokenize='unicode61 remove_diacritics 2')")
        canary=None
        # Every field below is re-read from the sources and verified before being displayed.
        for lo in range(1,816768,2000):
            entries={}
            for v in db.execute("""select n.r,n.mid,n.role,n.relation,n.ref,g.label,g.level from audit.node n
                 left join audit.registry g on g.ref=n.ref
                 where n.r>=? and n.r<? and n.role in ('host','product','strain') order by n.r,n.seq""",(lo,lo+2000)):
                entries.setdefault(v['r'],[]).append(v)
            cursor=db.execute("""select h.*,r.rid,p.paper digest_paper,y.paper,y.featured,y.shard,y.off,y.size,y.original_sha,
                  y.case_id,p.title from audit.hosts h cross join audit.records r using(r) cross join audit.papers p using(p)
                  cross join old.records y on y.rowid=r.r and r.rid=y.rid and r.source_sha=y.original_sha
                  where h.r>=? and h.r<? order by h.r""",(lo,lo+2000))
            for h in cursor:
                name=h['shard']
                if name not in handles:
                    path=(Path(catalog['input_project'])/name).resolve()
                    require(path.is_relative_to(Path(catalog['input_project']).resolve()),'Record path')
                    handles[name]=path.open('rb')
                    if len(handles)>8:handles.popitem(last=False)[1].close()
                stream=handles[name];handles.move_to_end(name);stream.seek(h['off'])
                raw=json.loads(stream.read(h['size']))
                original=raw['original']
                require(original['id']==h['rid'] and original['paper_id']==h['paper'] and digest(h['paper'])==h['digest_paper']
                        and digest(original)==h['original_sha']==raw['original_sha256'],'Record identity differs')
                title=h['title'] or (original['fields'].get('source') or {}).get('title') or h['paper']
                card,host_key=project_card(raw,title,entries.get(h['r'],[]),h)
                genes,operations=full_filter_texts(raw)
                product=card['product']
                result=(h['r'],h['rid'],h['paper'],h['case_id'],card['host'],host_key,product,card['strain'],genes,operations,
                        encode(card),name,h['off'],h['size'],h['original_sha'],h['featured'],h['species_name'] or None,
                        'product:'+digest(product)[:24] if product else None)
                db.execute('insert into records(rowid,rid,paper,case_id,host,host_key,product,strain,genes,operations,preview,shard,off,size,original_sha,featured,species_name,product_key) values('+','.join('?' for _ in result)+')',result)
                search=[str(x['value']) for x in field_rows(public(original['fields'])) if x['value'] not in (None,'')]
                search.extend(str(card.get(k) or '') for k in ('paper_title','host','strain','product'))
                search.extend((h['rid'],h['paper'],h['case_id'] or '',h['species_name'] or '',h['cell_line'] or ''))
                text=' '.join(search)
                fts.execute('insert into search(rowid,body) values(?,?)',(h['r'],text))
                # Short preview index remains available for the bounded legacy reader.
                db.execute('insert into search(rowid,body) values(?,?)',(h['r'],' '.join(search[-9:])+' '+genes+' '+operations))
                if canary is None:
                    m=re.search(r'\b[A-Za-z]{8,}\b',text)
                    if m:canary=dict(query=m[0]+' '+h['rid'],record_id=h['rid'],paper_id=h['paper'])
                clues,status=extracted_evidence(original.get('fields') or {})
                for keyname in (('all','featured') if h['featured'] else ('all',)):
                    groups[keyname].update(records=1,quotes=len(clues),records_with_quotes=int(bool(clues)),records_with_issues=int(bool(status['codes'])))
                if status['codes']:issues[h['rid']]=status
            db.commit();fts.commit()
            if (lo-1)%20000==0:print(lo,'records, elapsed',int(time.monotonic()-start),flush=True)
            check()
        for stream in handles.values():stream.close()
        db.executescript("""create index records_paper on records(paper,rid);
            create index records_host on records(host_key,rid);
            create index records_product on records(product,rid);
            create index records_product_key on records(product_key,rid);
            create index records_featured on records(featured,rid);
            create index papers_case on papers(case_id);
            insert into search(search) values('optimize');""")
        fts.execute("insert into search(search) values('optimize')");fts.commit()
        require(canary and fts.execute('select 1 from search where search match ? limit 1',(canary['query'].split()[0],)).fetchone(),'No text control')
        require(groups['all']['records']==816767 and groups['all']['quotes']==1467954 and groups['featured']['records']==66,'Source census')
        require(db.execute('select count(*) from papers p where p.n!=(select count(*) from records r where p.id=r.paper)').fetchone()[0]==0,'Paper inventory')
        dimensions(db);db.execute('analyze main');db.commit()
        return dict(record_canary=canary,counts={k:dict(v) for k,v in groups.items()},issues=issues)
