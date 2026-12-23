"""把客户数据包导入 PostgreSQL。幂等:同一包版本已导入时跳过(除非 force)。

不导入 graph/evidence_nodes.jsonl、evidence_edges.jsonl:它们是发布记录字段树的图编码,
与 records/published.jsonl 等价(约 44 MB),记录已整条存入 kb_records.fields。
"""
from __future__ import annotations

import bisect
import datetime as dt
import hashlib
import json
import logging
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from psycopg.types.json import Jsonb
from sqlalchemy import text

from ..config import get_settings
from ..db import engine, init_db
from . import labels as L
from .models import EMBED_DIM

log = logging.getLogger(__name__)

IMPORTER_VERSION = 1  # 导入逻辑变化时加一,触发重新导入
LOCK_KEY = 74120931   # pg_advisory_xact_lock 键,防止并发导入

KB_TABLES = ["kb_chunks", "kb_field_evidence", "kb_records", "kb_papers", "kb_source_roles",
             "kb_entities", "kb_entity_links", "kb_assertions", "kb_experiment_links"]


def _rows(path: Path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def _read_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def package_version(pkg: Path) -> str:
    counts = _read_json(pkg / "COUNTS.json")
    return f"{counts.get('sample_publication_version', 'unknown')}/importer-v{IMPORTER_VERSION}"


def evidence_id(record_id: str, field_path: str, start: int, end: int) -> str:
    return "FE" + hashlib.sha1(f"{record_id}|{field_path}|{start}|{end}".encode()).hexdigest()[:12]


def _ws(s: str | None) -> str:
    return " ".join((s or "").split())


class _Lines:
    """字符偏移 -> 1 起始行号。"""

    def __init__(self, src: str):
        self.nl = [m.start() for m in re.finditer("\n", src)]

    def line_of(self, offset: int) -> int:
        return bisect.bisect_left(self.nl, offset) + 1

    @property
    def total(self) -> int:
        return len(self.nl) + 1


def _merge(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for s, e in sorted(ranges):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def _overlap(ranges: list[tuple[int, int]], starts: list[int], s: int, e: int) -> int:
    """ranges 已合并且按起点排序。返回 [s,e) 与其重叠的字符数。"""
    total = 0
    i = max(bisect.bisect_right(starts, s) - 1, 0)
    while i < len(ranges) and ranges[i][0] < e:
        rs, re_ = ranges[i]
        total += max(0, min(e, re_) - max(s, rs))
        i += 1
    return total


_ABBR = re.compile(r"^([A-Z])\.\s*([a-z][\w-]*)(.*)$")
_GENUS = re.compile(r"^([A-Z][a-z]+)\s+([a-z][\w.-]*)")


def _host_grouper(hosts: list[str], canon_names: list[str], aliases: dict[str, str]):
    """宿主名分组:别名表 -> 缩写展开(E. coli -> Escherichia coli)-> 取"属 种"两词。"""
    full = set(canon_names)
    for h in hosts:
        m = _GENUS.match(h)
        if m:
            full.add(f"{m.group(1)} {m.group(2)}")
    by_abbr: dict[tuple[str, str], set[str]] = defaultdict(set)
    for f in full:
        m = _GENUS.match(f)
        if m:
            by_abbr[(m.group(1)[0], m.group(2))].add(f"{m.group(1)} {m.group(2)}")

    def group(h: str | None) -> str | None:
        if not h:
            return None
        h = h.strip()
        if h.lower() in aliases:
            return aliases[h.lower()]
        m = _ABBR.match(h)
        if m:
            cands = by_abbr.get((m.group(1), m.group(2)))
            if cands and len(cands) == 1:
                return next(iter(cands))
            return h
        m = _GENUS.match(h)
        if m and m.group(2) not in ("sp.", "spp."):
            return f"{m.group(1)} {m.group(2)}"
        return h

    return group


def _product_group(p: str | None) -> str | None:
    if not p:
        return None
    g = re.sub(r"\s*\([^)]*\)\s*$", "", p.strip())  # 去掉末尾括号缩写
    return g or p.strip()


def _outline(src: str, lines: _Lines, limit: int = 800) -> list[dict]:
    out = []
    for m in re.finditer(r"(?m)^(#{1,6})[ \t]+(.+?)[ \t]*\r?$", src):
        out.append({"level": len(m.group(1)), "title": m.group(2)[:200], "line": lines.line_of(m.start()), "start": m.start()})
        if len(out) >= limit:
            break
    return out


def _copy(raw, table: str, cols: list[str], rows: list[tuple]) -> None:
    with raw.cursor() as cur:
        with cur.copy(f"COPY {table} ({', '.join(chr(34) + c + chr(34) for c in cols)}) FROM STDIN") as cp:
            for r in rows:
                cp.write_row(r)


def _vec_text(v: np.ndarray) -> str:
    return "[" + ",".join(np.char.mod("%.7g", v)) + "]"


def init_kb_tables() -> None:
    """优先调用全局 init_db();失败时(例如内嵌 PostgreSQL 缺 pg_trgm)只建 vector 扩展和 kb_ 表。"""
    try:
        init_db()
        return
    except Exception as e:  # noqa: BLE001
        log.warning("init_db() 失败,只建知识库表:%s", str(e).splitlines()[0])
    from ..db import Base
    from . import models as _m  # noqa: F401

    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine, tables=[t for n, t in Base.metadata.tables.items() if n.startswith("kb_")])


def import_package(package_dir: Path | None = None, *, force: bool = False) -> dict:
    """导入整个数据包,返回计数摘要。"""
    t0 = time.perf_counter()
    pkg = Path(package_dir or get_settings().kb_package_dir)
    if not (pkg / "papers.jsonl").exists():
        raise FileNotFoundError(f"找不到知识库数据包:{pkg}")
    version = package_version(pkg)
    init_kb_tables()

    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
        cur_ver = conn.execute(text("SELECT value FROM kb_meta WHERE key='package_version'")).scalar()
        if cur_ver == version and not force:
            summary = conn.execute(text("SELECT value FROM kb_meta WHERE key='import_summary'")).scalar() or {}
            return {**summary, "skipped": True, "package_version": version}

        conn.execute(text("TRUNCATE " + ", ".join(KB_TABLES) + " RESTART IDENTITY"))
        conn.execute(text("DELETE FROM kb_meta WHERE key NOT IN ('vector_check')"))
        raw = conn.connection.driver_connection
        summary = _do_import(pkg, raw)
        summary["package_version"] = version
        summary["seconds"] = round(time.perf_counter() - t0, 1)
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        meta = {
            "package_version": version,
            "package_dir": str(pkg),
            "imported_at": now,
            "import_summary": summary,
            "export_metadata": _read_json(pkg / "EXPORT_METADATA.json"),
            "package_counts": _read_json(pkg / "COUNTS.json"),
            "embedding_profile": _read_json(pkg / "retrieval" / "embedding_profile.json"),
        }
        for k, v in meta.items():
            conn.execute(text("INSERT INTO kb_meta(key, value, updated_at) VALUES (:k, CAST(:v AS jsonb), now()) "
                              "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()"),
                         {"k": k, "v": json.dumps(v, ensure_ascii=False)})
    with engine.connect() as conn:  # 大批量写入后更新统计信息
        conn.execution_options(isolation_level="AUTOCOMMIT").execute(text("ANALYZE kb_chunks, kb_records, kb_field_evidence"))
    summary["seconds"] = round(time.perf_counter() - t0, 1)
    log.info("知识库导入完成:%s", summary)
    return summary


def _do_import(pkg: Path, raw) -> dict:
    # ---------- 论文与原文 ----------
    papers = list(_rows(pkg / "papers.jsonl"))
    by_pid = {p["paper_id"]: p for p in papers}
    sources: dict[str, str] = {}
    lines: dict[str, _Lines] = {}
    sha_fail = []
    paper_rows = []
    for p in papers:
        cid = p["article_case_id"]
        path = pkg / p["source_path"]
        b = path.read_bytes()
        sha_ok = hashlib.sha256(b).hexdigest() == p.get("source_sha256")
        if not sha_ok:
            sha_fail.append(cid)
        with open(path, encoding="utf-8", newline="") as f:
            src = f.read()
        sources[cid] = src
        lines[cid] = _Lines(src)
        bundle_path = pkg / (p.get("source_bundle_manifest") or f"sources/{cid}/source_bundle.json")
        assets = []
        if bundle_path.exists():
            for a in _read_json(bundle_path).get("assets", []):
                assets.append({"kind": a.get("kind"), "pdf_page": a.get("pdf_page"), "start": a.get("start"),
                               "end": a.get("end"), "asset_path": a.get("asset_path")})
        extra = {k: v for k, v in p.items() if k not in {
            "article_case_id", "paper_id", "title", "source_kind", "source_path", "source_sha256",
            "source_chars", "license_basis", "license_url", "published_records", "retrieval_chunks"}}
        paper_rows.append((cid, p["paper_id"], p.get("title") or "", p.get("source_kind"), p.get("source_path"),
                           p.get("source_sha256"), sha_ok, len(src), lines[cid].total, p.get("license_basis"),
                           p.get("license_url"), int(p.get("published_records") or 0), int(p.get("retrieval_chunks") or 0),
                           Jsonb(assets), Jsonb(_outline(src, lines[cid])), Jsonb(extra), src))
    _copy(raw, "kb_papers", ["case_id", "paper_id", "title", "source_kind", "source_path", "source_sha256", "sha_ok",
                             "source_chars", "total_lines", "license_basis", "license_url", "published_records",
                             "retrieval_chunks", "assets", "outline", "extra", "source_text"], paper_rows)

    def case_of(paper_id: str | None) -> str | None:
        p = by_pid.get(paper_id or "")
        return p["article_case_id"] if p else None

    # ---------- 生成解释区间 ----------
    gen: dict[str, list[tuple[int, int]]] = defaultdict(list)
    role_rows = []
    for a in _rows(pkg / "source_role_annotations.jsonl"):
        cid = case_of(a.get("paper_id"))
        if not cid:
            continue
        gen[cid].append((a["start"], a["end"]))
        role_rows.append((cid, a["start"], a["end"], a.get("role") or "", a.get("rule")))
    _copy(raw, "kb_source_roles", ["case_id", "start", "end", "role", "rule"], role_rows)
    gen_merged = {c: _merge(r) for c, r in gen.items()}
    gen_starts = {c: [s for s, _ in r] for c, r in gen_merged.items()}

    def gen_overlap(cid: str, s: int, e: int) -> int:
        if cid not in gen_merged or e <= s:
            return 0
        return _overlap(gen_merged[cid], gen_starts[cid], s, e)

    # ---------- 实体规范化辅助 ----------
    norm = _read_json(pkg / "schema" / "entity_normalization.json") if (pkg / "schema" / "entity_normalization.json").exists() else {}
    host_alias = {}
    for h in norm.get("hosts", []):
        for a in [h.get("canonical_name"), *(h.get("aliases") or [])]:
            if a:
                host_alias[a.lower()] = h["canonical_name"]
    compound_alias = {c["canonical_id"]: c.get("aliases") or [] for c in norm.get("compounds", [])}
    public_entities = list(_rows(pkg / "graph" / "public_entities.jsonl"))
    canon_name = {e["id"]: e.get("name") for e in public_entities}

    # ---------- 记录 ----------
    records = list(_rows(pkg / "records" / "published.jsonl"))
    crosswalk = {c["record_id"]: c.get("graph_anchor_id") for c in _rows(pkg / "graph" / "record_crosswalk.jsonl")}
    all_hosts = [((r["fields"].get("biological_context") or {}).get("host") or {}).get("organism") for r in records]
    org_canon = [e["name"] for e in public_entities if e.get("type") == "Organism" and e.get("name")]
    host_group = _host_grouper([h for h in all_hosts if h], org_canon, host_alias)

    main_cols = {"record_id", "original_record_id", "article_case_id", "paper_id", "fields", "field_evidence",
                 "field_support_status", "field_missing_reasons", "experiment_contract", "evidence_coverage",
                 "provenance", "raw_pointer", "strain_scope_id", "record_completeness", "scientific_review_status"}
    rec_rows, fe_rows = [], []
    fe_fail: list[dict] = []
    fe_ids: set[str] = set()
    orig_to_rec: dict[str, str] = {}
    for r in records:
        rid = r["record_id"]
        cid = r.get("article_case_id") or case_of(r.get("paper_id"))
        f = r.get("fields") or {}
        bc = f.get("biological_context") or {}
        host = (bc.get("host") or {}).get("organism")
        strain = (bc.get("host") or {}).get("strain")
        product = (bc.get("target_product") or {}).get("compound_name")
        mods = f.get("genetic_modifications") or []
        genes = [m.get("gene_name") for m in mods if isinstance(m, dict) and m.get("gene_name")]
        ops = [m.get("operation") for m in mods if isinstance(m, dict) and m.get("operation")]
        leaves = list(L.iter_leaves(f))
        known = [(p, v) for p, v in leaves if L.is_known(v)]
        quotes = " ".join((e.get("quote") or "") for e in r.get("field_evidence") or [])
        search = " | ".join(str(x) for x in [host, host_group(host), strain, product, *genes, *ops,
                                              *(str(v) for _, v in known), quotes] if x).lower()
        if r.get("original_record_id"):
            orig_to_rec[r["original_record_id"]] = rid
        rec_rows.append((
            rid, r.get("original_record_id"), cid, r.get("paper_id"), host, host_group(host), strain, product,
            _product_group(product), " | ".join(genes), " | ".join(ops), search, len(known), len(leaves),
            len(r.get("field_evidence") or []), r.get("record_completeness"), r.get("scientific_review_status"),
            Jsonb((r.get("experiment_contract") or {}).get("missing_critical_fields") or []), Jsonb(L.coverage_of(f)),
            Jsonb(f), Jsonb(r.get("field_support_status") or {}), Jsonb(r.get("field_missing_reasons") or {}),
            Jsonb(r.get("experiment_contract") or {}), Jsonb(r.get("evidence_coverage") or {}),
            Jsonb(r.get("provenance") or {}), r.get("raw_pointer"), r.get("strain_scope_id"), crosswalk.get(rid),
            Jsonb({k: v for k, v in r.items() if k not in main_cols}),
        ))
        src = sources.get(cid, "")
        for e in r.get("field_evidence") or []:
            s, en = int(e["start"]), int(e["end"])
            eid = evidence_id(rid, e.get("field_path") or "", s, en)
            if eid in fe_ids:  # 同记录同字段同区间重复出现时只保留一条
                continue
            fe_ids.add(eid)
            sl = src[s:en]
            ok = sl == e.get("quote") or _ws(sl) == _ws(e.get("quote"))
            if not ok:
                fe_fail.append({"evidence_id": eid, "record_id": rid, "field_path": e.get("field_path")})
            loc = e.get("original_source_location") or {}
            fe_rows.append((eid, rid, cid, r.get("paper_id"), e.get("field_path") or "", s, en, e.get("line_start"),
                            e.get("line_end"), e.get("quote"), e.get("raw_quote"), loc.get("kind"), loc.get("pdf_page"),
                            loc.get("asset_path"), e.get("alignment_method"), e.get("match_group"), ok,
                            gen_overlap(cid, s, en) > 0))
    _copy(raw, "kb_records", ["record_id", "original_record_id", "case_id", "paper_id", "host", "host_group", "strain",
                              "product", "product_group", "genes_text", "operations_text", "search_text", "known_count",
                              "total_leaf_count", "evidence_count", "completeness", "review_status", "missing_critical",
                              "coverage", "fields", "field_support_status", "field_missing_reasons",
                              "experiment_contract", "evidence_coverage", "provenance", "raw_pointer",
                              "strain_scope_id", "graph_anchor_id", "extra"], rec_rows)
    _copy(raw, "kb_field_evidence", ["evidence_id", "record_id", "case_id", "paper_id", "field_path", "start", "end",
                                     "line_start", "line_end", "quote", "raw_quote", "source_kind", "pdf_page",
                                     "asset_path", "alignment_method", "match_group", "verified", "generated_hint"],
          fe_rows)

    # ---------- 检索块与向量 ----------
    emb = np.load(pkg / "retrieval" / "embeddings.npy", allow_pickle=False)
    vrows = {v["rag_chunk_id"]: v for v in _rows(pkg / "retrieval" / "vector_rows.jsonl")}
    chunk_rows = []
    vec_loaded = vec_hash_mismatch = 0
    gen_chunks = 0
    ctypes: Counter = Counter()
    for c in _rows(pkg / "retrieval" / "rag_chunks.jsonl"):
        md = c.get("metadata") or {}
        cid = md.get("article_case_id") or case_of(md.get("paper_id"))
        ivs = [(int(i["start"]), int(i["end"])) for i in md.get("source_intervals") or []]
        assets = md.get("source_assets") or []
        start = min((s for s, _ in ivs), default=None)
        end = max((e for _, e in ivs), default=None)
        ln = lines.get(cid)
        line_start = md.get("line_start") or (ln.line_of(start) if ln and start is not None else None)
        line_end = ln.line_of(max(end - 1, 0)) if ln and end is not None else None
        rid = md.get("record_id") if c.get("chunk_type") == "experiment_summary" else None
        if c.get("chunk_type") == "experiment_summary" and not rid:
            rid = c.get("source_record_id")
        ratio = 0.0
        if c.get("chunk_type") == "source_passage" and ivs:
            merged = _merge(ivs)
            covered = sum(e - s for s, e in merged)
            ratio = sum(gen_overlap(cid, s, e) for s, e in merged) / covered if covered else 0.0
        hint = ratio >= 0.5  # 过半内容为生成解释时标记(仍可检索,降权)
        gen_chunks += hint
        vec = None
        v = vrows.get(c["rag_chunk_id"])
        if v is not None:
            if v.get("chunk_hash") == c.get("chunk_hash"):
                vec = _vec_text(emb[v["row"]])
                vec_loaded += 1
            else:
                vec_hash_mismatch += 1
        ctypes[c.get("chunk_type")] += 1
        pdf_page = next((a.get("pdf_page") for a in assets if a.get("pdf_page") is not None), None)
        slim = [{"kind": a.get("kind"), "pdf_page": a.get("pdf_page"), "asset_path": a.get("asset_path"),
                 "asset_line_start": a.get("asset_line_start"), "asset_line_end": a.get("asset_line_end")} for a in assets]
        chunk_rows.append((c["rag_chunk_id"], c.get("chunk_type"), cid, md.get("paper_id"), rid, c.get("chunk_text") or "",
                           c.get("chunk_hash"), start, end, line_start, line_end,
                           Jsonb([{"start": s, "end": e} for s, e in ivs]), assets[0].get("kind") if assets else None,
                           pdf_page, Jsonb(slim), round(ratio, 4), hint, vec))
    _copy(raw, "kb_chunks", ["chunk_id", "chunk_type", "case_id", "paper_id", "record_id", "text", "chunk_hash", "start",
                             "end", "line_start", "line_end", "intervals", "source_kind", "pdf_page", "assets",
                             "generated_ratio", "generated_hint", "embedding"], chunk_rows)

    # ---------- 实体 ----------
    links = list(_rows(pkg / "records" / "entity_links.jsonl"))
    backbone = list(_rows(pkg / "graph" / "backbone_mentions.jsonl"))
    ent_rows: dict[str, list] = {}
    for e in public_entities:
        names = [n for n in dict.fromkeys(e.get("names") or []) if n]
        aliases = [a for a in dict.fromkeys((e.get("aliases") or []) + compound_alias.get(e["id"], [])) if a]
        src_kind = "literature" if e["id"].startswith("LIT:") else "kegg"
        extra = {k: v for k, v in e.items() if k not in {"id", "type", "name", "names", "aliases", "formula", "organism"} and v}
        ent_rows[e["id"]] = [e["id"], e.get("type") or "", e.get("name") or e["id"], names, aliases,
                             e.get("formula"), e.get("organism"), src_kind, None, set(), extra]
    link_rows = []
    for origin, items in (("entity_links", links), ("backbone", backbone)):
        for l in items:
            eid = l.get("canonical_id")
            if not eid or eid not in ent_rows:
                # 未能规范化的提及:按 类型+名称 归并为 mention 实体,不臆造身份
                nm = (l.get("raw_name") or "").strip()
                if not nm:
                    eid = None
                else:
                    key = f"{l.get('entity_type')}|{nm.lower()}"
                    eid = f"MENTION:{l.get('entity_type')}:{hashlib.sha1(key.encode()).hexdigest()[:12]}"
                    if eid not in ent_rows:
                        ent_rows[eid] = [eid, l.get("entity_type") or "", nm, [nm], [], None, None, "mention",
                                         l.get("status"), set(), {}]
            if eid:
                ent_rows[eid][9].add(l["record_id"])
            ev = [{"start": x.get("start"), "end": x.get("end"), "quote": x.get("quote")} for x in l.get("evidence") or []]
            link_rows.append((origin, l["record_id"], l.get("paper_id"), l.get("entity_type") or "", l.get("role"),
                              l.get("raw_name"), l.get("status"), l.get("canonical_id"), eid, l.get("field_path"), Jsonb(ev)))
    _copy(raw, "kb_entity_links", ["origin", "record_id", "paper_id", "entity_type", "role", "raw_name", "status",
                                   "canonical_id", "entity_id", "field_path", "evidence"], link_rows)
    ent_out = []
    for eid, (i, typ, name, names, aliases, formula, organism, src_kind, status, recs, extra) in ent_rows.items():
        st = " | ".join(dict.fromkeys([name, *names, *aliases, i])).lower()
        ent_out.append((i, typ, name, Jsonb(names), Jsonb(aliases), st, formula, organism, src_kind, status,
                        len(recs), Jsonb(extra)))
    _copy(raw, "kb_entities", ["entity_id", "type", "name", "names", "aliases", "search_text", "formula", "organism",
                               "source", "status", "record_count", "extra"], ent_out)

    # ---------- 公共断言 ----------
    asr = []
    for a in _rows(pkg / "graph" / "public_assertions.jsonl"):
        asr.append((a["edge_id"], a["subject_id"], a.get("subject_type"), a.get("predicate") or "", a["object_id"],
                    a.get("object_type"), a.get("source_db"), a.get("source_version"), a.get("extraction_method"),
                    a.get("evidence_text"), a.get("validation_status")))
    _copy(raw, "kb_assertions", ["edge_id", "subject_id", "subject_type", "predicate", "object_id", "object_type",
                                 "source_db", "source_version", "extraction_method", "evidence_text",
                                 "validation_status"], asr)

    # ---------- 对照关联 ----------
    xl = []
    xl_unmapped = 0
    for x in _rows(pkg / "records" / "experiment_links.jsonl"):
        rid = orig_to_rec.get(x["record_id"]) or (x["record_id"] if x["record_id"] in crosswalk else None)
        if rid is None:
            xl_unmapped += 1
        tgt = x.get("target_record_id")
        xl.append((x["record_id"], rid, tgt, orig_to_rec.get(tgt) if tgt else None, x.get("relation"), x.get("status"),
                   x.get("basis"), x.get("raw_comparator"), Jsonb(x.get("candidate_records") or [])))
    _copy(raw, "kb_experiment_links", ["original_record_id", "record_id", "target_original_id", "target_record_id",
                                       "relation", "status", "basis", "raw_comparator", "candidate_records"], xl)

    return {
        "papers": len(papers),
        "published_records": len(records),
        "field_evidence": len(fe_rows),
        "field_evidence_unverified": len(fe_fail),
        "field_evidence_unverified_examples": fe_fail[:10],
        "chunks": len(chunk_rows),
        "chunk_types": dict(ctypes),
        "vectors": vec_loaded,
        "vector_hash_mismatch": vec_hash_mismatch,
        "generated_hint_chunks": gen_chunks,
        "source_role_annotations": len(role_rows),
        "source_sha_failed": sha_fail,
        "public_entities": len(public_entities),
        "entities_total": len(ent_out),
        "entity_links": len(links),
        "backbone_mentions": len(backbone),
        "public_assertions": len(asr),
        "experiment_links": len(xl),
        "experiment_links_unmapped": xl_unmapped,
        "embed_dim": EMBED_DIM,
    }


def is_imported() -> bool:
    with engine.connect() as conn:
        try:
            return conn.execute(text("SELECT count(*) FROM kb_meta WHERE key='package_version'")).scalar() > 0
        except Exception:
            return False


def ensure_imported() -> dict | None:
    """应用启动时调用:建表,知识库为空时导入。失败只记日志,不阻塞启动。"""
    init_kb_tables()
    if is_imported():
        return None
    try:
        return import_package()
    except Exception:
        log.exception("知识库导入失败")
        return None
