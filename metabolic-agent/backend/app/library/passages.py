"""Rank source windows while preserving the original text, offsets, and evidence role."""
from __future__ import annotations
import re
from pathlib import Path
import sqlite3
import time

from ..knowledge.contracts import KnowledgeError
from .grounding import key
from .notation import definitions,DASH,LIPID,REPORTED,POSITIONED,position_key
from .ranked import literal_ok,paper_key,plans,reason


def matched_text(parts,span):
    """Keep literal spelling and prioritize compact co-occurrences."""
    found=[]
    text=span.translate(DASH)
    for part in parts:
        if part.kind=='positioned':
            matches=(m for m in POSITIONED.finditer(text) if position_key(m)==part.marker)
        elif part.kind=='lipid':
            matches=(m for m in LIPID.finditer(text) if part.marker.from_match(m)==part.marker)
        elif part.kind=='measure':
            matches=(m for m in REPORTED.finditer(text) if part.marker.in_text(m[0]))
        else:
            alternatives=[re.escape(label) for label in part.forms if label]
            if not alternatives:
                continue
            suffix='' if part.kind=='prefix' else r'(?!\w)'
            matches=re.finditer(r'(?<!\w)(?:'+'|'.join(alternatives)+')'+suffix,text,re.I)
        match=next(matches,None)
        if match:
            found.append((match.start(),match.end(),span[match.start():match.end()]))
    spread=max(m[1] for m in found)-min(m[0] for m in found) if len(found)==len(parts) else None
    return [m[2] for m in found],spread

def _read(db,expr,conditions,params,cap):
    if not conditions:
        # Only join the selected windows to chunk metadata for unfiltered searches.
        return db.execute('WITH ranked AS MATERIALIZED (SELECT rowid,rank AS score FROM search '
            'WHERE search MATCH ? ORDER BY rank,rowid LIMIT ?) '
            'SELECT c.*,r.score FROM ranked r JOIN chunks c ON c.id=r.rowid ORDER BY r.score,r.rowid',
            (expr,cap)).fetchall()
    return db.execute('SELECT c.*,bm25(search) AS score FROM search JOIN chunks c ON c.id=search.rowid '
        'WHERE search MATCH ?'+conditions+' ORDER BY score,c.id LIMIT ?',[expr,*params,cap]).fetchall()


def _restrictions(library,plan,paper,filters):
    conditions=''
    params=[]
    for label in (paper,plan.paper):
        if label:
            conditions+=' AND c.paper=?'
            params.append(paper_key(library,label))
    if plan.record:
        conditions+=' AND c.paper IN (SELECT paper FROM catalog.records WHERE rid=?)'
        params.append(plan.record)
    parts=[]
    if any(filters.values()):
        pred,args=library.where(**filters)
        if pred:
            parts.append(pred[7:]);params.extend(args)
    if plan.role:
        part=plan.parts[0]
        identity=part.marker if len(plan.parts)==1 and part.kind=='entity' else None
        parts.append('r.rid IN (SELECT record_id FROM identities.terms WHERE role=? AND '+
            ('entity=?' if identity else 'search_key=?')+')')
        params.extend([plan.role,identity or key(' '.join(p.label for p in plan.parts))])
    if parts:
        conditions+=' AND EXISTS (SELECT 1 FROM catalog.records r WHERE r.paper=c.paper AND '+' AND '.join(parts)+')'
    return conditions,params


def paper_definitions(text,outline,terms):
    """Restrict short forms to the current paper, excluding bibliographies."""
    abbreviations=list(dict.fromkeys(
        part.label for part in terms if part.kind in ('entity','abbr','word')
        and len(part.label)<=15 and (part.label.isupper() or '-' in part.label)))
    if not abbreviations:
        return []
    changes={section['line']:section['reference_section'] for section in outline}
    references=False
    body=[]
    for line,value in enumerate(text.splitlines(),1):
        references=changes.get(line,references)
        if not references:
            body.append(value)
    content='\n'.join(body)
    results=[]
    for short in abbreviations:
        forms=definitions(content,short)
        if forms:
            label='（多义）' if len(forms)>1 else ''
            results.append(short+label+' → '+' / '.join(forms))
    return results


