"""用量面板(每个用户看自己的)与管理后台(账号、模型与提示词、技能版本、运行日志、全站用量)。"""
from __future__ import annotations

import datetime as dt
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..agent import manager
from ..agent.llm import UpstreamError, complete_text, list_models
from ..agent.skills_seed import SEED
from ..config import get_settings
from ..db import get_db, now
from ..models import Conversation, LlmModel, Run, Skill, SkillVersion, UsageLedger, User
from ..runtime import API_FORMATS, DEFAULTS, effective_limit, get_cfg, get_provider, provider_view, set_cfg, set_provider
from ..security import admin_user, current_user, hash_password

router = APIRouter(prefix="/api", tags=["admin"])
CN = dt.timezone(dt.timedelta(hours=8))


def _day_start(days_ago: int = 0) -> dt.datetime:
    return (dt.datetime.now(CN) - dt.timedelta(days=days_ago)).replace(hour=0, minute=0, second=0, microsecond=0)


def _series(db: Session, days: int, user_id: str | None) -> list[dict]:
    """最近 days 天,每天的 token 与费用。"""
    since = _day_start(days - 1)
    stmt = select(UsageLedger).where(UsageLedger.created_at >= since)
    if user_id:
        stmt = stmt.where(UsageLedger.user_id == user_id)
    else:       # 全站视角只算花站点密钥的部分;成员用自己密钥跑的不是站点的开销
        stmt = stmt.where(UsageLedger.own_key.is_(False))
    buckets = {(since + dt.timedelta(days=i)).strftime("%m-%d"): {"input": 0, "output": 0, "cache_read": 0, "cost": 0.0, "calls": 0, "verify": 0}
               for i in range(days)}
    for u in db.scalars(stmt):
        b = buckets.get(u.created_at.astimezone(CN).strftime("%m-%d"))
        if b is None:
            continue
        b["input"] += u.input_tokens
        b["output"] += u.output_tokens
        b["cache_read"] += u.cache_read_tokens
        b["cost"] += u.cost
        b["calls"] += 1
        if u.kind == "verify":
            b["verify"] += u.input_tokens + u.output_tokens
    return [{"day": k, **{kk: (round(vv, 4) if kk == "cost" else vv) for kk, vv in v.items()}} for k, v in buckets.items()]


# ---------- 我的用量 ----------

@router.get("/usage/me")
def my_usage(days: int = 7, user: User = Depends(current_user), db: Session = Depends(get_db)):
    days = max(1, min(days, 30))
    cfg = get_cfg()
    limit = effective_limit(user.daily_token_limit)
    today = manager.tokens_today(db, user.id)
    series = _series(db, days, user.id)
    since = _day_start(days - 1)
    runs = list(db.scalars(select(Run).where(Run.user_id == user.id, Run.created_at >= since).order_by(Run.created_at.desc()).limit(400)))
    titles = {c.id: c.title for c in db.scalars(select(Conversation).where(Conversation.user_id == user.id))}
    per_conv: dict[str, dict] = {}
    by_mode = {"qa": 0, "task": 0}
    by_kb = {"none": 0, "text": 0, "hybrid": 0}
    status = {}
    for r in runs:
        u = (r.stats or {}).get("usage") or {}
        tok = int(u.get("input", 0)) + int(u.get("output", 0))
        d = per_conv.setdefault(r.conversation_id, {"id": r.conversation_id, "title": titles.get(r.conversation_id, "已删除的会话"), "tokens": 0, "cost": 0.0, "runs": 0})
        d["tokens"] += tok
        d["cost"] += float((r.stats or {}).get("cost", 0) or 0)
        d["runs"] += 1
        by_mode[r.mode] = by_mode.get(r.mode, 0) + tok
        by_kb[r.kb_mode] = by_kb.get(r.kb_mode, 0) + tok
        status[r.status] = status.get(r.status, 0) + 1
    top = sorted(per_conv.values(), key=lambda x: -x["tokens"])[:6]
    for t in top:
        t["cost"] = round(t["cost"], 4)
    done = [r for r in runs if r.status == "completed"]
    return {"today": {"tokens": today, "limit": limit, "ratio": round(today / limit, 4) if limit else 0,
                      "cost": series[-1]["cost"], "calls": series[-1]["calls"]},
            "series": series, "top": top, "by_mode": by_mode, "by_kb": by_kb, "status": status,
            "totals": {"tokens": sum(s["input"] + s["output"] for s in series), "cost": round(sum(s["cost"] for s in series), 4),
                       "runs": len(runs), "cache_read": sum(s["cache_read"] for s in series), "verify": sum(s["verify"] for s in series),
                       "avg_seconds": round(sum((r.stats or {}).get("seconds", 0) for r in done) / len(done), 1) if done else 0,
                       "avg_tools": round(sum((r.stats or {}).get("tool_calls", 0) for r in done) / len(done), 1) if done else 0},
            "prices": cfg["prices"], "note": "费用按后台配置的单价估算,以服务商账单为准。"}


