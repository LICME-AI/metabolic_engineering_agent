"""可以选用的模型:管理员建全站模型,成员建只有自己能用的模型(必须带自己的密钥)。
提问时在输入框里选用哪一个;用自己密钥的模型不占站点额度。接口从不返回密钥本身。"""
from __future__ import annotations

import time
import logging
import traceback

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..agent.llm import complete_text
from ..agent.model_policy import canonical_base_url, validate_member_destination
from ..config import get_settings
from ..db import get_db
from ..models import LlmModel, User
from ..runtime import API_FORMATS, get_cfg, get_provider
from ..security import admin_user, current_user
from .. import site_default
from .admin import _upstream_error

router = APIRouter(prefix="/api", tags=["models"])
log = logging.getLogger(__name__)


def _destination(db: Session, user: User, base_url: str) -> str:
    try:
        return canonical_base_url(base_url) if user.is_admin else validate_member_destination(base_url, db)
    except PermissionError as exc:
        log.debug("Model destination rejected:\n%s", traceback.format_exc())
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        log.debug("Invalid model destination:\n%s", traceback.format_exc())
        raise HTTPException(400, str(exc)) from exc


def resolve(db: Session, user: User, model_id: str | None) -> dict:
    """一次提问实际用哪个模型。返回 {id, label, model, upstream, own, max_tokens};
    upstream 为 None 表示用站点的模型服务。选的模型不存在、被停用或不是自己的,一律退回站点默认。"""
    cfg = get_cfg()
    default = {"id": "", "label": "默认", "model": cfg["model"]["default"], "upstream": None, "own": False, "max_tokens": 0}
    m = db.get(LlmModel, model_id) if model_id else None
    if (m is None or not m.enabled or
            (m.owner_id is not None and
             (m.owner_id != user.id or not cfg["features"]["own_key"] or not m.api_key))):
        m = site_default.selected(db)
        if m is None:
            return default
    if m.owner_id is None:
        over = {k: getattr(m, k) for k in ("base_url", "api_format", "api_key") if getattr(m, k)}
        return {"id": m.id, "label": m.label, "model": m.model, "upstream": get_provider(over) if over else None, "own": False, "max_tokens": m.max_tokens}
    site = get_provider()
    up = {"base_url": _destination(db, user, m.base_url or site["base_url"]),
          "api_format": m.api_format or site["api_format"], "api_key": m.api_key, "_member": not user.is_admin}
    return {"id": m.id, "label": m.label, "model": m.model, "upstream": up, "own": True, "max_tokens": m.max_tokens}


def model_dict(m: LlmModel) -> dict:
    key = m.api_key or ""
    return {"id": m.id, "scope": "site" if m.owner_id is None else "mine", "label": m.label, "model": m.model, "base_url": m.base_url,
            "api_format": m.api_format, "key_set": bool(key), "key_tail": key[-4:] if len(key) >= 12 else "", "max_tokens": m.max_tokens,
            "enabled": m.enabled, "created_at": m.created_at.isoformat()}


