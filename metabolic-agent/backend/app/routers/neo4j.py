"""Authenticated, read-only inspection of the pinned external graph."""
import logging
import traceback

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..config import get_settings
from ..neo4j.client import Connection, GraphClient, Neo4jQueryError
from ..knowledge.backend import graph_record, graph_search, graph_status
from ..knowledge.contracts import KnowledgeError
from ..security import current_user
from ..knowledge.releases.selection import release_dependency

router = APIRouter(prefix='/api/neo4j', tags=['neo4j'], dependencies=[Depends(current_user), Depends(release_dependency)])


def semantic_execute(operation):
    from ..semantic.contracts import SemanticError
    from ..semantic.service import configured
    try:
        return operation(configured())
    except (SemanticError, OSError, ValueError, KeyError) as exc:
        logging.getLogger(__name__).error('Semantic evidence query failed:\n%s', traceback.format_exc())
        raise HTTPException(503, str(exc)) from exc


class SemanticQuery(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=3, ge=1, le=5)
    paper_id: str | None = Field(default=None, min_length=1, max_length=200)


@router.get('/semantic/status')
def semantic_status():
    if not get_settings().neo4j_semantic_enabled:
        return {'enabled': False, 'read_only': True}
    return semantic_execute(lambda service: {'enabled': True, 'read_only': True,
        'versions': service.scope.versions(), 'encoder_loaded': service.encoder.process is not None,
        'graph_worker_loaded': service.graph.process is not None})


@router.post('/semantic/search')
def semantic_search(body: SemanticQuery):
    return semantic_execute(lambda service: service.search(body.query, body.limit, body.paper_id))


@router.get('/semantic/passages/{chunk_id}')
def semantic_passage(chunk_id: str):
    return semantic_execute(lambda service: service.read(chunk_id))


def execute(operation):
    try:
        return operation(Connection.configured())
    except (Neo4jQueryError, KnowledgeError) as exc:
        logging.getLogger(__name__).error("Published graph API failure:\n%s", traceback.format_exc())
        raise HTTPException(503, str(exc)) from exc


@router.get('/status')
def status():
    if not get_settings().neo4j_enabled:
        return {'enabled': False, 'read_only': True}
    return execute(lambda c: graph_status(c))


@router.get('/search')
def search(q: str = Query(min_length=1, max_length=200), limit: int = Query(3, ge=1, le=5),
           kind: str | None = Query(None, min_length=1, max_length=80),
           taxon: str | None = Query(None, min_length=1, max_length=80),
           paper_offset: int = Query(0, ge=0, le=500)):
    return execute(lambda c: graph_search(c, q, limit, kind, taxon, paper_offset))


@router.get('/records/{record_id}')
def record(record_id: str):
    return execute(lambda c: graph_record(c, record_id))
