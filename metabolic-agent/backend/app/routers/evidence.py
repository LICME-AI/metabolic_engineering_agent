"""证据夹与对比矩阵、证据报告导出。"""
from __future__ import annotations

import datetime as dt
import io
import re
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..files_util import store_bytes
from ..models import EvidenceItem, Project, User
from ..security import current_user
from ..knowledge.releases.selection import release_dependency

router = APIRouter(prefix="/api/evidence", tags=["evidence"])

# 对比矩阵的列:知识库里结构化字段就这些,缺的显示"未提取"
COLUMNS = [
    {"key": "host", "label": "宿主"},
    {"key": "strain", "label": "菌株"},
    {"key": "product", "label": "目标产物"},
    {"key": "modifications", "label": "基因改造"},
    {"key": "operations", "label": "改造类型"},
    {"key": "conditions", "label": "培养条件"},
    {"key": "measurements", "label": "测量指标"},
    {"key": "values", "label": "数值"},
    {"key": "control", "label": "对照"},
]


def item_dict(it: EvidenceItem) -> dict:
    return {"id": it.id, "kind": it.kind, "ref_id": it.ref_id, "title": it.title, "note": it.note, "project_id": it.project_id,
            "snapshot": it.snapshot or {}, "created_at": it.created_at.isoformat()}


def _cells(card: dict) -> dict:
    """一条记录在矩阵里的各格:值 + 是否已提取。"""
    mods = [m for m in card.get("modifications") or [] if m.get("gene")]
    ops = [m.get("operation") for m in card.get("modifications") or [] if m.get("operation")]
    meas = card.get("measurements") or []
    params = [m.get("parameter") for m in meas if m.get("parameter")]
    vals = [f"{m.get('value')} {m.get('unit') or ''}".strip() for m in meas if m.get("value") is not None]
    cond = card.get("conditions") or {}
    conds = [f"{k}={v}" for k, v in cond.items() if v is not None and v != ""] if isinstance(cond, dict) else []
    ctrl = card.get("control") or {}
    ctrls = [str(v) for v in (ctrl.values() if isinstance(ctrl, dict) else []) if v is not None and v != ""]
    raw = {
        "host": card.get("host"), "strain": card.get("strain"), "product": card.get("product"),
        "modifications": "、".join(m["gene"] for m in mods) or None,
        "operations": "、".join(dict.fromkeys(ops)) or None,
        "conditions": "；".join(conds) or None,
        "measurements": "、".join(dict.fromkeys(params)) or None,
        "values": "；".join(vals) or None,
        "control": "；".join(ctrls) or None,
    }
    return {k: {"value": v, "known": v is not None} for k, v in raw.items()}


