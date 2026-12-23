"""检索对照:同一个问题按三种知识库配置各跑一遍,并排比较回答、引用和核验结果。支持成批的问题。"""
from __future__ import annotations

import csv
import io
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..agent import manager
from ..db import SessionLocal, get_db
from ..models import CompareBatch, CompareExperiment, Conversation, Message, Run, User
from ..runtime import effective_limit
from ..security import current_user

router = APIRouter(prefix="/api/compare", tags=["compare"])
ARMS = [("none", "不查知识库"), ("text", "只用文本检索"), ("hybrid", "文本加图谱")]


def _check_quota(db: Session, user: User) -> None:
    """检索对照固定用站点的默认模型,所以一定要有站点额度。"""
    limit = effective_limit(user.daily_token_limit)
    if limit <= 0:
        raise HTTPException(403, "这个账号还没有分到额度,检索对照用的是站点的模型,请先联系管理员分配额度。")
    if manager.tokens_today(db, user.id) >= limit:
        raise HTTPException(403, "今天的用量已经到上限,明天再继续,或请管理员调整上限。")


def _launch(db: Session, user: User, question: str, batch_id: str | None = None) -> CompareExperiment:
    exp = CompareExperiment(user_id=user.id, question=question, batch_id=batch_id, arms=[])
    db.add(exp)
    db.flush()
    arms = []
    for kb_mode, label in ARMS:
        conv = Conversation(user_id=user.id, mode="qa", kb_mode=kb_mode, title=f"[对照·{label}] {question[:24]}", hidden=True, compare_id=exp.id)
        db.add(conv)
        db.flush()
        run, _um, am, _dup = manager.start_run(db, user, conv, question, compare_id=exp.id)
        arms.append({"kb_mode": kb_mode, "label": label, "conversation_id": conv.id, "run_id": run.id, "message_id": am.id})
    exp.arms = arms
    db.commit()
    return exp


def _arm_view(db: Session, arm: dict, full: bool) -> dict:
    run = db.get(Run, arm["run_id"])
    msg = db.get(Message, arm.get("message_id")) if arm.get("message_id") else None
    meta = (msg.meta if msg else None) or {}
    stats = (run.stats if run else None) or {}
    usage = stats.get("usage") or {}
    v = (meta.get("verify") or {}).get("summary") or {}
    out = {"kb_mode": arm["kb_mode"], "label": arm["label"], "run_id": arm["run_id"], "conversation_id": arm["conversation_id"],
           "status": run.status if run else "missing", "citations": len(meta.get("citations") or []), "retrieved": len(meta.get("retrieved") or []),
           "removed_tags": meta.get("removed_tags", 0), "verify": v, "seconds": stats.get("seconds", 0), "tool_calls": stats.get("tool_calls", 0),
           "tokens": int(usage.get("input", 0)) + int(usage.get("output", 0)), "cost": stats.get("cost", 0), "chars": len(msg.content) if msg else 0}
    if full:
        out["content"] = msg.content if msg else ""
        out["claims"] = (meta.get("verify") or {}).get("claims") or []
        out["cites"] = manager.citations_for(db, arm["conversation_id"], meta.get("citations") or [])
    return out


def exp_view(db: Session, exp: CompareExperiment, full: bool = False) -> dict:
    arms = [_arm_view(db, a, full) for a in exp.arms or []]
    return {"id": exp.id, "question": exp.question, "batch_id": exp.batch_id, "created_at": exp.created_at.isoformat(),
            "done": all(a["status"] not in manager.ACTIVE for a in arms), "arms": arms}


class CompareIn(BaseModel):
    question: str = Field(min_length=2, max_length=4000)


