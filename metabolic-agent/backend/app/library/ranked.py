"""Bounded candidate search over the existing release; no persistent writes."""
from __future__ import annotations
from dataclasses import replace
import json
import re
import sqlite3
import time

from ..knowledge.contracts import KnowledgeError
from .grounding import resolve_plan, key, role_reason
from .notation import normalize, CHAIN, PH, chain_key, POSITIONED,position_key
from decimal import Decimal
from .query_plan import compile_query

MAX_VERIFY = 400


def build_plan(library,q):
    plan=compile_query(q)
    try:
        return resolve_plan(library,plan)
    except sqlite3.OperationalError as err:
        if getattr(err,'sqlite_errorcode',None)!=sqlite3.SQLITE_INTERRUPT:
            raise
        clean=compile_query(q)
        clean.notes.append('实体查询超时，本次只按字面检索。')
        clean.identity_timeout=True
        return clean


def plans(plan):
    """Fallback never drops a quoted term, measurement, explicit role or identifier."""
    yield plan,'all'
    if plan.role:
        return
    lipids=[part for part in plan.parts if part.kind=='lipid']
    delta=[part for part in plan.parts if part.kind=='delta']
    other=[part for part in plan.parts if part.kind not in ('lipid','delta')]
    def optional_name(part):
        return part.kind=='catalogue_literal' or (part.kind in ('entity','abbr') and
            ':' not in part.label and str(part.marker).startswith('CHEBI:'))
    anchors=[part for part in other if not optional_name(part)]
    if lipids and delta and other:
        yield replace(plan,parts=other+lipids,context=plan.context+[p.label for p in delta]),'position_optional'
    if lipids and anchors and len(anchors)<len(other):
        yield replace(plan,parts=anchors+lipids),'notation'
    if lipids and any(optional_name(p) for p in other):
        yield replace(plan,parts=other),'name_only'


def reason(mode):
    return {'all':'按检索条件命中','position_optional':'相关候选，未要求 delta 位点同现',
            'notation':'按脂质记号命中，未要求名称或 delta 位点同现',
            'name_only':'相关名称候选，未确认脂质位置或 delta 位点'}[mode]


def paper_key(library,raw):
    if not raw:
        return None
    raw=raw.strip()
    if re.match(r'^10\.\d{4,9}/',raw,re.I):
        raw='DOI:'+raw
    paper=library.paper(raw)
    if not paper and raw.lower().startswith('doi:'):
        with library.connect() as db:
            rows=db.execute('SELECT id FROM papers WHERE lower(id)=lower(?) LIMIT 2',(raw,)).fetchall()
        if len(rows)==1:
            return rows[0][0]
    return paper['paper_id'] if paper else ''


def literal_ok(part,text):
    if part.kind=='positioned':
        return any(position_key(m)==part.marker for m in POSITIONED.finditer(normalize(text)))
    if part.kind=='chain':
        return any(chain_key(m)==part.marker for m in CHAIN.finditer(normalize(text)))
    if part.kind=='ph':
        return any(Decimal(m[1])==part.marker for m in PH.finditer(normalize(text)))
    if part.kind=='delta':
        return re.search(r'(?<!\w)(?:delta|Δ)[ -]?'+part.marker+r'(?!\w)',normalize(text),re.I) is not None
    if part.kind=='lipid':
        return part.marker.matches(text)
    if part.kind=='measure':
        return part.marker.in_text(text)
    if part.kind=='quoted':
        return re.search(r'(?<!\w)'+re.escape(normalize(part.label))+r'(?!\w)',normalize(text),re.I) is not None
    return True


def valid_record(library,rid,checks,matched):
    from .projection import leaves
    data=library.original(rid)
    if not data:
        raise KnowledgeError('固定版本记录缺失。')
    raw=data['original']
    fields=raw['fields']
    measures={}
    for part in checks:
        if part.kind=='measure':
            rows=list(part.marker.matching_rows(fields))
            if not rows:
                return False
            for index,measurement in rows[:5]:
                measures[index]=dict({field:measurement.get(field) for field in
                    ('parameter','value','unit','time_point')},field_path=f'measurements[{index}]')
        elif not any(isinstance(v,str) and literal_ok(part,v) for v in leaves(fields)):
            return False
    if measures:
        matched[rid]=list(measures.values())[:5]
    return True


