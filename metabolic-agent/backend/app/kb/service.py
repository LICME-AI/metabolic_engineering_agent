"""知识库查询接口。全部返回可 JSON 序列化的 dict/list;空值保持 None,不补 0、不猜测。"""
from __future__ import annotations

import bisect
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings

from . import embed
from . import labels as L
from .dataset import routed

try:  # 中文→英文术语扩展(可选模块)
    from .glossary import expand as _glossary_expand  # type: ignore
except Exception:  # noqa: BLE001
    _glossary_expand = None

RRF_K = 60
GENERATED_PENALTY = 0.5   # 生成解释块降权系数
WINDOW_CAP = 12000
_CJK = re.compile(r"[㐀-鿿]")
_STOP = {"the", "a", "an", "of", "in", "on", "and", "or", "to", "for", "with", "by", "is", "are", "was", "were",
         "be", "at", "as", "from", "that", "this", "it", "its", "into", "via", "how", "what", "which", "does", "do"}


# ---------------------------------------------------------------- 工具

def _q(db: Session, sql: str, **params) -> list[dict]:
    return [dict(r._mapping) for r in db.execute(text(sql), params)]


def _one(db: Session, sql: str, **params) -> dict | None:
    r = db.execute(text(sql), params).first()
    return dict(r._mapping) if r else None


def _paper_case(db: Session, key: str | None) -> str | None:
    """case id 或 paper_id -> case id;找不到返回 None。"""
    if not key:
        return None
    r = db.execute(text("SELECT case_id FROM kb_papers WHERE case_id=:k OR paper_id=:k OR lower(paper_id)=lower(:k)"),
                   {"k": key.strip()}).scalar()
    return r


_titles: dict[str, dict[str, tuple[str, str]]] = {}


def _paper_titles(db: Session) -> dict[str, tuple[str, str]]:
    titles = _titles.setdefault(db.info.get('knowledge_schema', 'public'), {})
    if not titles:
        for r in db.execute(text("SELECT case_id, paper_id, title FROM kb_papers")):
            titles[r[0]] = (r[1], r[2])
    return titles


# ---------------------------------------------------------------- 记录卡片

CARD_COLS = ("record_id, case_id, paper_id, host, host_group, strain, product, fields, known_count, total_leaf_count, "
             "completeness, review_status, missing_critical, evidence_count")


def _card(db: Session, r: dict) -> dict:
    f = r.get("fields") or {}
    mods = []
    for m in f.get("genetic_modifications") or []:
        if isinstance(m, dict) and any(L.is_known(v) for _, v in L.iter_leaves({"x": m})):
            mods.append({"gene": m.get("gene_name"), "operation": m.get("operation")})
    meas = []
    for m in f.get("measurements") or []:
        if isinstance(m, dict) and any(L.is_known(v) for _, v in L.iter_leaves({"x": m})):
            meas.append({"parameter": m.get("parameter"), "value": m.get("value"), "unit": m.get("unit"),
                         "time_point": m.get("time_point")})
    pid, title = _paper_titles(db).get(r["case_id"], (r.get("paper_id"), ""))
    return {
        "record_id": r["record_id"], "case_id": r["case_id"], "paper_id": r.get("paper_id") or pid,
        "paper_title": title, "host": r.get("host"), "host_group": r.get("host_group"), "strain": r.get("strain"),
        "product": r.get("product"), "modifications": mods, "measurements": meas,
        "conditions": (f.get("biological_context") or {}).get("culture_conditions") or {},
        "control": (f.get("comparisons") or {}).get("control") or {},
        "_kb_schema": db.info.get('knowledge_schema', 'public'),
        "known_count": r.get("known_count"), "total_leaf_count": r.get("total_leaf_count"),
        "completeness": r.get("completeness"), "review_status": r.get("review_status"),
        "missing_critical": r.get("missing_critical") or [], "evidence_count": r.get("evidence_count"),
    }


