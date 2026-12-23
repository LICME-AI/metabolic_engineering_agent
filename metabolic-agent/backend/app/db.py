"""数据库连接。生产用 DATABASE_URL 指向 PostgreSQL 16 + pgvector;
本机开发不配 DATABASE_URL 时,用 pgserver 起一个内嵌的 PostgreSQL(同样带 pgvector)。"""
from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings

_pg_handle = None  # 内嵌 PostgreSQL 的句柄,保持引用避免被回收


class Base(DeclarativeBase):
    pass


def new_id() -> str:
    return uuid.uuid4().hex


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _resolve_url() -> str:
    global _pg_handle
    s = get_settings()
    url = s.database_url.strip()
    if not url:
        import pgserver  # 仅开发依赖

        s.pg_dir.mkdir(parents=True, exist_ok=True)
        _pg_handle = pgserver.get_server(str(s.pg_dir))
        url = _pg_handle.get_uri()
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    elif url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    return url


engine = create_engine(_resolve_url(), pool_size=10, max_overflow=20, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(engine, expire_on_commit=False, autoflush=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """建扩展和表。表结构变化不大,这里直接 create_all;正式上线后如需改表再引入迁移工具。"""
    from . import models  # noqa: F401  注册核心表
    from .kb import models as kb_models  # noqa: F401  注册知识库表

    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
    # 小改动直接在这里补(可重复执行):账号的每日额度从 32 位整数放宽,否则填超过 21 亿的数会存不进去
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE users ALTER COLUMN daily_token_limit TYPE BIGINT"))
        conn.execute(text("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS model_id VARCHAR(32)"))
        conn.execute(text("ALTER TABLE usage_ledger ADD COLUMN IF NOT EXISTS own_key BOOLEAN NOT NULL DEFAULT FALSE"))
