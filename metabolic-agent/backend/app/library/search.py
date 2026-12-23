"""Literal source candidates verified against the published original on every cache fill."""
import sqlite3,time
from pathlib import Path
from .store import terms
from ..knowledge.contracts import KnowledgeError


def sources(library,corpus,query,limit=5,paper=None,host=None,product=None,featured=False):
    if not library.manifest.get('source_database'):raise KnowledgeError('原文检索索引尚未完成。')
    expression=terms(query)
    if not expression:return []
    db=sqlite3.connect(Path(library.manifest['source_database']).as_uri()+'?mode=ro',uri=True,timeout=2);db.row_factory=sqlite3.Row
    db.execute('ATTACH DATABASE ? AS catalog',(library.database.as_uri()+'?mode=ro',))
    if library.manifest.get('term_database'):db.execute('ATTACH DATABASE ? AS identities',(Path(library.manifest['term_database']).as_uri()+'?mode=ro',))
    db.execute('PRAGMA query_only=ON');db.execute('PRAGMA cache_size=-8192');db.execute('PRAGMA temp_store=FILE');deadline=time.monotonic()+8;db.set_progress_handler(lambda:int(time.monotonic()>deadline),10000)
    params=[expression];condition=''
    if paper:
        selected=library.paper(paper)
        condition=' AND c.paper=?';params.append(selected['paper_id'] if selected else '')
    if host or product or featured:
        where,args=library.where(host=host,product=product,featured=featured)
        condition+=' AND EXISTS (SELECT 1 FROM catalog.records r'+where+' AND r.paper=c.paper)';params.extend(args)
    try:rows=db.execute('SELECT c.*,bm25(search) AS score FROM search JOIN chunks c ON c.id=search.rowid WHERE search MATCH ?'+condition+' ORDER BY score LIMIT ?',params+[min(limit,20)]).fetchall()
    finally:db.close()
    hits=[]
    for row in rows:
        metadata=corpus.catalog.resolve(row['paper']);text=corpus.reader.source(metadata);section=next((h for h in reversed(corpus.reader.sections(text.splitlines())) if h['line']<=row['line_start']),{})
        hits.append({'chunk_id':'libsrc:'+str(row['id']),'chunk_type':'source_passage','paper_id':row['paper'],'case_id':metadata['case_id'],'paper_title':metadata['title'],
            'text':text[row['start']:row['end']],'start':row['start'],'end':row['end'],'line_start':row['line_start'],'line_end':row['line_end'],
            'source_kind':'published_source_text','source_sha256':metadata['source_sha256'],'score':-row['score'],'generated_hint':False,
            'evidence_role':'reference_section' if section.get('reference_section') else 'unclassified_source_passage'})
    return hits