# ---------- 管理:账号 ----------

@router.get("/admin/users")
def admin_users(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    since = _day_start(0)
    today = dict(db.execute(select(UsageLedger.user_id, func.sum(UsageLedger.input_tokens + UsageLedger.output_tokens))
                            .where(UsageLedger.created_at >= since, UsageLedger.own_key.is_(False)).group_by(UsageLedger.user_id)).all())
    week = dict(db.execute(select(UsageLedger.user_id, func.sum(UsageLedger.cost)).where(UsageLedger.created_at >= _day_start(6), UsageLedger.own_key.is_(False))
                           .group_by(UsageLedger.user_id)).all())
    own = set(db.scalars(select(LlmModel.owner_id).where(LlmModel.owner_id.is_not(None), LlmModel.enabled.is_(True))))
    runs = dict(db.execute(select(Run.user_id, func.count()).group_by(Run.user_id)).all())
    default_limit = get_cfg()["limits"]["daily_tokens"]
    return [{"id": u.id, "username": u.username, "display_name": u.display_name, "is_admin": u.is_admin, "disabled": u.disabled,
             "daily_token_limit": u.daily_token_limit, "effective_limit": default_limit if u.daily_token_limit is None else u.daily_token_limit,
             "own_models": u.id in own,
             "tokens_today": int(today.get(u.id, 0) or 0), "cost_week": round(float(week.get(u.id, 0) or 0), 4), "runs": runs.get(u.id, 0),
             "created_at": u.created_at.isoformat()} for u in db.scalars(select(User).order_by(User.created_at))]


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=6, max_length=128)
    display_name: str = ""
    is_admin: bool = False


