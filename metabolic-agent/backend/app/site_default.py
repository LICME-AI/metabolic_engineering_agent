"""One optional site-model reference. Never copy or rewrite provider settings."""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .db import now
from .models import LlmModel, Run, Setting, UsageLedger

SETTING_KEY = "site_default_model_id"
MAX_RECORDED_NAME = min(Run.model.type.length, UsageLedger.model.type.length)


def validate_name(name: str) -> None:
    # The model catalogue accepts longer slugs than the existing run/usage columns.
    if len(name) > MAX_RECORDED_NAME:
        raise HTTPException(422, f"运行记录最多支持 {MAX_RECORDED_NAME} 个字符，请使用较短的模型名")


def configured_id(db: Session) -> str | None:
    # Read the pointer directly so other workers observe a switch on their next request.
    value = db.scalar(select(Setting.value).where(Setting.key == SETTING_KEY))
    return value if isinstance(value, str) and value else None


def selected(db: Session) -> LlmModel | None:
    mid = configured_id(db)
    row = db.get(LlmModel, mid) if mid else None
    if row is None or row.owner_id is not None or not row.enabled or len(row.model) > MAX_RECORDED_NAME:
        return None
    return row


def describe(row: LlmModel | None, base_model: str) -> dict:
    # The empty id is the existing "follow site default" conversation contract.
    return {"id": "", "scope": "site", "label": "默认",
            "model": row.model if row else base_model,
            "source_id": row.id if row else None, "source_label": row.label if row else None}


def choose(db: Session, mid: str | None) -> LlmModel | None:
    row = None
    if mid is not None:
        # Serialize with disabling/deleting this target, including the first selection.
        row = db.get(LlmModel, mid, with_for_update=True)
        if row is None or row.owner_id is not None:
            raise HTTPException(404, "找不到这个站点模型")
        if not row.enabled:
            raise HTTPException(409, "请先启用这个模型")
        validate_name(row.model)
    stmt = insert(Setting).values(key=SETTING_KEY, value=mid or "")
    db.execute(stmt.on_conflict_do_update(
        index_elements=[Setting.key], set_={"value": stmt.excluded.value, "updated_at": now()}))
    db.commit()
    return row


def protect_default(db: Session, row: LlmModel) -> None:
    """Call with the model locked, before deleting it or turning it off."""
    if row.owner_id is None and row.id == configured_id(db):
        raise HTTPException(409, "请先切换默认模型或恢复基础模型，再停用或删除当前默认模型")