def record_brief(record: dict) -> str:
    """只含已知(非空)字段的紧凑纯文本,供 LLM 使用。接受发布记录原文或 RecordDetail。"""
    f = record.get("fields") or {}
    rid = record.get("record_id", "?")
    head = f"Record {rid}"
    paper = record.get("case_id") or record.get("article_case_id")
    if paper or record.get("paper_id"):
        head += f" (paper {paper or ''} {record.get('paper_id') or ''})".replace("  ", " ")
    lines = [head.strip()]
    for path, v in L.iter_leaves(f):
        if L.is_known(v):
            lines.append(f"- {path}: {v}")
    if len(lines) == 1:
        lines.append("- (no known fields)")
    mc = record.get("missing_critical")
    if mc is None:
        mc = (record.get("experiment_contract") or {}).get("missing_critical_fields")
    if mc:
        lines.append("Missing critical fields: " + ", ".join(mc))
    st = record.get("completeness") or record.get("record_completeness")
    rv = record.get("review_status") or record.get("scientific_review_status")
    if st or rv:
        lines.append(f"Status: {st or 'unknown'}; {rv or ''}".rstrip("; "))
    return "\n".join(lines)


# ---------------------------------------------------------------- 概览

@routed
def overview(db: Session) -> dict:
    counts = _one(db, """SELECT (SELECT count(*) FROM kb_papers) papers, (SELECT count(*) FROM kb_records) records,
        (SELECT count(*) FROM kb_chunks) chunks, (SELECT count(*) FROM kb_field_evidence) field_evidence,
        (SELECT count(*) FROM kb_entities) entities, (SELECT count(*) FROM kb_assertions) assertions""") or {}
    ver = db.execute(text("SELECT value FROM kb_meta WHERE key='package_version'")).scalar()
    hosts = _q(db, "SELECT host_group AS name, count(*) AS records FROM kb_records WHERE host_group IS NOT NULL "
                   "GROUP BY 1 ORDER BY 2 DESC, 1")
    products = _q(db, "SELECT product_group AS name, count(*) AS records FROM kb_records WHERE product_group IS NOT NULL "
                      "GROUP BY 1 ORDER BY 2 DESC, 1")
    ops = _q(db, """SELECT m->>'operation' AS name, count(DISTINCT r.record_id) AS records, count(*) AS modifications
        FROM kb_records r, jsonb_array_elements(CASE WHEN jsonb_typeof(r.fields->'genetic_modifications')='array'
             THEN r.fields->'genetic_modifications' ELSE '[]'::jsonb END) m
        WHERE m->>'operation' IS NOT NULL GROUP BY 1 ORDER BY 2 DESC""")
    for o in ops:
        o["label"] = L.OPERATION_LABELS.get(o["name"], o["name"])
    etypes = _q(db, "SELECT type, source, count(*) AS count FROM kb_entities GROUP BY 1, 2 ORDER BY 3 DESC")
    total = counts.get("records") or 0
    cov = []
    for key, label, _ in L.COVERAGE_GROUPS:
        known = db.execute(text("SELECT count(*) FROM kb_records WHERE (coverage->>:k)::boolean"), {"k": key}).scalar()
        cov.append({"group": key, "label": label, "known": known, "total": total})
    dataset = db.execute(text("SELECT value FROM kb_meta WHERE key='demo_manifest'")).scalar()
    return {"counts": counts, "package_version": ver, "vector_status": embed.vector_status(db), "dataset": dataset,
            "papers": list_papers(db), "hosts": hosts, "products": products, "operations": ops,
            "entity_types": etypes, "field_coverage": cov}


@routed
def list_papers(db: Session) -> list[dict]:
    return _q(db, """SELECT p.case_id, p.paper_id, p.title, p.source_kind, p.source_chars, p.total_lines, p.sha_ok,
        p.license_url, (SELECT count(*) FROM kb_records r WHERE r.case_id=p.case_id) AS records,
        (SELECT count(*) FROM kb_chunks c WHERE c.case_id=p.case_id) AS chunks,
        (SELECT count(*) FROM kb_field_evidence e WHERE e.case_id=p.case_id) AS evidence,
        ARRAY(SELECT DISTINCT r.host_group FROM kb_records r WHERE r.case_id=p.case_id AND r.host_group IS NOT NULL ORDER BY 1) AS hosts,
        ARRAY(SELECT DISTINCT r.product_group FROM kb_records r WHERE r.case_id=p.case_id AND r.product_group IS NOT NULL ORDER BY 1) AS products
        FROM kb_papers p ORDER BY p.case_id""")


