"""知识库只读接口,全部需要登录。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..kb import service as kb
from ..security import current_user
from ..knowledge.releases.selection import release_dependency

router = APIRouter(prefix="/api/kb", tags=["kb"], dependencies=[Depends(current_user), Depends(release_dependency)])


def _found(v, msg: str):
    if v is None:
        raise HTTPException(404, msg)
    return v


@router.get("/overview")
def overview(db: Session = Depends(get_db)):
    return kb.overview(db)


@router.get("/facets")
def facets(db: Session = Depends(get_db)):
    return kb.facets(db)


@router.get("/search")
def search(q: str = Query(..., min_length=1), top_k: int = Query(8, ge=1, le=50), paper: str | None = None,
           type: str | None = Query(None, pattern="^(source_passage|experiment_summary)$"),
           db: Session = Depends(get_db)):
    return kb.search_chunks(db, q, top_k=top_k, paper=paper, chunk_type=type)


@router.get("/records")
def records(q: str | None = None, paper: str | None = None, host: str | None = None, product: str | None = None,
            gene: str | None = None, operation: str | None = None, offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=200),
            db: Session = Depends(get_db)):
    return kb.list_records(db, q=q, paper=paper, host=host, product=product, gene=gene, operation=operation, offset=offset, limit=limit)


@router.get("/records/{record_id:path}")
def record(record_id: str, db: Session = Depends(get_db)):
    return _found(kb.get_record(db, record_id), "实验记录不存在")


@router.get("/papers")
def papers(db: Session = Depends(get_db)):
    return kb.list_papers(db)


# paper_id 含 "/"(DOI),原文路由必须先于论文详情注册
@router.get("/papers/{key:path}/source")
def paper_source(key: str, start: int | None = Query(None, ge=0), end: int | None = Query(None, ge=0),
                 line_from: int | None = Query(None, ge=1), line_to: int | None = Query(None, ge=1),
                 pad: int = Query(300, ge=0, le=5000), db: Session = Depends(get_db)):
    return _found(kb.read_source(db, key, start=start, end=end, line_from=line_from, line_to=line_to, pad=pad),
                  "论文不存在")


@router.get("/papers/{key:path}")
def paper(key: str, db: Session = Depends(get_db)):
    return _found(kb.get_paper(db, key), "论文不存在")


@router.get("/entities")
def entities(q: str = "", type: str | None = None, limit: int = Query(20, ge=1, le=200),
             db: Session = Depends(get_db)):
    return kb.find_entities(db, q, type=type, limit=limit)


@router.get("/entities/{entity_id:path}")
def entity(entity_id: str, db: Session = Depends(get_db)):
    return _found(kb.get_entity(db, entity_id), "实体不存在")


@router.get("/heatmap")
def heatmap(group: str = Query("paper", pattern="^(paper|host|product)$"), db: Session = Depends(get_db)):
    return kb.heatmap(db, group)


@router.get("/evidence/{evidence_id}")
def evidence(evidence_id: str, db: Session = Depends(get_db)):
    return _found(kb.get_evidence(db, evidence_id), "证据不存在")