def _candidates(library,corpus,plan,limit,filters,deadline):
    if not library.manifest.get('source_database'):
        raise KnowledgeError('当前版本没有原文检索索引。')
    paper=filters.get('paper')
    extra={k:v for k,v in filters.items() if k!='paper'}
    where,params=_restrictions(library,plan,paper,extra)
    words=[p for p in plan.parts if p.kind not in ('paper','doi')]
    if not words or any(p.kind=='id' for p in words):
        return [],False
    expr=plan.expression(words)
    cap=max(24,min(limit*6,60))
    db=sqlite3.connect(Path(library.manifest['source_database']).as_uri()+'?mode=ro',uri=True,timeout=1)
    db.row_factory=sqlite3.Row
    try:
        db.execute('ATTACH DATABASE ? AS catalog',(library.database.as_uri()+'?mode=ro',))
        if library.manifest.get('term_database'):
            db.execute('ATTACH DATABASE ? AS identities',(Path(library.manifest['term_database']).as_uri()+'?mode=ro',))
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA cache_size=-8192')
        db.set_progress_handler(lambda:int(time.monotonic()>deadline),5000)
        rows=_read(db,expr,where,params,cap+1)
    finally:
        db.close()
    hits=[]
    outlines={}
    expansions={}
    for row in rows[:cap]:
        if time.monotonic()>deadline:
            return hits,True
        pid=row['paper']
        metadata=corpus.catalog.resolve(pid)
        text=corpus.reader.source(metadata)
        if not 0<=row['start']<row['end']<=len(text):
            raise KnowledgeError('固定版本的原文片段位置无效。')
        span=text[row['start']:row['end']]
        if not all(literal_ok(p,span) for p in words):
            continue
        if pid not in outlines:
            outlines[pid]=corpus.reader.sections(text.splitlines())
            expansions[pid]=paper_definitions(text,outlines[pid],words)
        section=next((s for s in reversed(outlines[pid]) if s['line']<=row['line_start']),{})
        ref=bool(section.get('reference_section'))
        boosts=sum(word.casefold() in span.casefold() for word in plan.context)
        literals,spread=matched_text(words,span)
        hits.append({'chunk_id':'libsrc:'+str(row['id']),'chunk_type':'source_passage','paper_id':pid,
            'case_id':metadata['case_id'],'paper_title':metadata['title'],'text':span,
            'start':row['start'],'end':row['end'],'line_start':row['line_start'],'line_end':row['line_end'],
            'source_kind':'published_source_text','source_sha256':metadata['source_sha256'],
            'score':-row['score'],'generated_hint':False,'context_matches':boosts,
            'matched_literals':literals,'term_span':spread,
            'local_definitions':expansions[pid][:3],
            'evidence_role':'reference_section' if ref else 'unclassified_source_passage'})
    return hits,len(rows)>cap


def ranked_sources(library,corpus,plan,limit,filters):
    deadline=time.monotonic()+8
    collected=[]
    limited=False
    for candidate,mode in plans(plan):
        try:
            rows,capped=_candidates(library,corpus,candidate,limit,filters,deadline)
        except sqlite3.OperationalError as error:
            if getattr(error,'sqlite_errorcode',None)!=sqlite3.SQLITE_INTERRUPT or not collected:
                raise
            limited=True
            break
        limited|=capped
        for row in rows:
            row.update(search_match=reason(mode),match_mode=mode)
            collected.append(row)
        if sum(1 for _ in non_overlapping(collected))>=limit:
            break
    strength={'all':0,'position_optional':1,'notation':2,'name_only':3}
    collected.sort(key=lambda item:(item['evidence_role']=='reference_section',strength[item['match_mode']],
        -item['context_matches'],(item['term_span'] or 100000)//120,-item['score'],item['chunk_id']))
    return list(non_overlapping(collected))[:limit],limited


def non_overlapping(rows):
    selected={}
    for row in rows:
        spans=selected.setdefault(row['paper_id'],[])
        if any(row['start']<end and start<row['end'] for start,end in spans):
            continue
        spans.append((row['start'],row['end']))
        yield row
