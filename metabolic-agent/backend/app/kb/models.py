"""知识库表(前缀 kb_)。数据来自客户数据包,导入后只读;重新导入时整体清空重建。

注意:graph/evidence_nodes.jsonl / evidence_edges.jsonl 不导入——它们是发布记录字段树的
图编码(约 44 MB),内容与 records/published.jsonl 完全等价,记录本身已整条存为 JSONB。
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, Computed, DateTime, Float, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, deferred, mapped_column

from ..db import Base, now

EMBED_DIM = 1024


class KbMeta(Base):
    """键值元数据:包版本、导入统计、向量状态等。"""
    __tablename__ = "kb_meta"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class KbPaper(Base):
    __tablename__ = "kb_papers"
    case_id: Mapped[str] = mapped_column(String(32), primary_key=True)          # P23700
    paper_id: Mapped[str] = mapped_column(String(200), unique=True, index=True)  # DOI:...
    title: Mapped[str] = mapped_column(Text, default="")
    source_kind: Mapped[str | None] = mapped_column(String(64))
    source_path: Mapped[str | None] = mapped_column(Text)
    source_sha256: Mapped[str | None] = mapped_column(String(64))
    sha_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    source_chars: Mapped[int] = mapped_column(Integer, default=0)
    total_lines: Mapped[int] = mapped_column(Integer, default=0)
    license_basis: Mapped[str | None] = mapped_column(Text)
    license_url: Mapped[str | None] = mapped_column(Text)
    published_records: Mapped[int] = mapped_column(Integer, default=0)
    retrieval_chunks: Mapped[int] = mapped_column(Integer, default=0)
    assets: Mapped[list] = mapped_column(JSONB, default=list)    # [{kind,pdf_page,start,end,asset_path}]
    outline: Mapped[list] = mapped_column(JSONB, default=list)   # [{level,title,line,start}]
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)
    source_text: Mapped[str] = deferred(mapped_column(Text, default=""))  # 冻结原文全文(按需加载)


class KbRecord(Base):
    __tablename__ = "kb_records"
    record_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    original_record_id: Mapped[str | None] = mapped_column(String(64), index=True)
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    paper_id: Mapped[str] = mapped_column(String(200), index=True)
    # 常用检索列(原值,不做猜测;*_group 是用于分组/筛选的规范化名)
    host: Mapped[str | None] = mapped_column(Text)
    host_group: Mapped[str | None] = mapped_column(Text, index=True)
    strain: Mapped[str | None] = mapped_column(Text)
    product: Mapped[str | None] = mapped_column(Text)
    product_group: Mapped[str | None] = mapped_column(Text, index=True)
    genes_text: Mapped[str] = mapped_column(Text, default="")        # 以 " | " 分隔的基因名
    operations_text: Mapped[str] = mapped_column(Text, default="")
    search_text: Mapped[str] = mapped_column(Text, default="")       # 小写拼接,供 ILIKE
    known_count: Mapped[int] = mapped_column(Integer, default=0)
    total_leaf_count: Mapped[int] = mapped_column(Integer, default=0)
    evidence_count: Mapped[int] = mapped_column(Integer, default=0)
    completeness: Mapped[str | None] = mapped_column(String(32))
    review_status: Mapped[str | None] = mapped_column(String(120))
    missing_critical: Mapped[list] = mapped_column(JSONB, default=list)
    coverage: Mapped[dict] = mapped_column(JSONB, default=dict)      # {group: bool},热力图用
    fields: Mapped[dict] = mapped_column(JSONB)
    field_support_status: Mapped[dict] = mapped_column(JSONB, default=dict)
    field_missing_reasons: Mapped[dict] = mapped_column(JSONB, default=dict)
    experiment_contract: Mapped[dict] = mapped_column(JSONB, default=dict)
    evidence_coverage: Mapped[dict] = mapped_column(JSONB, default=dict)
    provenance: Mapped[dict] = mapped_column(JSONB, default=dict)
    raw_pointer: Mapped[str | None] = mapped_column(String(64))
    strain_scope_id: Mapped[str | None] = mapped_column(String(64))
    graph_anchor_id: Mapped[str | None] = mapped_column(String(64))
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)         # 其余顶层字段原样保留


class KbFieldEvidence(Base):
    __tablename__ = "kb_field_evidence"
    evidence_id: Mapped[str] = mapped_column(String(32), primary_key=True)  # "FE" + sha1(...)[:12]
    record_id: Mapped[str] = mapped_column(String(64), index=True)
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    paper_id: Mapped[str] = mapped_column(String(200))
    field_path: Mapped[str] = mapped_column(Text)
    start: Mapped[int] = mapped_column(Integer)
    end: Mapped[int] = mapped_column(Integer)
    line_start: Mapped[int | None] = mapped_column(Integer)
    line_end: Mapped[int | None] = mapped_column(Integer)
    quote: Mapped[str | None] = mapped_column(Text)
    raw_quote: Mapped[str | None] = mapped_column(Text)
    source_kind: Mapped[str | None] = mapped_column(String(64))
    pdf_page: Mapped[int | None] = mapped_column(Integer)
    asset_path: Mapped[str | None] = mapped_column(Text)
    alignment_method: Mapped[str | None] = mapped_column(String(64))
    match_group: Mapped[int | None] = mapped_column(Integer)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)       # 原文切片 == 引文
    generated_hint: Mapped[bool] = mapped_column(Boolean, default=False) # 落在生成的图像解释块内

    __table_args__ = (Index("ix_kb_fe_case_span", "case_id", "start", "end"),)


class KbChunk(Base):
    __tablename__ = "kb_chunks"
    chunk_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    chunk_type: Mapped[str] = mapped_column(String(32), index=True)  # source_passage | experiment_summary
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    paper_id: Mapped[str] = mapped_column(String(200))
    record_id: Mapped[str | None] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(Text)
    chunk_hash: Mapped[str | None] = mapped_column(String(64))
    start: Mapped[int | None] = mapped_column(Integer)
    end: Mapped[int | None] = mapped_column(Integer)
    line_start: Mapped[int | None] = mapped_column(Integer)
    line_end: Mapped[int | None] = mapped_column(Integer)
    intervals: Mapped[list] = mapped_column(JSONB, default=list)
    source_kind: Mapped[str | None] = mapped_column(String(64))       # 首个来源资产类型
    pdf_page: Mapped[int | None] = mapped_column(Integer)
    assets: Mapped[list] = mapped_column(JSONB, default=list)        # 精简的 source_assets
    generated_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    generated_hint: Mapped[bool] = mapped_column(Boolean, default=False)
    tsv = mapped_column(TSVECTOR, Computed("to_tsvector('english', text)", persisted=True))
    embedding = mapped_column(Vector(EMBED_DIM), nullable=True)

    __table_args__ = (Index("ix_kb_chunks_tsv", "tsv", postgresql_using="gin"),)


class KbSourceRole(Base):
    """原文中的机器生成图像解释区间,只能作发现线索,不是原始证据。"""
    __tablename__ = "kb_source_roles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    start: Mapped[int] = mapped_column(Integer)
    end: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(80))
    rule: Mapped[str | None] = mapped_column(Text)


class KbEntity(Base):
    """统一实体表。source: kegg(公共库)| literature(文献规范实体 LIT:*)| mention(未能规范化的文献提及,按类型+名称归并)。"""
    __tablename__ = "kb_entities"
    entity_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    type: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(Text)
    names: Mapped[list] = mapped_column(JSONB, default=list)
    aliases: Mapped[list] = mapped_column(JSONB, default=list)
    search_text: Mapped[str] = mapped_column(Text, default="")        # 小写名称/别名拼接
    formula: Mapped[str | None] = mapped_column(Text)
    organism: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str | None] = mapped_column(String(40))            # mention 实体的链接状态
    record_count: Mapped[int] = mapped_column(Integer, default=0)
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)


class KbEntityLink(Base):
    __tablename__ = "kb_entity_links"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    origin: Mapped[str] = mapped_column(String(20))                   # entity_links | backbone
    record_id: Mapped[str] = mapped_column(String(64), index=True)
    paper_id: Mapped[str | None] = mapped_column(String(200))
    entity_type: Mapped[str] = mapped_column(String(40))
    role: Mapped[str | None] = mapped_column(String(40))
    raw_name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(40))
    canonical_id: Mapped[str | None] = mapped_column(String(120))
    entity_id: Mapped[str | None] = mapped_column(String(120), index=True)  # canonical_id 或 mention 实体
    field_path: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[list] = mapped_column(JSONB, default=list)       # [{start,end,quote}]


class KbAssertion(Base):
    __tablename__ = "kb_assertions"
    edge_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    subject_id: Mapped[str] = mapped_column(String(120), index=True)
    subject_type: Mapped[str | None] = mapped_column(String(40))
    predicate: Mapped[str] = mapped_column(String(80))
    object_id: Mapped[str] = mapped_column(String(120), index=True)
    object_type: Mapped[str | None] = mapped_column(String(40))
    source_db: Mapped[str | None] = mapped_column(String(40))
    source_version: Mapped[str | None] = mapped_column(String(40))
    extraction_method: Mapped[str | None] = mapped_column(String(80))
    evidence_text: Mapped[str | None] = mapped_column(Text)
    validation_status: Mapped[str | None] = mapped_column(String(40))


class KbExperimentLink(Base):
    """对照关联。原文件用 original_record_id(CASE:*)互指,导入时换算到发布记录 ID(可能为空)。"""
    __tablename__ = "kb_experiment_links"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    original_record_id: Mapped[str] = mapped_column(String(64), index=True)
    record_id: Mapped[str | None] = mapped_column(String(64), index=True)
    target_original_id: Mapped[str | None] = mapped_column(String(64))
    target_record_id: Mapped[str | None] = mapped_column(String(64), index=True)
    relation: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str | None] = mapped_column(String(40))
    basis: Mapped[str | None] = mapped_column(Text)
    raw_comparator: Mapped[str | None] = mapped_column(Text)
    candidate_records: Mapped[list] = mapped_column(JSONB, default=list)
