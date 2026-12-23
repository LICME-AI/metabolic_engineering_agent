"""Explicit operation schemas shared by the service and its trusted client."""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

API_VERSION = 'metabolic_knowledge_v1'
MAX_REQUEST_BYTES = 16384
Short = Annotated[str, Field(min_length=1, max_length=200)]
OptionalText = Short | None


class KnowledgeError(RuntimeError):
    """A failed or incompatible knowledge query must not become evidence."""


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Pins(StrictModel):
    entity_release: Short
    quality_release: Short
    corpus_version: Short
    profile_fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')
    demo_schema: str = Field(pattern=r'^(public|demo_[a-z0-9_]{1,57})$')


class Empty(StrictModel):
    """No arguments accepted."""


class GraphSearch(StrictModel):
    query: Short
    limit: int = Field(default=3, ge=1, le=5)
    kind: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    taxon: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    paper_offset: int = Field(default=0, ge=0, le=500)


class Record(StrictModel):
    record_id: Short


class FindPapers(StrictModel):
    query: Short
    limit: int = Field(default=5, ge=1, le=10)
    offset: int = Field(default=0, ge=0, le=500)


class ReadPaper(StrictModel):
    paper_id: Short
    query: Annotated[str, Field(min_length=1, max_length=160)] | None = None
    line_from: Annotated[int, Field(ge=1)] | None = None
    line_to: Annotated[int, Field(ge=1)] | None = None
    start: Annotated[int, Field(ge=0)] | None = None


class ChunkSearch(StrictModel):
    query: Short
    top_k: int = Field(default=8, ge=1, le=50)
    paper: OptionalText = None
    chunk_type: Literal['source_passage', 'experiment_summary'] | None = None
    use_vector: bool = False


class Records(StrictModel):
    q: OptionalText = None
    paper: OptionalText = None
    host: OptionalText = None
    product: OptionalText = None
    gene: OptionalText = None
    operation: OptionalText = None
    offset: int = Field(default=0, ge=0, le=1000000)
    limit: int = Field(default=20, ge=1, le=200)


class Key(StrictModel):
    key: Short


class ReadSource(StrictModel):
    paper: Short
    start: Annotated[int, Field(ge=0)] | None = None
    end: Annotated[int, Field(ge=0)] | None = None
    line_from: Annotated[int, Field(ge=1)] | None = None
    line_to: Annotated[int, Field(ge=1)] | None = None
    pad: int = Field(default=300, ge=0, le=5000)


class Evidence(StrictModel):
    evidence_id: Short


class Entities(StrictModel):
    q: str = Field(default='', max_length=200)
    type: OptionalText = None
    limit: int = Field(default=20, ge=1, le=200)


class Entity(StrictModel):
    entity_id: Short


class EntityRecords(StrictModel):
    name_or_id: Short
    limit: int = Field(default=20, ge=1, le=200)


class Heatmap(StrictModel):
    group: Literal['paper', 'host', 'product'] = 'paper'


class LibraryBrowse(StrictModel):
    search_type: Literal['all','records','source'] = 'all'
    q: OptionalText = None
    host: OptionalText = None
    product: OptionalText = None
    paper: OptionalText = None
    featured: bool = False
    paper_offset: int = Field(default=0,ge=0,le=100000)
    record_offset: int = Field(default=0,ge=0,le=1000000)
    limit: int = Field(default=20,ge=1,le=50)


OPERATIONS = {
    'graph.status': Empty, 'graph.search': GraphSearch, 'graph.record': Record,
    'corpus.status': Empty, 'corpus.find': FindPapers, 'corpus.read': ReadPaper,
    'kb.overview': Empty, 'kb.facets': Empty, 'kb.search_chunks': ChunkSearch,
    'kb.list_records': Records, 'kb.get_record': Record, 'kb.list_papers': Empty,
    'kb.get_paper': Key, 'kb.read_source': ReadSource, 'kb.get_evidence': Evidence,
    'kb.find_entities': Entities, 'kb.get_entity': Entity,
    'kb.find_records_by_entity': EntityRecords, 'kb.heatmap': Heatmap,
}


CORE_OPERATIONS=frozenset(OPERATIONS)
OPERATIONS['library.browse']=LibraryBrowse


class Query(StrictModel):
    operation: Short
    arguments: dict = Field(default_factory=dict)
    pins: Pins
    kb_schema: OptionalText = None
    strict_view: bool = False


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')


def sha256(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()