@router.get("/models")
def list_models(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """输入框里的模型清单:站点默认 + 全站模型 + 我自己的模型。管理员能看到停用的全站模型。"""
    cfg = get_cfg()
    rows = list(db.scalars(select(LlmModel).where(or_(LlmModel.owner_id.is_(None), LlmModel.owner_id == user.id)).order_by(LlmModel.created_at)))
    site = [model_dict(m) for m in rows if m.owner_id is None and (m.enabled or user.is_admin)]
    mine = [model_dict(m) for m in rows if m.owner_id == user.id]
    return {"default": site_default.describe(site_default.selected(db), cfg["model"]["default"]),
            "site": site, "mine": mine if cfg["features"]["own_key"] else [], "own_key": bool(cfg["features"]["own_key"]),
            "site_base_url": get_provider()["base_url"], "site_format": get_provider()["api_format"]}


class DefaultModelIn(BaseModel):
    # Require a deliberate null for restore. An empty request must never clear the choice.
    model_id: str | None = Field(..., min_length=1, max_length=32)


@router.put("/admin/default-model")
def set_default_model(body: DefaultModelIn, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    base_model = get_cfg()["model"]["default"]
    return site_default.describe(site_default.choose(db, body.model_id), base_model)


class ModelIn(BaseModel):
    """新建时 label、model 必填;修改时没出现的项不动。api_key 传空字符串表示清掉(只有全站模型可以)。"""
    site: bool = False
    label: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=120)
    base_url: str | None = Field(default=None, max_length=300)
    api_format: str | None = None
    api_key: str | None = Field(default=None, max_length=400)
    max_tokens: int | None = Field(default=None, ge=0, le=393216)
    enabled: bool | None = None


def _clean(body: ModelIn) -> dict:
    d = {k: (v.strip() if isinstance(v, str) else v) for k, v in body.model_dump(exclude_none=True, exclude={"site"}).items()}
    if d.get("base_url") and not d["base_url"].lower().startswith(("http://", "https://")):
        raise HTTPException(400, "接口地址要以 http:// 或 https:// 开头")
    if d.get("base_url"):
        try:
            d["base_url"] = canonical_base_url(d["base_url"])
        except ValueError as exc:
            log.debug("Invalid model URL:\n%s", traceback.format_exc())
            raise HTTPException(400, str(exc)) from exc
    if d.get("api_format") and d["api_format"] not in API_FORMATS:
        raise HTTPException(400, "接口格式只能是 anthropic 或 openai")
    return d


def _own(db: Session, user: User, mid: str, *, lock: bool = False) -> LlmModel:
    m = db.get(LlmModel, mid, with_for_update=True if lock else None)
    if m is None or (m.owner_id is None and not user.is_admin) or (m.owner_id is not None and m.owner_id != user.id):
        raise HTTPException(404, "没有这个模型")
    return m


@router.post("/models")
def create_model(body: ModelIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = _clean(body)
    if not d.get("label") or not d.get("model"):
        raise HTTPException(400, "名字和模型名都要填")
    if body.site:
        if not user.is_admin:
            raise HTTPException(403, "只有管理员能建全站模型")
        owner = None
    else:
        if not get_cfg()["features"]["own_key"]:
            raise HTTPException(403, "管理员没有开放\"成员使用自己的密钥\"")
        if not d.get("api_key"):
            raise HTTPException(400, "自己的模型要填自己的密钥")
        if db.scalar(select(LlmModel.id).where(LlmModel.owner_id == user.id).limit(1).offset(19)) is not None:
            raise HTTPException(400, "自己的模型最多 20 个")
        owner = user.id
    # Validate the effective destination without freezing an inherited default.
    _destination(db, user, d.get("base_url") or get_provider()["base_url"])
    m = LlmModel(owner_id=owner, label=d["label"], model=d["model"], base_url=d.get("base_url", ""), api_format=d.get("api_format", ""),
                 api_key=d.get("api_key", ""), max_tokens=d.get("max_tokens", 0), enabled=d.get("enabled", True))
    db.add(m)
    db.commit()
    return model_dict(m)


@router.patch("/models/{mid}")
def patch_model(mid: str, body: ModelIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = _own(db, user, mid, lock=True)
    d = _clean(body)
    if d.get("enabled") is False:
        site_default.protect_default(db, m)
    if "model" in d and m.owner_id is None and mid == site_default.configured_id(db):
        site_default.validate_name(d["model"])
    if m.owner_id is not None:
        _destination(db, user, d.get("base_url", m.base_url) or get_provider()["base_url"])
    if "api_key" in d and not d["api_key"] and m.owner_id is not None:
        raise HTTPException(400, "自己的模型不能没有密钥;不想用了可以删掉它")
    for k in ("label", "model"):
        if k in d and not d[k]:
            raise HTTPException(400, "名字和模型名不能为空")
    for k, v in d.items():
        setattr(m, k, v)
    db.commit()
    return model_dict(m)


@router.delete("/models/{mid}")
def delete_model(mid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = _own(db, user, mid, lock=True)
    site_default.protect_default(db, m)
    db.delete(m)
    db.commit()
    return {"ok": True}


class TestIn(ModelIn):
    id: str | None = None      # 测一个已经保存的模型:页面上没改的项(尤其是密钥)用库里的


@router.post("/models/test")
async def test_model(body: TestIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """用页面上填的值真发一次很短的请求,不保存任何东西。"""
    d = _clean(body)
    saved = _own(db, user, body.id) if body.id else None
    site_scope = body.site or (saved is not None and saved.owner_id is None)
    if site_scope and not user.is_admin:
        raise HTTPException(403, "只有管理员能测全站模型")
    if not site_scope and not user.is_admin and not get_cfg()["features"]["own_key"]:
        raise HTTPException(403, "管理员没有开放成员使用自己的密钥")

    def pick(k: str) -> str:
        return str(d.get(k) or (getattr(saved, k) if saved is not None else "") or "")

    site = get_provider()
    model = pick("model")
    key = pick("api_key") or (site["api_key"] if site_scope else "")
    up = {"base_url": (pick("base_url") or site["base_url"]).rstrip("/"), "api_format": pick("api_format") or site["api_format"], "api_key": key}
    up["base_url"] = _destination(db, user, up["base_url"])
    up["_member"] = not user.is_admin
    if not model:
        return {"ok": False, "message": "还没有填模型名"}
    if get_settings().llm_mock:
        return {"ok": False, "mock": True, "model": model, "ms": 0, "message": "模拟模式未进行真实连接测试；关闭 LLM_MOCK 后重试。"}
    if not key:
        return {"ok": False, "model": model, "message": "还没有填密钥"}
    t0 = time.monotonic()
    try:
        text, usage = await complete_text("你是连通性测试。", "只回复两个字:正常", model=model, max_tokens=64, upstream=up)
    except Exception as e:  # noqa: BLE001 —— 各种失败都变成一句话
        return {"ok": False, "model": model, "ms": int((time.monotonic() - t0) * 1000), "message": _upstream_error(e, key)}
    return {"ok": True, "model": model, "ms": int((time.monotonic() - t0) * 1000), "reply": text.strip()[:40],
            "tokens": usage.get("input", 0) + usage.get("output", 0)}
