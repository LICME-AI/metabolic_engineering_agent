"""会话、消息、运行。所有查询都带 user_id 条件,不同账号之间互相看不到。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..agent import manager
from ..agent.hub import hub
from ..db import get_db, now
from ..models import Citation, Conversation, FileObj, Message, Project, Run, RunEvent, User
from ..runtime import effective_limit, get_cfg
from ..security import current_user

router = APIRouter(prefix="/api", tags=["chat"])
MODES, KB_MODES = {"qa", "task"}, {"none", "text", "hybrid"}


def conv_dict(c: Conversation, extra: dict | None = None) -> dict:
    return {"id": c.id, "title": c.title, "project_id": c.project_id, "mode": c.mode, "kb_mode": c.kb_mode, "model_id": c.model_id or "",
            "created_at": c.created_at.isoformat(), "updated_at": c.updated_at.isoformat(), **(extra or {})}


def msg_dict(db: Session, m: Message, cite_cache: dict[str, dict] | None = None) -> dict:
    meta = m.meta or {}
    d = {"id": m.id, "role": m.role, "content": m.content, "run_id": m.run_id, "attachments": m.attachments or [], "meta": meta,
         "created_at": m.created_at.isoformat()}
    if m.role == "assistant":
        tags = list(dict.fromkeys((meta.get("citations") or []) + (meta.get("retrieved") or [])))
        if cite_cache is not None:
            d["citations"] = [cite_cache[t] for t in tags if t in cite_cache]
        else:
            d["citations"] = manager.citations_for(db, m.conversation_id, tags)
    return d


def own_conv(db: Session, user: User, conv_id: str) -> Conversation:
    c = db.get(Conversation, conv_id)
    if c is None or c.user_id != user.id or c.deleted:
        raise HTTPException(404, "会话不存在")
    return c


def _check_can_run(db: Session, user: User, c: Conversation) -> None:
    """发消息和重新生成之前都要过的两道关:有没有额度、排队的是不是太多。"""
    from .models import resolve

    if not resolve(db, user, c.model_id)["own"]:
        limit = effective_limit(user.daily_token_limit)
        if limit <= 0:
            raise HTTPException(403, manager.NO_QUOTA)
        if manager.tokens_today(db, user.id) >= limit:
            raise HTTPException(403, "今天的用量已经到上限,明天再继续;也可以请管理员调整上限,或换用自己密钥的模型。")
    # 超过"每个账号同时进行"上限的会排队;排队的也不能无限多
    waiting = db.scalar(select(func.count()).select_from(Run).where(Run.user_id == user.id, Run.status.in_(manager.ACTIVE))) or 0
    if waiting >= max(3, get_cfg()["limits"]["concurrent_per_user"] * 3):
        raise HTTPException(429, "你同时在跑和在排队的回答太多了,等其中一个结束再发")


def own_run(db: Session, user: User, run_id: str) -> Run:
    r = db.get(Run, run_id)
    if r is None or (r.user_id != user.id and not user.is_admin):
        raise HTTPException(404, "运行不存在")
    return r


# ---------- 会话 ----------

@router.get("/conversations")
def list_conversations(project_id: str | None = None, q: str | None = None, limit: int = Query(60, le=200),
                       user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Conversation).where(Conversation.user_id == user.id, Conversation.deleted.is_(False), Conversation.hidden.is_(False))
    if project_id:
        stmt = stmt.where(Conversation.project_id == project_id)
    if q:
        stmt = stmt.where(Conversation.title.ilike(f"%{q}%"))
    convs = list(db.scalars(stmt.order_by(Conversation.updated_at.desc()).limit(limit)))
    counts = dict(db.execute(select(Message.conversation_id, func.count()).where(Message.conversation_id.in_([c.id for c in convs]))
                             .group_by(Message.conversation_id)).all()) if convs else {}
    active = set(db.scalars(select(Run.conversation_id).where(Run.user_id == user.id, Run.status.in_(manager.ACTIVE))))
    return [conv_dict(c, {"messages": counts.get(c.id, 0), "running": c.id in active}) for c in convs]


class ConvIn(BaseModel):
    project_id: str | None = None
    mode: str = "qa"
    kb_mode: str = "hybrid"
    title: str = "新会话"
    model_id: str | None = Field(default=None, max_length=32)


@router.post("/conversations")
def create_conversation(body: ConvIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if body.mode not in MODES or body.kb_mode not in KB_MODES:
        raise HTTPException(400, "模式不对")
    if body.project_id:
        p = db.get(Project, body.project_id)
        if p is None or p.user_id != user.id:
            raise HTTPException(404, "项目不存在")
    c = Conversation(user_id=user.id, project_id=body.project_id, mode=body.mode, kb_mode=body.kb_mode, title=body.title[:200] or "新会话",
                     model_id=body.model_id or None)
    db.add(c)
    db.commit()
    return conv_dict(c)


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = own_conv(db, user, conv_id)
    msgs = list(db.scalars(select(Message).where(Message.conversation_id == c.id).order_by(Message.created_at, Message.role.desc())))
    cache = {x.tag: manager.citation_dict(x) for x in db.scalars(select(Citation).where(Citation.conversation_id == c.id))}
    run = db.scalar(select(Run).where(Run.conversation_id == c.id, Run.status.in_(manager.ACTIVE)).order_by(Run.created_at.desc()))
    files = list(db.scalars(select(FileObj).where(FileObj.conversation_id == c.id, FileObj.user_id == user.id, FileObj.deleted.is_(False)).order_by(FileObj.created_at)))
    return {**conv_dict(c), "messages": [msg_dict(db, m, cache) for m in msgs],
            "active_run": {"id": run.id, "status": run.status, "assistant_message_id": run.assistant_message_id} if run else None,
            "files": [{"id": f.id, "name": f.name, "size": f.size, "kind": f.kind, "mime": f.mime, "run_id": f.run_id} for f in files]}


class ConvPatch(BaseModel):
    title: str | None = None
    mode: str | None = None
    kb_mode: str | None = None
    project_id: str | None = None
    model_id: str | None = Field(default=None, max_length=32)


@router.patch("/conversations/{conv_id}")
def patch_conversation(conv_id: str, body: ConvPatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = own_conv(db, user, conv_id)
    if body.title is not None:
        c.title = body.title.strip()[:200] or c.title
    if body.mode is not None:
        if body.mode not in MODES:
            raise HTTPException(400, "模式不对")
        c.mode = body.mode
    if body.kb_mode is not None:
        if body.kb_mode not in KB_MODES:
            raise HTTPException(400, "知识库设置不对")
        c.kb_mode = body.kb_mode
    if body.project_id is not None:
        if body.project_id:
            p = db.get(Project, body.project_id)
            if p is None or p.user_id != user.id:
                raise HTTPException(404, "项目不存在")
        c.project_id = body.project_id or None
    if body.model_id is not None:
        c.model_id = body.model_id or None
    db.commit()
    return conv_dict(c)


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = own_conv(db, user, conv_id)
    for r in db.scalars(select(Run).where(Run.conversation_id == c.id, Run.status.in_(manager.ACTIVE))):
        manager.stop_run(r.id)
    c.deleted = True
    db.commit()
    return {"ok": True}


# ---------- 消息与运行 ----------

class MessageIn(BaseModel):
    knowledge_release_id: str | None = Field(default=None,pattern=r"^kbr_[a-f0-9]{64}$")
    content: str = Field(min_length=1, max_length=20000)
    client_msg_id: str | None = Field(default=None, max_length=64)
    attachments: list[str] = []
    mode: str | None = None
    kb_mode: str | None = None
    model_id: str | None = Field(default=None, max_length=32)    # 不传 = 不改这个会话选的模型;空字符串 = 改回站点默认


@router.post("/conversations/{conv_id}/messages")
def send_message(conv_id: str, body: MessageIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = own_conv(db, user, conv_id)
    if body.mode in MODES:
        c.mode = body.mode
    if body.kb_mode in KB_MODES:
        c.kb_mode = body.kb_mode
    if body.model_id is not None:
        c.model_id = body.model_id or None
    if manager.has_active_run(db, c.id):
        # 同一条消息重复提交:直接返回原来那次运行;否则提示等上一条跑完
        if body.client_msg_id:
            old = db.scalar(select(Message).where(Message.conversation_id == c.id, Message.client_msg_id == body.client_msg_id))
            if old is not None and old.run_id:
                run = db.get(Run, old.run_id)
                return {"run_id": run.id, "user_message": msg_dict(db, old), "assistant_message": msg_dict(db, db.get(Message, run.assistant_message_id)), "duplicate": True}
        raise HTTPException(409, "上一条还在回答中,等它结束或先点停止")
    _check_can_run(db, user, c)
    if body.attachments:
        owned = set(db.scalars(select(FileObj.id).where(FileObj.id.in_(body.attachments), FileObj.user_id == user.id)))
        for f in db.scalars(select(FileObj).where(FileObj.id.in_(owned), FileObj.conversation_id.is_(None), FileObj.project_id.is_(None))):
            f.conversation_id = c.id          # 发消息时带上的临时附件,归到这个会话
        body.attachments = [a for a in body.attachments if a in owned]
    run, um, am, dup = manager.start_run(db, user, c, body.content.strip(), attachments=body.attachments, client_msg_id=body.client_msg_id, knowledge_release_id=body.knowledge_release_id)
    return {"run_id": run.id, "user_message": msg_dict(db, um), "assistant_message": msg_dict(db, am), "duplicate": dup,
            "conversation": conv_dict(c)}


@router.post("/conversations/{conv_id}/regenerate")
def regenerate(conv_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = own_conv(db, user, conv_id)
    if manager.has_active_run(db, c.id):
        raise HTTPException(409, "还在回答中")
    um = db.scalar(select(Message).where(Message.conversation_id == c.id, Message.role == "user").order_by(Message.created_at.desc()))
    if um is None:
        raise HTTPException(400, "没有可以重新生成的问题")
    _check_can_run(db, user, c)
    old = db.scalar(select(Message).where(Message.conversation_id == c.id, Message.role == "assistant", Message.run_id == um.run_id))
    run, am = manager.rerun(db, user, c, um, old)
    return {"run_id": run.id, "user_message": msg_dict(db, um), "assistant_message": msg_dict(db, am)}


@router.get("/runs/{run_id}/events")
def run_events(run_id: str, after: int = 0, user: User = Depends(current_user), db: Session = Depends(get_db)):
    own_run(db, user, run_id)
    return StreamingResponse(manager.stream_events(run_id, after), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/runs/{run_id}/trace")
def run_trace(run_id: str, full: bool = False, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """一次运行的过程记录(步骤、证据、核验),给"查看过程"和运行日志用。"""
    r = own_run(db, user, run_id)
    stmt = select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.seq)
    if not full:
        stmt = stmt.where(RunEvent.type.notin_(("delta", "thinking")))
    events = [{"seq": e.seq, "type": e.type, "data": e.data, "at": e.created_at.isoformat()} for e in db.scalars(stmt)]
    return {"run": {"id": r.id, "status": r.status, "mode": r.mode, "kb_mode": r.kb_mode, "model": r.model, "stats": r.stats, "snapshot": r.snapshot,
                    "error": r.error, "created_at": r.created_at.isoformat(), "ended_at": r.ended_at.isoformat() if r.ended_at else None},
            "events": events}


@router.post("/runs/{run_id}/stop")
def stop(run_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = own_run(db, user, run_id)
    if not manager.stop_run(run_id) and r.status in manager.ACTIVE:
        # 进程已经不在了(例如后端重启过),直接把状态收尾
        r.status, r.ended_at = "stopped", now()
        db.commit()
    return {"ok": True}


class AnswerIn(BaseModel):
    request_id: str
    answers: list[dict]


@router.post("/runs/{run_id}/answer")
def answer(run_id: str, body: AnswerIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    own_run(db, user, run_id)
    clean = [{"id": str(a.get("id", "")), "selected": [str(x) for x in a.get("selected") or []], **({"custom": str(a["custom"])} if a.get("custom") else {})}
             for a in body.answers]
    if not manager.answer_question(run_id, body.request_id, clean):
        raise HTTPException(409, "这个问题已经不需要回答了")
    return {"ok": True}


@router.get("/conversations/{conv_id}/citations/{tag}")
def citation_detail(conv_id: str, tag: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """点开一条引用:返回证据本身,以及它在原文里的位置和前后文。"""
    from ..kb import service

    c = own_conv(db, user, conv_id)
    row = db.scalar(select(Citation).where(Citation.conversation_id == c.id, Citation.tag == tag))
    if row is None:
        raise HTTPException(404, "没有这条证据")
    d = manager.citation_dict(row)
    d["quote"] = row.quote
    ex = row.extra or {}
    if ex.get('knowledge_snapshot') is not None:
        from ..knowledge.snapshots import replay_citation
        return replay_citation(d, ex)
    if row.kind == "neo4j":
        # Historical citations replay their persisted payload, never the moving graph pointer.
        d["neo4j"] = {k: ex.get(k) for k in ["entity_release_id", "quality_release_id",
                                             "snapshot_sha256", "evidence_type", "snapshot"]}
        if ex.get('evidence_type') in {'semantic_source_passage', 'published_source_passage'}:
            passage = ex['snapshot']['passage']
            d['source'] = {k: passage.get(k) for k in ['case_id', 'paper_id', 'title', 'text', 'start', 'end',
                'line_start', 'line_end', 'total_lines', 'total_chars', 'source_sha256']}
            d['source'].update(focus={'start': passage['start'], 'end': passage['end']},
                               generated_ranges=[], evidence=[], frozen_snapshot=True)
        return d
    from ..kb.dataset import use_dataset
    from ..knowledge.contracts import KnowledgeError
    try:
        with use_dataset(ex.get("kb_schema") or "public"):
            if row.kind in ("chunk", "source", "field") and ex.get("case_id") and ex.get("start") is not None and ex.get("end") is not None:
                d["source"] = service.read_source(db, ex["case_id"], start=int(ex["start"]), end=int(ex["end"]), pad=500)
            if row.kind == "material" and ex.get("file_id"):
                # 材料引用:带上原文件的信息,页面上可以直接点开那份文件
                f = db.get(FileObj, ex["file_id"])
                if f is not None and f.user_id == user.id and not f.deleted:
                    d["file"] = {"id": f.id, "name": f.name, "size": f.size, "kind": f.kind, "mime": f.mime}
            if row.record_id:
                rec = service.get_record(db, row.record_id)
                if rec:
                    d["record"] = {k: rec.get(k) for k in ("record_id", "case_id", "paper_title", "host", "strain", "product", "modifications", "measurements",
                                                           "completeness", "review_status", "known_count", "missing_critical", "evidence_count")}
    except KnowledgeError:
        import logging
        import traceback
        logging.getLogger(__name__).warning('Legacy citation source unavailable:\n%s', traceback.format_exc())
        d['knowledge_unavailable'] = True
        d['source_notice'] = '知识服务暂时不可用；仅显示原会话已保存的引用文字。'
    return d