@router.post("/admin/users")
def admin_create_user(body: UserIn, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    if db.scalar(select(User).where(User.username == body.username)) is not None:
        raise HTTPException(409, "这个账号名已经有人用了")
    u = User(username=body.username, password_hash=hash_password(body.password), display_name=body.display_name.strip(), is_admin=body.is_admin)
    db.add(u)
    db.flush()
    from .auth import add_example_project

    add_example_project(db, u)
    db.commit()
    return {"id": u.id, "username": u.username}


class UserPatch(BaseModel):
    display_name: str | None = None
    password: str | None = Field(default=None, min_length=6, max_length=128)
    disabled: bool | None = None
    is_admin: bool | None = None
    # 不传 = 不改;-1 = 用全站默认;0 = 不给额度(这个账号不能用站点的密钥提问);正数 = 单独给这么多
    daily_token_limit: int | None = Field(default=None, ge=-1, le=10**12)


@router.patch("/admin/users/{uid}")
def admin_patch_user(uid: str, body: UserPatch, me: User = Depends(admin_user), db: Session = Depends(get_db)):
    u = db.get(User, uid)
    if u is None:
        raise HTTPException(404, "没有这个账号")
    if body.display_name is not None:
        u.display_name = body.display_name.strip()
    if body.password:
        u.password_hash = hash_password(body.password)
    if body.disabled is not None:
        if u.id == me.id and body.disabled:
            raise HTTPException(400, "不能停用自己")
        u.disabled = body.disabled
    if body.is_admin is not None:
        if u.id == me.id and not body.is_admin:
            raise HTTPException(400, "不能取消自己的管理员身份")
        u.is_admin = body.is_admin
    if body.daily_token_limit is not None:
        u.daily_token_limit = None if body.daily_token_limit < 0 else body.daily_token_limit
    db.commit()
    return {"ok": True}


@router.delete("/admin/users/{uid}")
def admin_delete_user(uid: str, me: User = Depends(admin_user), db: Session = Depends(get_db)):
    """彻底删除一个账号和它名下的全部数据(会话、材料、记忆、证据夹、项目、自己配的模型)。
    用量流水保留,这样全站的历史用量和费用不会变。不能恢复;只是不想让他再登录的话,停用就行。"""
    import shutil

    from sqlalchemy import delete

    from ..models import (Citation, CompareBatch, CompareExperiment, EvidenceItem, FileObj, Memory, Message, Project, RunEvent,
                          Verification)

    u = db.get(User, uid)
    if u is None:
        raise HTTPException(404, "没有这个账号")
    if u.id == me.id:
        raise HTTPException(400, "不能删除自己")
    for r in db.scalars(select(Run).where(Run.user_id == u.id, Run.status.in_(manager.ACTIVE))):
        manager.stop_run(r.id)
    run_ids = select(Run.id).where(Run.user_id == u.id)
    conv_ids = select(Conversation.id).where(Conversation.user_id == u.id)
    for stmt in (
        delete(RunEvent).where(RunEvent.run_id.in_(run_ids)),
        delete(Verification).where(Verification.run_id.in_(run_ids)),
        delete(Citation).where(Citation.run_id.in_(run_ids)),
        delete(Run).where(Run.user_id == u.id),
        delete(Message).where(Message.conversation_id.in_(conv_ids)),
        delete(CompareExperiment).where(CompareExperiment.user_id == u.id),
        delete(CompareBatch).where(CompareBatch.user_id == u.id),
        delete(Conversation).where(Conversation.user_id == u.id),
        delete(FileObj).where(FileObj.user_id == u.id),
        delete(Memory).where(Memory.user_id == u.id),
        delete(EvidenceItem).where(EvidenceItem.user_id == u.id),
        delete(LlmModel).where(LlmModel.owner_id == u.id),
        delete(Project).where(Project.user_id == u.id),
    ):
        db.execute(stmt.execution_options(synchronize_session=False))
    name = u.username
    db.delete(u)
    db.commit()
    s = get_settings()
    for d in (s.files_dir / uid, s.sandboxes_dir / uid):      # uid 是库里取出来的 32 位十六进制,不会跑到别的目录
        shutil.rmtree(d, ignore_errors=True)
    return {"ok": True, "username": name}


# ---------- 管理:模型与提示词 ----------

@router.get("/admin/config")
def admin_get_config(_: User = Depends(admin_user)):
    from ..semantic.service import status_snapshot
    from ..corpus.service import status_snapshot as corpus_status
    s = get_settings()
    cfg = get_cfg(fresh=True)
    pv = provider_view()
    return {**cfg, "persona_default": DEFAULTS["persona"], "provider": pv,
            "env": {"upstream": pv["base_url"], "format": pv["api_format"], "key_set": pv["key_set"], "mock": s.llm_mock,
                    "sandbox": s.sandbox_driver, "embed_key_set": bool(s.siliconflow_api_key), "embed_model": s.embed_model,
                    "semantic": status_snapshot(),
                    "retrieval": {"vector_enabled": s.kb_vector_enabled or s.neo4j_semantic_enabled,
                                  "corpus": corpus_status()},
                    "max_concurrent_runs": cfg["limits"]["concurrent_runs"], "slots": manager.slots.snapshot()}}


class ConfigIn(BaseModel):
    model: dict | None = None
    persona: str | None = None
    prices: dict | None = None
    limits: dict | None = None
    features: dict | None = None


@router.put("/admin/config")
def admin_put_config(body: ConfigIn, _: User = Depends(admin_user)):
    for key, value in body.model_dump(exclude_none=True).items():
        if key == "persona":
            value = value.strip() or DEFAULTS["persona"]
        elif key in ("prices", "limits"):
            value = {k: float(v) if key == "prices" else int(v) for k, v in value.items() if k in DEFAULTS[key]}
        elif key == "features":
            value = {k: bool(v) for k, v in value.items() if k in DEFAULTS[key]}
        elif key == "model":
            value = {k: v for k, v in value.items() if k in DEFAULTS[key]}
        set_cfg(key, value)
    return get_cfg(fresh=True)


# ---------- 管理:模型服务(地址、接口格式、密钥) ----------

class ProviderIn(BaseModel):
    """没出现的项不动;空字符串表示清掉后台填的值,改回用环境文件里的。"""
    base_url: str | None = Field(default=None, max_length=300)
    api_format: str | None = None
    api_key: str | None = Field(default=None, max_length=400)
    model: str | None = Field(default=None, max_length=120)      # 只在测试连接时用


def _provider_patch(body: ProviderIn) -> dict:
    patch = body.model_dump(exclude_none=True, exclude={"model"})
    url = (patch.get("base_url") or "").strip()
    if url and not url.lower().startswith(("http://", "https://")):
        raise HTTPException(400, "接口地址要以 http:// 或 https:// 开头")
    if patch.get("api_format") and patch["api_format"] not in API_FORMATS:
        raise HTTPException(400, "接口格式只能是 anthropic 或 openai")
    return patch


def _upstream_error(e: Exception, key: str) -> str:
    """把上游的报错整理成一句给人看的话,并确保密钥不会出现在里面。"""
    if isinstance(e, UpstreamError):
        hint = {401: "密钥没有通过验证", 403: "密钥没有权限", 404: "地址或模型名不对(服务返回 404)", 429: "服务限流或余额不足"}.get(e.status, f"服务返回 {e.status}")
        msg = f"{hint}:{e.body[:240]}" if e.body and e.body != hint else hint
    elif isinstance(e, httpx.TimeoutException):
        msg = "连接超时,检查地址和服务器的网络"
    elif isinstance(e, httpx.HTTPError):
        msg = f"连不上这个地址({type(e).__name__})"
    else:
        msg = f"出错了:{type(e).__name__}"
    return msg.replace(key, "***") if key else msg


@router.put("/admin/provider")
def admin_put_provider(body: ProviderIn, _: User = Depends(admin_user)):
    set_provider(_provider_patch(body))
    return provider_view()


@router.post("/admin/provider/test")
async def admin_test_provider(body: ProviderIn, _: User = Depends(admin_user)):
    """用页面上当前填的值(没填的用已保存的)真发一次很短的请求,不保存任何东西。"""
    p = get_provider(_provider_patch(body))
    model = (body.model or "").strip() or get_cfg()["model"]["default"]
    if get_settings().llm_mock:
        return {"ok": False, "mock": True, "model": model, "ms": 0, "message": "模拟模式未进行真实连接测试；关闭 LLM_MOCK 后重试。"}
    if not p["api_key"]:
        return {"ok": False, "model": model, "message": "还没有填密钥"}
    t0 = time.monotonic()
    try:
        text, usage = await complete_text("你是连通性测试。", "只回复两个字:正常", model=model, max_tokens=64, upstream=p)
    except Exception as e:  # noqa: BLE001 —— 这里就是要把各种失败都变成一句话告诉管理员
        return {"ok": False, "model": model, "ms": int((time.monotonic() - t0) * 1000), "message": _upstream_error(e, p["api_key"])}
    return {"ok": True, "model": model, "ms": int((time.monotonic() - t0) * 1000), "reply": text.strip()[:40],
            "tokens": usage.get("input", 0) + usage.get("output", 0)}


@router.post("/admin/provider/models")
async def admin_provider_models(body: ProviderIn, _: User = Depends(admin_user)):
    """向模型服务要它支持的模型名,给页面做候选。不是每家服务都有这个接口。"""
    p = get_provider(_provider_patch(body))
    if not p["api_key"]:
        return {"ok": False, "models": [], "message": "还没有填密钥"}
    try:
        return {"ok": True, "models": (await list_models(p))[:200]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "models": [], "message": _upstream_error(e, p["api_key"])}


# ---------- 管理:技能 ----------

@router.get("/admin/skills/{sid}")
def admin_skill(sid: str, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    sk = db.get(Skill, sid)
    if sk is None:
        raise HTTPException(404, "没有这个技能")
    vers = list(db.scalars(select(SkillVersion).where(SkillVersion.skill_id == sk.id).order_by(SkillVersion.version.desc())))
    return {"id": sk.id, "name": sk.name, "title": sk.title, "description": sk.description, "enabled": sk.enabled, "current_version": sk.current_version,
            "builtin": sk.name in BUILTIN_SKILLS,
            "versions": [{"version": v.version, "note": v.note, "content": v.content, "created_at": v.created_at.isoformat()} for v in vers]}


BUILTIN_SKILLS = {s["name"] for s in SEED}


class SkillNew(BaseModel):
    name: str = Field(min_length=2, max_length=48, pattern=r"^[a-z][a-z0-9-]*$")
    title: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=600)
    content: str = Field(min_length=1, max_length=40000)


@router.post("/admin/skills")
def admin_create_skill(body: SkillNew, me: User = Depends(admin_user), db: Session = Depends(get_db)):
    """新建一个技能。name 是智能体加载它时用的英文标识,建好后不能改;正文之后可以随便改,每次保存一个新版本。"""
    if db.scalar(select(Skill).where(Skill.name == body.name)) is not None:
        raise HTTPException(409, "这个标识已经有技能在用了,换一个")
    sk = Skill(name=body.name, title=body.title.strip(), description=body.description.strip(), enabled=True, current_version=1)
    db.add(sk)
    db.flush()
    db.add(SkillVersion(skill_id=sk.id, version=1, content=body.content.strip(), note="新建", author_id=me.id))
    db.commit()
    return admin_skill(sk.id, me, db)


@router.delete("/admin/skills/{sid}")
def admin_delete_skill(sid: str, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    """删除技能,连同它的全部版本。只是暂时不想用的话,停用就行。"""
    sk = db.get(Skill, sid)
    if sk is None:
        raise HTTPException(404, "没有这个技能")
    if sk.name in BUILTIN_SKILLS:
        raise HTTPException(400, "内置技能不能删除(删了下次启动也会重新建出来)。不想用的话把它停用就行")
    for v in db.scalars(select(SkillVersion).where(SkillVersion.skill_id == sk.id)):
        db.delete(v)
    db.flush()
    db.delete(sk)
    db.commit()
    return {"ok": True}


class SkillIn(BaseModel):
    title: str | None = None
    description: str | None = None
    content: str | None = None
    note: str = ""
    enabled: bool | None = None


@router.put("/admin/skills/{sid}")
def admin_save_skill(sid: str, body: SkillIn, me: User = Depends(admin_user), db: Session = Depends(get_db)):
    """保存技能:正文有改动就生成一个新版本并设为当前版本,旧版本保留。"""
    sk = db.get(Skill, sid)
    if sk is None:
        raise HTTPException(404, "没有这个技能")
    if body.title is not None and body.title.strip():
        sk.title = body.title.strip()[:64]
    if body.description is not None:
        sk.description = body.description.strip()
    if body.enabled is not None:
        sk.enabled = body.enabled
    if body.content is not None and body.content.strip():
        cur = db.scalar(select(SkillVersion).where(SkillVersion.skill_id == sk.id, SkillVersion.version == sk.current_version))
        if cur is None or cur.content.strip() != body.content.strip():
            top = db.scalar(select(func.max(SkillVersion.version)).where(SkillVersion.skill_id == sk.id)) or 0
            db.add(SkillVersion(skill_id=sk.id, version=top + 1, content=body.content.strip(), note=body.note[:200], author_id=me.id))
            sk.current_version = top + 1
    sk.updated_at = now()
    db.commit()
    return admin_skill(sid, me, db)


class RollbackIn(BaseModel):
    version: int


@router.post("/admin/skills/{sid}/rollback")
def admin_rollback_skill(sid: str, body: RollbackIn, me: User = Depends(admin_user), db: Session = Depends(get_db)):
    sk = db.get(Skill, sid)
    if sk is None or db.scalar(select(SkillVersion).where(SkillVersion.skill_id == sid, SkillVersion.version == body.version)) is None:
        raise HTTPException(404, "没有这个版本")
    sk.current_version, sk.updated_at = body.version, now()
    db.commit()
    return admin_skill(sid, me, db)


# ---------- 管理:运行日志与全站用量 ----------

@router.get("/admin/runs")
def admin_runs(status: str | None = None, user_id: str | None = None, limit: int = 60, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    stmt = select(Run)
    if status:
        stmt = stmt.where(Run.status == status)
    if user_id:
        stmt = stmt.where(Run.user_id == user_id)
    runs = list(db.scalars(stmt.order_by(Run.created_at.desc()).limit(min(limit, 200))))
    names = {u.id: u.display_name or u.username for u in db.scalars(select(User))}
    titles = {c.id: c.title for c in db.scalars(select(Conversation).where(Conversation.id.in_([r.conversation_id for r in runs])))} if runs else {}
    out = []
    for r in runs:
        st = r.stats or {}
        u = st.get("usage") or {}
        out.append({"id": r.id, "user": names.get(r.user_id, ""), "conversation": titles.get(r.conversation_id, ""), "mode": r.mode, "kb_mode": r.kb_mode,
                    "status": r.status, "model": r.model, "seconds": st.get("seconds", 0), "tool_calls": st.get("tool_calls", 0),
                    "llm_calls": st.get("llm_calls", 0), "tokens": int(u.get("input", 0)) + int(u.get("output", 0)), "cost": st.get("cost", 0),
                    "error": (r.error or "")[:200], "skills": [s.get("title") for s in (r.snapshot or {}).get("skills", [])],
                    "created_at": r.created_at.isoformat()})
    return out


@router.get("/admin/usage")
def admin_usage(days: int = 7, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    days = max(1, min(days, 30))
    from ..agent.hub import hub

    series = _series(db, days, None)
    statuses = dict(db.execute(select(Run.status, func.count()).where(Run.created_at >= _day_start(days - 1)).group_by(Run.status)).all())
    return {"series": series, "statuses": statuses, "active_runs": hub.active_count(),
            "totals": {"tokens": sum(s["input"] + s["output"] for s in series), "cost": round(sum(s["cost"] for s in series), 4),
                       "calls": sum(s["calls"] for s in series)}}
