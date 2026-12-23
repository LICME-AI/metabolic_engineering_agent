"""硅基流动(OpenAI 兼容)向量与重排客户端。任何失败都返回 None,不向调用方抛异常。

测试时可 monkeypatch 模块级 `_post(path, payload) -> dict`。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
from functools import lru_cache

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings

log = logging.getLogger(__name__)

DEFAULT_QUERY_PREFIX = ("Instruct: Given a query about metabolic engineering, retrieve relevant published passages "
                        "and complete experimental records that support the answer.\nQuery: ")
OK_THRESHOLD = 0.85
_status_cache: dict[str, str] = {}


def _post(path: str, payload: dict, timeout: float = 30.0) -> dict:
    s = get_settings()
    r = httpx.post(s.siliconflow_base_url.rstrip("/") + path, json=payload,
                   headers={"Authorization": f"Bearer {s.siliconflow_api_key}"}, timeout=timeout)
    r.raise_for_status()
    return r.json()


def has_key() -> bool:
    s = get_settings()
    return s.kb_vector_enabled and bool(s.siliconflow_api_key.strip())


def _normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n else v


@lru_cache(maxsize=1)
def query_prefix() -> str:
    """查询前缀取自数据包 embedding_profile.json,读不到时用内置值。"""
    try:
        p = get_settings().kb_package_dir / "retrieval" / "embedding_profile.json"
        with open(p, encoding="utf-8") as f:
            return json.load(f).get("query_prefix") or DEFAULT_QUERY_PREFIX
    except Exception:
        return DEFAULT_QUERY_PREFIX


def embed_texts(texts: list[str]) -> list[list[float]] | None:
    """批量编码(不加前缀),返回归一化向量。"""
    if not has_key() or not texts:
        return None
    s = get_settings()
    try:
        data = _post("/embeddings", {"model": s.embed_model, "input": texts, "dimensions": s.embed_dim,
                                     "encoding_format": "float"})
        items = sorted(data["data"], key=lambda d: d.get("index", 0))
        vecs = [_normalize([float(x) for x in d["embedding"]]) for d in items]
        if len(vecs) != len(texts) or any(len(v) != s.embed_dim for v in vecs):
            log.warning("向量接口返回的数量或维度不符")
            return None
        return vecs
    except Exception as e:  # noqa: BLE001
        log.warning("向量接口调用失败:%s", type(e).__name__)
        return None


@lru_cache(maxsize=256)
def _embed_query_cached(q: str) -> tuple[float, ...] | None:
    r = embed_texts([query_prefix() + q])
    return tuple(r[0]) if r else None


def embed_query(text_: str) -> list[float] | None:
    if not has_key() or not (text_ or "").strip():
        return None
    v = _embed_query_cached(text_.strip())
    return list(v) if v else None


def rerank(query: str, docs: list[str], top_n: int | None = None) -> list[int] | None:
    """返回按相关度从高到低的 docs 下标;不可用时返回 None。"""
    if not has_key() or not docs:
        return None
    s = get_settings()
    try:
        data = _post("/rerank", {"model": s.rerank_model, "query": query, "documents": docs,
                                 "top_n": top_n or len(docs), "return_documents": False})
        res = sorted(data["results"], key=lambda r: -float(r.get("relevance_score", 0)))
        idx = [int(r["index"]) for r in res if 0 <= int(r["index"]) < len(docs)]
        return idx or None
    except Exception as e:  # noqa: BLE001
        log.warning("重排接口调用失败:%s", type(e).__name__)
        return None


def _set_meta(db: Session, key: str, value) -> None:
    db.execute(text("INSERT INTO kb_meta(key, value, updated_at) VALUES (:k, CAST(:v AS jsonb), now()) "
                    "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()"),
               {"k": key, "v": json.dumps(value, ensure_ascii=False)})
    db.commit()


def _get_meta(db: Session, key: str):
    return db.execute(text("SELECT value FROM kb_meta WHERE key=:k"), {"k": key}).scalar()


def _parse_vec(v) -> list[float]:
    if isinstance(v, str):
        return [float(x) for x in v.strip("[]").split(",")]
    return [float(x) for x in v]


def self_check(db: Session) -> dict:
    """用当前模型重新编码 3 个已存块(不加前缀),与库内向量比余弦;平均 ≥0.85 记为 ok。结果写入 kb_meta。"""
    s = get_settings()
    if not has_key():
        res = {"status": "no_key", "model": s.embed_model}
        _status_cache[s.embed_model] = "no_key"
        return res
    rows = db.execute(text("SELECT chunk_id, text, embedding::text FROM kb_chunks WHERE embedding IS NOT NULL "
                           "AND chunk_type='source_passage' ORDER BY chunk_id LIMIT 3")).all()
    if not rows:
        res = {"status": "error", "detail": "库内没有向量", "model": s.embed_model}
    else:
        vecs = embed_texts([r[1] for r in rows])
        if vecs is None:
            res = {"status": "error", "detail": "向量接口不可用", "model": s.embed_model}
        else:
            cos = []
            for r, v in zip(rows, vecs):
                stored = _normalize(_parse_vec(r[2]))
                cos.append(sum(a * b for a, b in zip(stored, v)))
            avg = sum(cos) / len(cos)
            res = {"status": "ok" if avg >= OK_THRESHOLD else "mismatch", "avg_cosine": round(avg, 4),
                   "cosines": [round(c, 4) for c in cos], "model": s.embed_model}
    res["checked_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    _set_meta(db, "vector_check", res)
    _status_cache[s.embed_model] = res["status"]
    return res


def vector_status(db: Session | None = None) -> str:
    """"ok" | "no_key" | "mismatch" | "error"。没有缓存结果时做一次自检。"""
    if not has_key():
        return "no_key"
    model = get_settings().embed_model
    if model in _status_cache:
        return _status_cache[model]
    from ..db import SessionLocal

    own = db is None
    db = db or SessionLocal()
    try:
        meta = _get_meta(db, "vector_check")
        if isinstance(meta, dict) and meta.get("model") == model and meta.get("status") in ("ok", "mismatch"):
            _status_cache[model] = meta["status"]
            return meta["status"]
        return self_check(db)["status"]
    except Exception as e:  # noqa: BLE001
        log.warning("向量状态检查失败:%s", type(e).__name__)
        return "error"
    finally:
        if own:
            db.close()


def reindex_all(db: Session, *, batch_size: int = 16, force: bool = False) -> dict:
    """用当前模型重编码全部块。只在自检为 mismatch(或 force)时执行,需显式调用。"""
    if not has_key():
        return {"status": "no_key", "updated": 0}
    st = vector_status(db)
    if st != "mismatch" and not force:
        return {"status": st, "updated": 0, "detail": "仅在向量不匹配时重建"}
    ids = db.execute(text("SELECT chunk_id, text FROM kb_chunks ORDER BY chunk_id")).all()
    updated = failed = 0
    for i in range(0, len(ids), batch_size):
        batch = ids[i:i + batch_size]
        vecs = embed_texts([t for _, t in batch])
        if vecs is None:
            failed += len(batch)
            continue
        for (cid, _), v in zip(batch, vecs):
            db.execute(text("UPDATE kb_chunks SET embedding=CAST(:v AS vector) WHERE chunk_id=:c"),
                       {"v": "[" + ",".join(f"{x:.7g}" for x in v) + "]", "c": cid})
        db.commit()
        updated += len(batch)
    model = get_settings().embed_model
    _set_meta(db, "embeddings", {"model": model, "reindexed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                                 "updated": updated, "failed": failed})
    _status_cache.pop(model, None)
    _embed_query_cached.cache_clear()
    check = self_check(db) if failed == 0 else {"status": "error"}
    return {"status": check["status"], "updated": updated, "failed": failed}