def _candidates(library,plan):
    """Intersect concepts. Same-ID mentions may substitute for an unquoted spelling."""
    table='recordfts.search' if library.manifest.get('record_search_database') else 'search'
    if plan.role:
        raw=' '.join(p.label for p in plan.parts)
        if len(plan.parts)==1 and plan.parts[0].kind=='entity':
            return 'SELECT rowid AS seq,0 AS priority FROM records WHERE rid IN (SELECT record_id FROM identities.terms WHERE entity=? AND role=?)',[plan.parts[0].marker,plan.role]
        if library.manifest.get('term_database'):
            return 'SELECT rowid AS seq,0 AS priority FROM records WHERE rid IN (SELECT record_id FROM identities.terms WHERE search_key=? AND role=?)',[key(raw),plan.role]
        raise KnowledgeError('该版本不提供角色检索。')
    if any(p.kind=='id' for p in plan.parts):
        return 'SELECT rowid AS seq,0 AS priority FROM records WHERE 0',[]
    if plan.record or plan.paper:
        constraints=[]
        args=[]
        if plan.record:
            constraints.append('rid=?');args.append(plan.record)
        if plan.paper:
            constraints.append('paper=?');args.append(paper_key(library,plan.paper))
        remainder=[p for p in plan.parts if p.kind not in ('paper','doi')]
        if remainder:
            inner,params=_candidates(library,replace(plan,parts=remainder,record='',paper=''))
            constraints.append('rowid IN (SELECT seq FROM ('+inner+'))')
            args.extend(params)
        return 'SELECT rowid AS seq,0 AS priority FROM records WHERE '+' AND '.join(constraints),args
    parts=[p for p in plan.parts if p.kind=='entity']
    # Require explicit IDs in the versioned index, not merely in the text.
    if len(parts)==1 and len(plan.parts)==1 and ':' in parts[0].label:
        return 'SELECT rowid AS seq,0 AS priority FROM records WHERE rid IN (SELECT record_id FROM identities.terms WHERE entity=?)',[parts[0].marker]
    candidates=['SELECT s.rowid AS seq, 1+max(-0.99,s.rank/1000.0) AS priority FROM '+table+' AS s WHERE search MATCH ?']
    args=[plan.expression()]
    if parts:
        other=[p for p in plan.parts if p.kind!='entity']
        where=[]
        for part in parts:
            where.append('r.rid IN (SELECT record_id FROM identities.terms WHERE entity=?)')
            args.append(part.marker)
        if other:
            where.append('r.rowid IN (SELECT rowid FROM '+table+' WHERE search MATCH ?)')
            args.append(plan.expression(other))
        candidates.append('SELECT r.rowid AS seq, 0 AS priority FROM records r WHERE '+' AND '.join(where))
    if any(':' in p.label for p in parts) and len(candidates)==2:
        return candidates[1],args[1:]
    return ' UNION ALL '.join(candidates),args


def record_set(library,plan,filters,offset,limit,paper_offset=0,include_papers=True,*,deadline):
    where,params=library.where(**filters)
    sql,args=_candidates(library,plan)
    checks=[p for p in plan.parts if p.kind in ('lipid','measure','quoted','delta','chain','ph','positioned')]
    matched={}
    # A record's FTS rowid is the catalog rowid within the same immutable snapshot.
    # Collapse overlapping identity and lexical hits before reading large catalog rows.
    if ' UNION ALL ' in sql:
        sql='SELECT seq, min(priority) AS priority FROM ('+sql+') GROUP BY seq'
    head=('WITH candidates AS ('+sql+'), hits AS (SELECT r.rid, r.paper, c.priority '
          'FROM candidates c JOIN records r ON r.rowid=c.seq'+where+') ')
    values=args+params
    limited=False
    with library.connect() as db:
        # All relaxation passes share the same record-channel query budget.
        db.set_progress_handler(lambda:int(time.monotonic()>deadline),5000)
        if checks:
            rows=db.execute(head+'SELECT rid,priority FROM hits ORDER BY priority,rid LIMIT ?',values+[MAX_VERIFY+1]).fetchall()
            limited=len(rows)>MAX_VERIFY
            valid=[]
            for row in rows[:MAX_VERIFY]:
                if time.monotonic()>=deadline:
                    limited=True
                    break
                if valid_record(library,row[0],checks,matched):
                    valid.append((row[0],row[1]))
            # The remainder only materializes the already verified IDs and their page.
            db.set_progress_handler(None,0)
            values=[json.dumps(valid)]
            head=('WITH hits AS (SELECT r.rid,r.paper,json_extract(j.value,\'$[1]\') AS priority '
                  'FROM json_each(?) j JOIN records r ON r.rid=json_extract(j.value,\'$[0]\')) ')
        # One materialization serves the count, ranked page and paper list.
        cte=head+', page AS (SELECT * FROM hits ORDER BY priority,rid LIMIT ? OFFSET ?) '
        if include_papers:
            cte+=', grouped AS (SELECT paper,count(*) AS n,min(priority) AS priority FROM hits GROUP BY paper), '
            cte+='paper_page AS (SELECT * FROM grouped ORDER BY priority,paper LIMIT 20 OFFSET ?) '
        counts='SELECT 0,count(*),'+('(SELECT count(*) FROM grouped)' if include_papers else '0')+',NULL,NULL,NULL,NULL,NULL FROM hits'
        page_sql='SELECT 1,r.preview,r.original_sha,h.priority,h.rid,NULL,NULL,NULL FROM page h JOIN records r ON r.rid=h.rid'
        paper_sql='SELECT 2,g.n,p.case_id,g.priority,p.id,p.title,p.n,p.source FROM paper_page g JOIN papers p ON p.id=g.paper'
        query=cte+counts+' UNION ALL '+page_sql+(' UNION ALL '+paper_sql if include_papers else '')+' ORDER BY 1,4,5'
        found=db.execute(query,values+[limit,offset]+([paper_offset] if include_papers else [])).fetchall()
        total,n=found[0][1:3]
        rows=[row[1:4] for row in found if row[0]==1]
        items=library.cards(rows)
        for card,row in zip(items,rows):
            card['search_match']='实体 ID 关联' if (plan.entities and row[2]==0) else '提取字段命中'
            if plan.role:
                card['search_match']=role_reason(card,plan.entities) if plan.entities else '角色和提及原词一致'
            if checks:
                card['search_match']='已核对原始字段'
            if card['record_id'] in matched:
                card['matched_measurements']=matched[card['record_id']]
                card['search_match']='数值与单位来自同一测量项，请核对指标与目标产物的关系'
        records={'total':total,'items':items,'limit':limit,'offset':offset,'has_more':offset+limit<total,
                 'limited':limited,'search_scope':'reported_fields_and_identity','dataset_id':library.manifest['id']}
        if not include_papers:
            return records,None
        papers={'items':[{'paper_id':r[4],'case_id':r[2],'title':r[5],'all_records':r[6],
            'source_available':bool(r[7]),'records':r[1]} for r in found if r[0]==2],
            'total':n,'offset':paper_offset,'has_more':paper_offset+20<n,'limited':limited}
    return records,papers
