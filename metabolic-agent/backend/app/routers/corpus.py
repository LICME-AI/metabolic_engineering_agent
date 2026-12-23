"""Authenticated non-vector access to the fixed published paper corpus."""
import logging
import traceback

from fastapi import APIRouter, Depends, HTTPException, Query

from ..corpus.scope import CorpusError
from ..knowledge.contracts import KnowledgeError
from ..corpus.service import configured, status_snapshot
from ..security import current_user
from ..knowledge.releases.selection import release_dependency

router = APIRouter(prefix='/api/corpus', tags=['corpus'], dependencies=[Depends(current_user), Depends(release_dependency)])


def execute(operation):
    try:
        return operation(configured())
    except (CorpusError, KnowledgeError, OSError, ValueError, KeyError) as exc:
        logging.getLogger(__name__).error('Published source query failed:\n%s', traceback.format_exc())
        raise HTTPException(503, str(exc)) from exc


@router.get('/status')
def status():
    return status_snapshot()


@router.get('/papers')
def papers(q: str = Query(min_length=1, max_length=200), limit: int = Query(5, ge=1, le=10),
           offset: int = Query(0, ge=0, le=500)):
    return execute(lambda service: service.find(q, limit, offset))


@router.get('/source')
def source(paper_id: str = Query(min_length=1, max_length=200),
           q: str | None = Query(None, min_length=1, max_length=160),
           line_from: int | None = Query(None, ge=1), line_to: int | None = Query(None, ge=1),
           start: int | None = Query(None, ge=0)):
    return execute(lambda service: service.read(paper_id, q, line_from, line_to, start))