@router.get("")
def list_items(project_id: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(EvidenceItem).where(EvidenceItem.user_id == user.id)
    if project_id is not None:
        stmt = stmt.where(EvidenceItem.project_id == (project_id or ""))
    items = list(db.scalars(stmt.order_by(EvidenceItem.created_at.desc())))
    names = {p.id: p.name for p in db.scalars(select(Project).where(Project.user_id == user.id))}
    return [{**item_dict(it), "project_name": names.get(it.project_id, "")} for it in items]


class ItemIn(BaseModel):
    kind: str = Field(pattern="^(record|chunk|paper|entity)$")
    ref_id: str = Field(min_length=1, max_length=200)
    title: str = ""
    note: str = ""
    project_id: str = ""


@router.post("", dependencies=[Depends(current_user),Depends(release_dependency)])
def add_item(body: ItemIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from ..kb import service

    if body.project_id:
        p = db.get(Project, body.project_id)
        if p is None or p.user_id != user.id:
            raise HTTPException(404, "项目不存在")
    exists = db.scalar(select(EvidenceItem).where(EvidenceItem.user_id == user.id, EvidenceItem.project_id == body.project_id,
                                                  EvidenceItem.kind == body.kind, EvidenceItem.ref_id == body.ref_id))
    if exists is not None:
        return item_dict(exists)
    snap, title = {}, body.title
    if body.kind == "record":
        rec = service.get_record(db, body.ref_id)
        if rec is None:
            raise HTTPException(404, "实验记录不存在")
        snap = dict(rec)
        title = title or f"{rec.get('case_id')} · {rec.get('host') or '未提取宿主'}"
    elif body.kind == "paper":
        pap = service.get_paper(db, body.ref_id)
        if pap is None:
            raise HTTPException(404, "论文不存在")
        snap = {k: pap.get(k) for k in ("case_id", "paper_id", "title", "records", "chunks", "source_kind", "_knowledge_release_id", "_kb_schema")}
        title = title or str(pap.get("title") or body.ref_id)[:200]
    elif body.kind == "entity":
        ent = service.get_entity(db, body.ref_id)
        if ent is None:
            raise HTTPException(404, "实体不存在")
        e = ent["entity"]
        snap = {"_knowledge_release_id": ent.get("_knowledge_release_id"), "_kb_schema": ent.get("_kb_schema"), "entity_id": e.get("entity_id"), "name": e.get("name"), "type": e.get("type"), "assertions": len(ent.get("assertions") or [])}
        title = title or f"{e.get('name') or body.ref_id}（{e.get('type')}）"
    it = EvidenceItem(user_id=user.id, project_id=body.project_id, kind=body.kind, ref_id=body.ref_id,
                      title=title[:400], note=body.note[:2000], snapshot=snap)
    db.add(it)
    db.commit()
    return item_dict(it)


@router.get("/{iid}/snapshot")
def saved_snapshot(iid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    item=db.get(EvidenceItem,iid)
    if item is None or item.user_id!=user.id:raise HTTPException(404,"收藏不存在")
    return item_dict(item)


class NoteIn(BaseModel):
    note: str = ""
    project_id: str | None = None


@router.patch("/{iid}")
def patch_item(iid: str, body: NoteIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    it = db.get(EvidenceItem, iid)
    if it is None or it.user_id != user.id:
        raise HTTPException(404, "证据夹里没有这一条")
    it.note = body.note[:2000]
    if body.project_id is not None:
        it.project_id = body.project_id
    db.commit()
    return item_dict(it)


@router.delete("/{iid}")
def delete_item(iid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    it = db.get(EvidenceItem, iid)
    if it is None or it.user_id != user.id:
        raise HTTPException(404, "证据夹里没有这一条")
    db.delete(it)
    db.commit()
    return {"ok": True}


@router.get("/matrix")
def matrix(project_id: str | None = None, ids: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """对比矩阵:证据夹里的实验记录并排比较,并统计信息缺口。ids 是逗号分隔的条目编号,给了就只比这几条。"""
    from ..kb import service

    stmt = select(EvidenceItem).where(EvidenceItem.user_id == user.id, EvidenceItem.kind == "record")
    if project_id is not None:
        stmt = stmt.where(EvidenceItem.project_id == (project_id or ""))
    picked = [x for x in (ids or "").split(",") if x.strip()]
    if picked:
        stmt = stmt.where(EvidenceItem.id.in_(picked))
    items = list(db.scalars(stmt.order_by(EvidenceItem.created_at)))
    from ..knowledge.releases.selection import selected_release, release_scope
    legacy_bundle = selected_release() if any(not it.snapshot for it in items) else None
    rows, gaps = [], {c["key"]: 0 for c in COLUMNS}
    for it in items:
        saved=dict(it.snapshot or {})
        if saved:
            rec = saved
        else:
            with release_scope(legacy_bundle):
                rec = service.get_record(db, it.ref_id)
        card = rec or saved
        cells = _cells(card)
        for k, v in cells.items():
            if not v["known"]:
                gaps[k] += 1
        rows.append({"item_id": it.id, "record_id": it.ref_id, "case_id": card.get("case_id"), "paper_title": card.get("paper_title"),
                     "note": it.note, "knowledge_release_id":card.get("_knowledge_release_id"), "completeness": card.get("completeness"), "review_status": card.get("review_status"),
                     "known_count": card.get("known_count"), "evidence_count": card.get("evidence_count"),
                     "missing_critical": card.get("missing_critical") or [], "cells": cells})
    total = len(rows) or 1
    return {"columns": COLUMNS, "rows": rows,
            "gaps": [{"key": c["key"], "label": c["label"], "missing": gaps[c["key"]], "total": len(rows),
                      "ratio": round(gaps[c["key"]] / total, 3)} for c in COLUMNS],
            "caveat": "这些记录都标记为信息不完整、尚未独立科学验收。空格是\"未提取\",不代表实验没有做,也不等于 0;测量指标或对照不一致时不能直接比较大小。"}


# ---------- 证据报告 ----------

def _md_report(user: User, project: Project | None, data: dict, question: str, conclusion: str) -> str:
    L: list[str] = []
    stamp = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    L.append(f"# 证据报告{'：' + project.name if project else ''}")
    L.append("")
    L.append(f"生成时间：{stamp} · 生成人：{user.display_name or user.username} · 条目：{len(data['rows'])} 条实验记录")
    L.append("")
    L.append("> " + data["caveat"])
    L.append("")
    if question.strip():
        L.append("## 研究问题")
        L.append("")
        L.append(question.strip())
        L.append("")
    if conclusion.strip():
        L.append("## 结论与判断")
        L.append("")
        L.append(conclusion.strip())
        L.append("")
    L.append("## 对比矩阵")
    L.append("")
    cols = data["columns"]
    L.append("| 记录 | 论文 | " + " | ".join(c["label"] for c in cols) + " |")
    L.append("|---|---|" + "---|" * len(cols))
    for r in data["rows"]:
        cells = " | ".join((r["cells"][c["key"]]["value"] or "未提取") for c in cols)
        L.append(f"| {r['record_id']} | {r['case_id']} | {cells} |")
    L.append("")
    L.append("## 信息缺口")
    L.append("")
    L.append("| 字段 | 未提取 | 占比 |")
    L.append("|---|---|---|")
    for g in data["gaps"]:
        L.append(f"| {g['label']} | {g['missing']} / {g['total']} | {round(g['ratio'] * 100)}% |")
    L.append("")
    L.append("## 条目明细")
    L.append("")
    for r in data["rows"]:
        L.append(f"### {r['case_id']} · {r['record_id']}")
        L.append("")
        L.append(f"- 论文：{r['paper_title'] or '未知'}")
        L.append(f"- 已提取字段：{r['known_count']} 项，字段级证据 {r['evidence_count']} 条")
        L.append(f"- 完整度：{r['completeness'] or '未知'}；科学验收：尚未独立科学验收")
        if r["missing_critical"]:
            L.append(f"- 未提取的关键字段：{'、'.join(r['missing_critical'][:12])}")
        if r["note"]:
            L.append(f"- 我的批注：{r['note']}")
        L.append("")
    return "\n".join(L)


def _docx_report(md_title: str, data: dict, question: str, conclusion: str, user: User, project: Project | None) -> bytes:
    import docx
    from docx.shared import Pt

    doc = docx.Document()
    doc.add_heading(md_title, level=0)
    stamp = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    doc.add_paragraph(f"生成时间：{stamp} · 生成人：{user.display_name or user.username} · 条目：{len(data['rows'])} 条实验记录")
    warn = doc.add_paragraph()
    run = warn.add_run(data["caveat"])
    run.italic = True
    run.font.size = Pt(9)
    if question.strip():
        doc.add_heading("研究问题", level=1)
        doc.add_paragraph(question.strip())
    if conclusion.strip():
        doc.add_heading("结论与判断", level=1)
        doc.add_paragraph(conclusion.strip())
    doc.add_heading("对比矩阵", level=1)
    cols = data["columns"]
    table = doc.add_table(rows=1, cols=2 + len(cols))
    table.style = "Light Grid Accent 1"
    hdr = table.rows[0].cells
    hdr[0].text, hdr[1].text = "记录", "论文"
    for i, c in enumerate(cols):
        hdr[2 + i].text = c["label"]
    for r in data["rows"]:
        cells = table.add_row().cells
        cells[0].text, cells[1].text = r["record_id"], r["case_id"] or ""
        for i, c in enumerate(cols):
            cells[2 + i].text = r["cells"][c["key"]]["value"] or "未提取"
    doc.add_heading("信息缺口", level=1)
    gt = doc.add_table(rows=1, cols=3)
    gt.style = "Light Grid Accent 1"
    h = gt.rows[0].cells
    h[0].text, h[1].text, h[2].text = "字段", "未提取", "占比"
    for g in data["gaps"]:
        c = gt.add_row().cells
        c[0].text, c[1].text, c[2].text = g["label"], f"{g['missing']} / {g['total']}", f"{round(g['ratio'] * 100)}%"
    doc.add_heading("条目明细", level=1)
    for r in data["rows"]:
        doc.add_heading(f"{r['case_id']} · {r['record_id']}", level=2)
        doc.add_paragraph(f"论文：{r['paper_title'] or '未知'}")
        doc.add_paragraph(f"已提取字段：{r['known_count']} 项，字段级证据 {r['evidence_count']} 条")
        doc.add_paragraph(f"完整度：{r['completeness'] or '未知'}；科学验收：尚未独立科学验收")
        if r["missing_critical"]:
            doc.add_paragraph("未提取的关键字段：" + "、".join(r["missing_critical"][:12]))
        if r["note"]:
            doc.add_paragraph("我的批注：" + r["note"])
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class ReportIn(BaseModel):
    project_id: str | None = None      # None = 不限项目;"" = 只要未归入项目的
    item_ids: list[str] = []           # 给了就只导出这几条
    question: str = ""
    conclusion: str = ""
    format: str = Field(default="docx", pattern="^(docx|md)$")
    save: bool = True


@router.post("/report")
def report(body: ReportIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    data = matrix(project_id=body.project_id, ids=",".join(body.item_ids) or None, user=user, db=db)
    if not data["rows"]:
        raise HTTPException(400, "证据夹里还没有实验记录,先把记录加入证据夹再导出报告")
    project = db.get(Project, body.project_id) if body.project_id else None
    if project is not None and project.user_id != user.id:
        raise HTTPException(404, "项目不存在")
    title = f"证据报告{'：' + project.name if project else ''}"
    stamp = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d-%H%M")
    base = re.sub(r"[^\w一-鿿-]+", "_", f"证据报告_{project.name if project else '全部'}_{stamp}")
    if body.format == "md":
        content = _md_report(user, project, data, body.question, body.conclusion).encode("utf-8")
        name, mime = base + ".md", "text/markdown; charset=utf-8"
    else:
        content = _docx_report(title, data, body.question, body.conclusion, user, project)
        name, mime = base + ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    # HTTP 头只能是 latin-1,中文文件名要按 RFC 5987 做百分号编码
    ascii_name = "report" + name[name.rfind("."):]
    headers = {"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"}
    if body.save:
        f = store_bytes(db, user_id=user.id, name=name, data=content, kind="report", project_id=body.project_id or None)
        headers["X-File-Id"] = f.id
    return StreamingResponse(io.BytesIO(content), media_type=mime, headers=headers)