@routed
def facets(db: Session) -> dict:
    ops = _q(db, """SELECT m->>'operation' AS name, count(DISTINCT r.record_id) AS records
        FROM kb_records r, jsonb_array_elements(CASE WHEN jsonb_typeof(r.fields->'genetic_modifications')='array'
             THEN r.fields->'genetic_modifications' ELSE '[]'::jsonb END) m
        WHERE m->>'operation' IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1""")
    for o in ops:
        o["label"] = L.OPERATION_LABELS.get(o["name"], o["name"])
    return {
        "operations": ops,
        "hosts": _q(db, "SELECT host_group AS name, count(*) AS records FROM kb_records WHERE host_group IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1"),
        "products": _q(db, "SELECT product_group AS name, count(*) AS records FROM kb_records WHERE product_group IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1"),
        "papers": _q(db, "SELECT case_id, paper_id, title, (SELECT count(*) FROM kb_records r WHERE r.case_id=p.case_id) AS records FROM kb_papers p ORDER BY case_id"),
    }


# ---------------------------------------------------------------- 检索

def _expand(query: str) -> tuple[list[str], list[str]]:
    """返回 (英文词, 基因/菌株样式的原样词)。中文部分经术语表扩展。"""
    q = query or ""
    phrases: list[str] = []
    if _CJK.search(q) and _glossary_expand is not None:
        try:
            phrases.extend(_glossary_expand(q))
        except Exception:  # noqa: BLE001
            pass
    ascii_part = _CJK.sub(" ", q)
    raw_tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-_'.]*[A-Za-z0-9]|[A-Za-z0-9]", ascii_part)
    exact = [t for t in raw_tokens if re.search(r"\d", t) and re.search(r"[A-Za-z]", t)
             or (t.isupper() and len(t) >= 3)]
    words: list[str] = []
    for ph in [ascii_part, *phrases]:
        for w in re.findall(r"[A-Za-z0-9]+", ph):
            lw = w.lower()
            if lw not in _STOP and lw not in words and (len(lw) > 1 or lw.isdigit()):
                words.append(lw)
    return words, list(dict.fromkeys(exact))


def _filters(paper_case: str | None, chunk_type: str | None) -> tuple[str, dict]:
    sql, p = "", {}
    if paper_case:
        sql += " AND c.case_id = :case"
        p["case"] = paper_case
    if chunk_type:
        sql += " AND c.chunk_type = :ctype"
        p["ctype"] = chunk_type
    return sql, p


def _text_channel(db: Session, words: list[str], exact: list[str], fsql: str, fp: dict, limit: int) -> list[tuple[str, float]]:
    if not words and not exact:
        return []
    params = dict(fp)
    conds, score = [], []
    if words:
        params["tq"] = " | ".join("'" + w.replace("'", "") + "'" for w in words)
        conds.append("c.tsv @@ q.query")
        score.append("ts_rank_cd(c.tsv, q.query, 32)")
    for i, t in enumerate(exact[:8]):
        params[f"rx{i}"] = r"\m" + re.escape(t) + r"\M"
        conds.append(f"c.text ~* :rx{i}")
        score.append(f"(CASE WHEN c.text ~* :rx{i} THEN 0.5 ELSE 0 END)")
    qexpr = "to_tsquery('english', :tq)" if words else "NULL::tsquery"
    sql = f"""SELECT c.chunk_id, ({' + '.join(score)}) * (CASE WHEN c.generated_hint THEN {GENERATED_PENALTY} ELSE 1 END) AS s
        FROM kb_chunks c, (SELECT {qexpr} AS query) q
        WHERE ({' OR '.join(conds)}) {fsql} ORDER BY s DESC, c.chunk_id LIMIT :lim"""
    params["lim"] = limit
    return [(r[0], float(r[1])) for r in db.execute(text(sql), params)]


def _vector_channel(db: Session, vec: list[float], fsql: str, fp: dict, limit: int) -> list[tuple[str, float]]:
    params = {**fp, "v": "[" + ",".join(f"{x:.7g}" for x in vec) + "]", "lim": limit}
    sql = f"""SELECT c.chunk_id, 1 - (c.embedding <=> CAST(:v AS vector)) AS s FROM kb_chunks c
        WHERE c.embedding IS NOT NULL {fsql} ORDER BY c.embedding <=> CAST(:v AS vector) LIMIT :lim"""
    return [(r[0], float(r[1])) for r in db.execute(text(sql), params)]