@router.post("")
def create(body: CompareIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _check_quota(db, user)
    busy = db.scalar(select(func.count()).select_from(Run).where(Run.user_id == user.id, Run.status.in_(manager.ACTIVE))) or 0
    if busy >= 3:
        raise HTTPException(429, "你还有任务在跑,等它们结束再开始对照")
    return exp_view(db, _launch(db, user, body.question.strip()))


@router.get("")
def list_experiments(limit: int = 30, user: User = Depends(current_user), db: Session = Depends(get_db)):
    exps = list(db.scalars(select(CompareExperiment).where(CompareExperiment.user_id == user.id).order_by(CompareExperiment.created_at.desc()).limit(min(limit, 100))))
    return [exp_view(db, e) for e in exps]


@router.get("/batches")
def list_batches(user: User = Depends(current_user), db: Session = Depends(get_db)):
    bs = list(db.scalars(select(CompareBatch).where(CompareBatch.user_id == user.id).order_by(CompareBatch.created_at.desc()).limit(30)))
    return [{"id": b.id, "name": b.name, "status": b.status, "questions": len(b.questions or []), "created_at": b.created_at.isoformat()} for b in bs]


class BatchIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    questions: list[str] = Field(min_length=1, max_length=30)


def _run_batch(batch_id: str, user_id: str) -> None:
    """一个问题三路跑完再跑下一个,避免占满并发。"""
    with SessionLocal() as db:
        batch, user = db.get(CompareBatch, batch_id), db.get(User, user_id)
        questions = list(batch.questions or [])
    for q in questions:
        with SessionLocal() as db:
            if db.get(CompareBatch, batch_id).status == "stopped":
                return
            exp = _launch(db, db.get(User, user_id), q, batch_id=batch_id)
            run_ids = [a["run_id"] for a in exp.arms]
        deadline = time.time() + 900
        while time.time() < deadline:
            time.sleep(2)
            with SessionLocal() as db:
                if all(db.get(Run, r).status not in manager.ACTIVE for r in run_ids):
                    break
    with SessionLocal() as db:
        b = db.get(CompareBatch, batch_id)
        if b.status == "running":
            b.status = "completed"
            db.commit()
    _ = user


@router.post("/batches")
def create_batch(body: BatchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    qs = [q.strip() for q in body.questions if q.strip()]
    if not qs:
        raise HTTPException(400, "没有有效的问题")
    _check_quota(db, user)
    if db.scalar(select(CompareBatch).where(CompareBatch.user_id == user.id, CompareBatch.status == "running")) is not None:
        raise HTTPException(409, "已有一批对照在运行,等它结束或先停止")
    b = CompareBatch(user_id=user.id, name=body.name.strip(), questions=qs, status="running")
    db.add(b)
    db.commit()
    threading.Thread(target=_run_batch, args=(b.id, user.id), daemon=True, name=f"batch-{b.id[:8]}").start()
    return {"id": b.id, "name": b.name, "status": b.status, "questions": len(qs)}


def _own_batch(db: Session, user: User, bid: str) -> CompareBatch:
    b = db.get(CompareBatch, bid)
    if b is None or b.user_id != user.id:
        raise HTTPException(404, "没有这批对照")
    return b


@router.get("/batches/{bid}")
def get_batch(bid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    b = _own_batch(db, user, bid)
    exps = list(db.scalars(select(CompareExperiment).where(CompareExperiment.batch_id == b.id).order_by(CompareExperiment.created_at)))
    views = [exp_view(db, e) for e in exps]
    # 按三路汇总:平均引用数、核验支持率、平均耗时与 token
    summary = []
    for kb_mode, label in ARMS:
        arms = [a for v in views for a in v["arms"] if a["kb_mode"] == kb_mode and a["status"] == "completed"]
        n = len(arms) or 1
        checked = sum(a["verify"].get("supported", 0) + a["verify"].get("partial", 0) + a["verify"].get("unsupported", 0) for a in arms)
        summary.append({"kb_mode": kb_mode, "label": label, "finished": len(arms),
                        "avg_citations": round(sum(a["citations"] for a in arms) / n, 2),
                        "support_rate": round(sum(a["verify"].get("supported", 0) for a in arms) / checked, 3) if checked else None,
                        "unchecked": sum(a["verify"].get("unchecked", 0) for a in arms),
                        "avg_seconds": round(sum(a["seconds"] for a in arms) / n, 1), "avg_tokens": round(sum(a["tokens"] for a in arms) / n)})
    return {"id": b.id, "name": b.name, "status": b.status, "total": len(b.questions or []), "done": sum(1 for v in views if v["done"]),
            "created_at": b.created_at.isoformat(), "experiments": views, "summary": summary}


@router.post("/batches/{bid}/stop")
def stop_batch(bid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    b = _own_batch(db, user, bid)
    b.status = "stopped"
    db.commit()
    return {"ok": True}


@router.get("/batches/{bid}/export.csv")
def export_batch(bid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    b = _own_batch(db, user, bid)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["问题", "配置", "状态", "引用数", "检索到的证据数", "核验-支持", "核验-部分支持", "核验-不支持", "未核验(无编号)", "耗时(秒)", "工具调用", "token", "回答"])
    for e in db.scalars(select(CompareExperiment).where(CompareExperiment.batch_id == b.id).order_by(CompareExperiment.created_at)):
        for a in exp_view(db, e, full=True)["arms"]:
            v = a["verify"]
            w.writerow([e.question, a["label"], a["status"], a["citations"], a["retrieved"], v.get("supported", 0), v.get("partial", 0),
                        v.get("unsupported", 0), v.get("unchecked", 0), a["seconds"], a["tool_calls"], a["tokens"], a.get("content", "")])
    data = ("﻿" + buf.getvalue()).encode("utf-8")
    return StreamingResponse(io.BytesIO(data), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename=compare-{b.id[:8]}.csv"})


class AdoptIn(BaseModel):
    kb_mode: str


@router.post("/{eid}/adopt")
def adopt(eid: str, body: AdoptIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """选定对照里的一栏继续对话:把那一栏的会话从隐藏改成普通会话。"""
    e = db.get(CompareExperiment, eid)
    if e is None or e.user_id != user.id:
        raise HTTPException(404, "没有这次对照")
    arm = next((a for a in e.arms or [] if a["kb_mode"] == body.kb_mode), None)
    conv = db.get(Conversation, arm["conversation_id"]) if arm else None
    if conv is None:
        raise HTTPException(404, "没有这一栏")
    conv.hidden = False
    conv.title = f"{e.question[:40]}（{arm['label']}）"
    db.commit()
    return {"conversation_id": conv.id}


@router.get("/{eid}")
def get_experiment(eid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    e = db.get(CompareExperiment, eid)
    if e is None or e.user_id != user.id:
        raise HTTPException(404, "没有这次对照")
    return exp_view(db, e, full=True)