def _snippet(txt: str, terms: list[str], width: int = 240) -> str:
    low = txt.lower()
    pos = -1
    for t in terms:
        i = low.find(t.lower())
        if i >= 0 and (pos < 0 or i < pos):
            pos = i
    if pos < 0:
        s = txt[:width]
        return s + ("…" if len(txt) > width else "")
    a = max(0, pos - width // 3)
    b = min(len(txt), a + width)
    return ("…" if a else "") + txt[a:b].replace("\n", " ") + ("…" if b < len(txt) else "")


@routed
def search_chunks(db: Session, query: str, *, top_k: int = 8, paper: str | None = None,
                  chunk_type: str | None = None, use_vector: bool = True) -> dict:
    top_k = max(1, min(int(top_k or 8), 50))
    words, exact = _expand(query)
    used = {"text": False, "vector": False, "rerank": False}
    case = _paper_case(db, paper) if paper else None
    if paper and not case:
        return {"hits": [], "used": used, "query_terms": words + [e for e in exact if e.lower() not in words]}
    if chunk_type not in (None, "", "source_passage", "experiment_summary"):
        chunk_type = None
    fsql, fp = _filters(case, chunk_type or None)
    pool = max(50, top_k * 4)

    text_hits = _text_channel(db, words, exact, fsql, fp, pool)
    used["text"] = bool(words or exact)
    vec_hits: list[tuple[str, float]] = []
    if use_vector and get_settings().kb_vector_enabled and (query or "").strip() and embed.vector_status(db) == "ok":
        v = embed.embed_query(query)
        if v:
            vec_hits = _vector_channel(db, v, fsql, fp, pool)
            used["vector"] = True

    ranks: dict[str, dict] = {}
    for ch, hits in (("text", text_hits), ("vector", vec_hits)):
        for i, (cid, _) in enumerate(hits, 1):
            ranks.setdefault(cid, {"text": None, "vector": None})[ch] = i
    if not ranks:
        return {"hits": [], "used": used, "query_terms": words + [e for e in exact if e.lower() not in words]}
    ids = list(ranks)
    rows = {r["chunk_id"]: r for r in _q(db, """SELECT chunk_id, chunk_type, case_id, paper_id, record_id, text,
        start, "end", line_start, line_end, source_kind, pdf_page, generated_hint FROM kb_chunks
        WHERE chunk_id = ANY(:ids)""", ids=ids)}
    scores = {}
    for cid, rk in ranks.items():
        s = sum(1.0 / (RRF_K + r) for r in rk.values() if r)
        if rows.get(cid, {}).get("generated_hint"):
            s *= GENERATED_PENALTY
        scores[cid] = s
    order = sorted(scores, key=lambda c: (-scores[c], c))

    # 实验摘要块用记录的紧凑文本替换原 JSON 文本
    rec_ids = [rows[c]["record_id"] for c in order[:max(30, top_k)] if rows.get(c, {}).get("record_id")]
    briefs = {}
    if rec_ids:
        for r in _q(db, "SELECT record_id, case_id, paper_id, fields, missing_critical, completeness, review_status "
                        "FROM kb_records WHERE record_id = ANY(:ids)", ids=rec_ids):
            briefs[r["record_id"]] = record_brief(r)

    def display_text(cid: str) -> str:
        r = rows[cid]
        if r["chunk_type"] == "experiment_summary" and r.get("record_id") in briefs:
            return briefs[r["record_id"]]
        return r["text"]

    if used["vector"] and len(order) > 1:
        head = order[:30]
        idx = embed.rerank(query, [display_text(c)[:2000] for c in head])
        if idx:
            seen = [head[i] for i in idx]
            order = seen + [c for c in head if c not in seen] + order[30:]
            used["rerank"] = True

    titles = _paper_titles(db)
    terms = words + exact
    hits = []
    for cid in order[:top_k]:
        r = rows.get(cid)
        if not r:
            continue
        txt = display_text(cid)
        hits.append({
            "chunk_id": cid, "chunk_type": r["chunk_type"], "paper_id": r["paper_id"], "case_id": r["case_id"],
            "paper_title": titles.get(r["case_id"], ("", ""))[1], "record_id": r["record_id"], "text": txt,
            "snippet": _snippet(txt, terms), "score": round(scores[cid], 6), "ranks": ranks[cid],
            "start": r["start"], "end": r["end"], "line_start": r["line_start"], "line_end": r["line_end"],
            "source_kind": r["source_kind"], "pdf_page": r["pdf_page"], "generated_hint": bool(r["generated_hint"]),
        })
    return {"hits": hits, "used": used, "query_terms": words + [e for e in exact if e.lower() not in words]}


# ---------------------------------------------------------------- 记录

@routed
def list_records(db: Session, *, q: str | None = None, paper: str | None = None, host: str | None = None,
                 product: str | None = None, gene: str | None = None, operation: str | None = None,
                 offset: int = 0, limit: int = 20) -> dict:
    where, p = ["1=1"], {}
    if operation:       # 干预方式:改造操作里有这一类的记录
        where.append("""EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(fields->'genetic_modifications')='array'
            THEN fields->'genetic_modifications' ELSE '[]'::jsonb END) m WHERE m->>'operation' = :op)""")
        p["op"] = operation.strip()
    if paper:
        case = _paper_case(db, paper)
        if not case:
            return {"total": 0, "items": []}
        where.append("case_id = :case")
        p["case"] = case
    if host:
        where.append("(host ILIKE :host OR host_group ILIKE :host OR strain ILIKE :host)")
        p["host"] = f"%{host.strip()}%"
    if product:
        where.append("(product ILIKE :prod OR product_group ILIKE :prod)")
        p["prod"] = f"%{product.strip()}%"
    if gene:
        where.append("genes_text ILIKE :gene")
        p["gene"] = f"%{gene.strip()}%"
    if q and q.strip():
        words, exact = _expand(q)
        terms = [q.strip().lower()] if not _CJK.search(q) else []
        terms += exact + words
        terms = [t.lower() for t in dict.fromkeys(terms) if t]
        if terms:
            ors = []
            for i, t in enumerate(terms[:12]):
                p[f"t{i}"] = f"%{t}%"
                ors.append(f"search_text LIKE :t{i}")
            where.append("(" + " OR ".join(ors) + ")")
        else:
            return {"total": 0, "items": []}
    w = " AND ".join(where)
    total = db.execute(text(f"SELECT count(*) FROM kb_records WHERE {w}"), p).scalar()
    p.update(off=max(0, int(offset)), lim=max(1, min(int(limit), 200)))
    rows = _q(db, f"SELECT {CARD_COLS} FROM kb_records WHERE {w} "
                  "ORDER BY case_id, known_count DESC, record_id OFFSET :off LIMIT :lim", **p)
    return {"total": total, "items": [_card(db, r) for r in rows]}


def _evidence_rows(db: Session, record_id: str) -> list[dict]:
    return _q(db, """SELECT evidence_id, field_path, quote, start, "end", line_start, line_end, source_kind, pdf_page,
        verified, generated_hint FROM kb_field_evidence WHERE record_id=:r ORDER BY start""", r=record_id)


@routed
def get_record(db: Session, record_id: str) -> dict | None:
    r = _one(db, f"""SELECT {CARD_COLS}, field_support_status, field_missing_reasons, experiment_contract,
        evidence_coverage, raw_pointer, graph_anchor_id, original_record_id, strain_scope_id
        FROM kb_records WHERE record_id=:r OR original_record_id=:r""", r=record_id)
    if not r:
        return None
    rid = r["record_id"]
    card = _card(db, r)
    evs = _evidence_rows(db, rid)
    by_path: dict[str, list] = {}
    for e in evs:
        by_path.setdefault(e["field_path"], []).append(
            {k: e[k] for k in ("evidence_id", "quote", "start", "end", "line_start", "line_end", "source_kind",
                               "pdf_page", "verified", "generated_hint")})
    missing = r.get("field_missing_reasons") or {}
    rows = []
    for path, v in L.iter_leaves(r["fields"]):
        if not L.is_known(v):
            continue
        ev = list(by_path.get(path, []))
        if not ev:  # 证据挂在父路径上的情况
            for ep, items in by_path.items():
                if path.startswith(ep + ".") or path.startswith(ep + "["):
                    ev.extend(items)
        rows.append({"path": path, "label": L.label_for(path), "value": v, "status": "supported",
                     "missing_reason": None, "evidence": ev})
    for path in r.get("missing_critical") or []:
        rows.append({"path": path, "label": L.label_for(path), "value": None, "status": "missing",
                     "missing_reason": missing.get(path), "evidence": []})
    links = _q(db, """SELECT relation, status, basis, raw_comparator, original_record_id, record_id,
        target_original_id, target_record_id, candidate_records FROM kb_experiment_links
        WHERE record_id=:r OR target_record_id=:r OR original_record_id=:o OR target_original_id=:o""",
               r=rid, o=r.get("original_record_id") or "")
    for l in links:
        l["direction"] = "out" if l["record_id"] == rid or l["original_record_id"] == r.get("original_record_id") else "in"
    ents = _q(db, """SELECT DISTINCT l.entity_type, l.role, l.raw_name, l.status, l.canonical_id, l.entity_id,
        l.field_path, e.name AS entity_name, e.source AS entity_source
        FROM kb_entity_links l LEFT JOIN kb_entities e ON e.entity_id=l.entity_id
        WHERE l.record_id=:r ORDER BY l.field_path""", r=rid)
    return {**card, "fields": r["fields"], "rows": rows, "links": links, "entities": ents,
            "field_support_status": r.get("field_support_status") or {}, "field_missing_reasons": missing,
            "experiment_contract": r.get("experiment_contract") or {}, "raw_pointer": r.get("raw_pointer"),
            "graph_anchor_id": r.get("graph_anchor_id"), "original_record_id": r.get("original_record_id"),
            "strain_scope_id": r.get("strain_scope_id")}


# ---------------------------------------------------------------- 论文与原文

@routed
def get_paper(db: Session, key: str) -> dict | None:
    case = _paper_case(db, key)
    if not case:
        return None
    p = _one(db, """SELECT case_id, paper_id, title, source_kind, source_path, source_sha256, sha_ok, source_chars,
        total_lines, license_basis, license_url, assets, outline FROM kb_papers WHERE case_id=:c""", c=case)
    recs = _q(db, f"SELECT {CARD_COLS} FROM kb_records WHERE case_id=:c ORDER BY known_count DESC, record_id", c=case)
    p["records"] = [_card(db, r) for r in recs]
    p["record_count"] = len(recs)
    p["chunks"] = db.execute(text("SELECT count(*) FROM kb_chunks WHERE case_id=:c"), {"c": case}).scalar()
    p["generated_ranges"] = db.execute(text("SELECT count(*) FROM kb_source_roles WHERE case_id=:c"), {"c": case}).scalar()
    return p


_src_cache: dict[tuple[str, str], tuple[str, list[int]]] = {}


def _source(db: Session, case: str) -> tuple[str, list[int]]:
    key = (db.info.get('knowledge_schema', 'public'), case)
    if key not in _src_cache:
        t = db.execute(text("SELECT source_text FROM kb_papers WHERE case_id=:c"), {"c": case}).scalar() or ""
        _src_cache[key] = (t, [m.start() for m in re.finditer("\n", t)])
    return _src_cache[key]


@routed
def read_source(db: Session, paper: str, *, start: int | None = None, end: int | None = None,
                line_from: int | None = None, line_to: int | None = None, pad: int = 300) -> dict | None:
    case = _paper_case(db, paper)
    if not case:
        return None
    src, nl = _source(db, case)
    n = len(src)
    total_lines = len(nl) + 1

    def line_off(line: int) -> int:  # 第 line 行起点(1 起始)
        line = max(1, min(line, total_lines))
        return 0 if line == 1 else nl[line - 2] + 1

    focus = None
    if start is not None or end is not None:
        s = max(0, min(int(start if start is not None else end), n))
        e = max(s, min(int(end if end is not None else s), n))
        focus = {"start": s, "end": e}
        pad = max(0, int(pad))
        ws, we = max(0, s - pad), min(n, e + pad)
    elif line_from is not None or line_to is not None:
        lf = int(line_from if line_from is not None else line_to)
        lt = int(line_to if line_to is not None else lf)
        ws = line_off(lf)
        we = line_off(lt + 1) if lt < total_lines else n
    else:
        ws, we = 0, min(n, WINDOW_CAP)
    if we - ws > WINDOW_CAP:
        if focus and focus["end"] - focus["start"] < WINDOW_CAP:  # 让焦点居中
            mid = (focus["start"] + focus["end"]) // 2
            ws = max(0, mid - WINDOW_CAP // 2)
        we = ws + WINDOW_CAP
    we = min(we, n)
    if focus:
        focus = {"start": max(focus["start"], ws), "end": min(focus["end"], we)}
    gen = [{"start": max(r[0], ws), "end": min(r[1], we)} for r in db.execute(text(
        'SELECT start, "end" FROM kb_source_roles WHERE case_id=:c AND start < :we AND "end" > :ws ORDER BY start'),
        {"c": case, "ws": ws, "we": we})]
    ev = _q(db, """SELECT evidence_id, record_id, field_path, start, "end" FROM kb_field_evidence
        WHERE case_id=:c AND start < :we AND "end" > :ws ORDER BY start, evidence_id""", c=case, ws=ws, we=we)
    for e in ev:
        e["start"], e["end"] = max(e["start"], ws), min(e["end"], we)
    pid, title = _paper_titles(db).get(case, ("", ""))
    return {"case_id": case, "paper_id": pid, "title": title, "start": ws, "end": we, "text": src[ws:we],
            "line_start": bisect.bisect_left(nl, ws) + 1, "line_end": bisect.bisect_left(nl, max(ws, we - 1)) + 1,
            "total_lines": total_lines, "total_chars": n, "focus": focus, "generated_ranges": gen, "evidence": ev}


@routed
def get_evidence(db: Session, evidence_id: str) -> dict | None:
    e = _one(db, """SELECT evidence_id, record_id, case_id, paper_id, field_path, start, "end", line_start, line_end,
        quote, raw_quote, source_kind, pdf_page, asset_path, alignment_method, verified, generated_hint
        FROM kb_field_evidence WHERE evidence_id=:e""", e=evidence_id)
    if not e:
        return None
    e["label"] = L.label_for(e["field_path"])
    r = _one(db, f"SELECT {CARD_COLS} FROM kb_records WHERE record_id=:r", r=e["record_id"])
    return {"evidence": e, "record": _card(db, r) if r else None,
            "source": read_source(db, e["case_id"], start=e["start"], end=e["end"])}


# ---------------------------------------------------------------- 实体

_ENT_COLS = "entity_id, type, name, names, aliases, formula, organism, source, status, record_count"


@routed
def find_entities(db: Session, q: str, *, type: str | None = None, limit: int = 20) -> list[dict]:
    q = (q or "").strip()
    terms = [q.lower()] if q and not _CJK.search(q) else []
    if q and _CJK.search(q):
        words, exact = _expand(q)
        terms += [w.lower() for w in exact] + ([" ".join(words)] if words else [])
    p: dict[str, Any] = {"lim": max(1, min(int(limit), 200)), "exact": q.lower()}
    where = ["1=1"]
    if terms:
        ors = []
        for i, t in enumerate(terms[:8]):
            p[f"t{i}"] = f"%{t}%"
            ors.append(f"search_text LIKE :t{i}")
        where.append("(" + " OR ".join(ors) + ")")
    elif q:
        return []
    if type:
        where.append("lower(type) = lower(:typ)")
        p["typ"] = type
    return _q(db, f"""SELECT {_ENT_COLS} FROM kb_entities WHERE {' AND '.join(where)}
        ORDER BY (lower(name)=:exact OR lower(entity_id)=:exact) DESC, record_count DESC,
        (source='mention') ASC, length(name), entity_id LIMIT :lim""", **p)


@routed
def get_entity(db: Session, entity_id: str) -> dict | None:
    ent = _one(db, f"SELECT {_ENT_COLS}, search_text, extra FROM kb_entities WHERE entity_id=:e", e=entity_id)
    if not ent:
        return None
    ent.pop("search_text", None)
    asr = _q(db, """SELECT a.predicate, CASE WHEN a.subject_id=:e THEN 'out' ELSE 'in' END AS direction,
        CASE WHEN a.subject_id=:e THEN a.object_id ELSE a.subject_id END AS oid,
        CASE WHEN a.subject_id=:e THEN a.object_type ELSE a.subject_type END AS otype,
        a.source_db, a.validation_status, a.evidence_text
        FROM kb_assertions a WHERE a.subject_id=:e OR a.object_id=:e ORDER BY a.predicate, oid""", e=entity_id)
    names = {r["entity_id"]: r["name"] for r in _q(
        db, "SELECT entity_id, name FROM kb_entities WHERE entity_id = ANY(:ids)", ids=[a["oid"] for a in asr])}
    assertions = [{"predicate": a["predicate"], "direction": a["direction"],
                   "other": {"id": a["oid"], "type": a["otype"], "name": names.get(a["oid"])},
                   "source_db": a["source_db"], "validation_status": a["validation_status"],
                   "evidence_text": a["evidence_text"]} for a in asr]
    recs = _q(db, f"""SELECT {CARD_COLS} FROM kb_records WHERE record_id IN
        (SELECT record_id FROM kb_entity_links WHERE entity_id=:e) ORDER BY case_id, known_count DESC LIMIT 200""",
              e=entity_id)
    return {"entity": ent, "assertions": assertions, "records": [_card(db, r) for r in recs]}


@routed
def find_records_by_entity(db: Session, name_or_id: str, limit: int = 20) -> list[dict]:
    key = (name_or_id or "").strip()
    if not key:
        return []
    ids = [r[0] for r in db.execute(text("SELECT entity_id FROM kb_entities WHERE entity_id=:k"), {"k": key})]
    if not ids:
        ids = [e["entity_id"] for e in find_entities(db, key, limit=50)
               if key.lower() in [n.lower() for n in [e["name"], *(e["names"] or []), *(e["aliases"] or [])]]]
    p = {"ids": ids, "like": f"%{key.lower()}%", "lim": max(1, min(int(limit), 200))}
    rows = _q(db, f"""SELECT {CARD_COLS} FROM kb_records WHERE record_id IN
        (SELECT record_id FROM kb_entity_links WHERE entity_id = ANY(:ids))
        OR lower(coalesce(host,'')) LIKE :like OR lower(coalesce(host_group,'')) LIKE :like
        OR lower(coalesce(product,'')) LIKE :like OR lower(coalesce(strain,'')) LIKE :like
        OR lower(genes_text) LIKE :like
        ORDER BY case_id, known_count DESC, record_id LIMIT :lim""", **p)
    return [_card(db, r) for r in rows]


# ---------------------------------------------------------------- 热力图

@routed
def heatmap(db: Session, group: str = "paper") -> dict:
    col = {"paper": "case_id", "host": "host_group", "product": "product_group"}.get(group, "case_id")
    keys = [k for k, _, _ in L.COVERAGE_GROUPS]
    sel = ", ".join(f"count(*) FILTER (WHERE (coverage->>'{k}')::boolean) AS k_{k}" for k in keys)
    rows = _q(db, f"SELECT {col} AS key, count(*) AS records, {sel} FROM kb_records GROUP BY 1 ORDER BY 2 DESC, 1")
    titles = _paper_titles(db)
    out = []
    for r in rows:
        if r["key"] is None:
            label = "未提取"
        elif col == "case_id":
            label = titles.get(r["key"], ("", r["key"]))[1] or r["key"]
        else:
            label = r["key"]
        out.append({"key": r["key"], "label": label, "records": r["records"],
                    "cells": [{"known": r[f"k_{k}"], "total": r["records"]} for k in keys]})
    if col == "case_id":  # 无记录的论文也列出(如 P23775)
        have = {r["key"] for r in rows}
        for c, (_, t) in sorted(titles.items()):
            if c not in have:
                out.append({"key": c, "label": t or c, "records": 0, "cells": [{"known": 0, "total": 0} for _ in keys]})
    return {"group": group if col != "case_id" or group == "paper" else "paper",
            "columns": [{"key": k, "label": lab} for k, lab, _ in L.COVERAGE_GROUPS], "rows": out}
