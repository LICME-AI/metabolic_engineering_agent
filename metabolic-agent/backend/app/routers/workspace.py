"""项目、材料文件、记忆、技能(只读的那部分)。"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from urllib.parse import quote
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db, now
from ..files_util import ALLOWED_EXT, DOC_EXT, IMAGE_EXT, LEGACY_HINT, TEXT_EXT, abs_path, extract_text, safe_name, store_bytes, was_cut
from ..models import Conversation, FileObj, Memory, Message, Project, Run, Skill, SkillVersion, User
from ..security import current_user
from ..knowledge.releases.selection import release_dependency

router = APIRouter(prefix="/api", tags=["workspace"])


def project_dict(p: Project, extra: dict | None = None) -> dict:
    return {"id": p.id, "name": p.name, "description": p.description, "is_example": p.is_example, "archived": p.archived,
            "created_at": p.created_at.isoformat(), "updated_at": p.updated_at.isoformat(), **(extra or {})}


def file_dict(f: FileObj) -> dict:
    return {"id": f.id, "name": f.name, "size": f.size, "kind": f.kind, "mime": f.mime, "project_id": f.project_id,
            "conversation_id": f.conversation_id, "run_id": f.run_id, "created_at": f.created_at.isoformat()}


def own_project(db: Session, user: User, pid: str) -> Project:
    p = db.get(Project, pid)
    if p is None or p.user_id != user.id:
        raise HTTPException(404, "项目不存在")
    return p


def own_file(db: Session, user: User, fid: str) -> FileObj:
    f = db.get(FileObj, fid)
    if f is None or f.user_id != user.id or f.deleted:
        raise HTTPException(404, "文件不存在")
    return f


# ---------- 项目 ----------

@router.get("/projects")
def list_projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    ps = list(db.scalars(select(Project).where(Project.user_id == user.id).order_by(Project.archived, Project.updated_at.desc())))
    ids = [p.id for p in ps]
    convs = dict(db.execute(select(Conversation.project_id, func.count()).where(Conversation.project_id.in_(ids), Conversation.deleted.is_(False))
                            .group_by(Conversation.project_id)).all()) if ids else {}
    files = dict(db.execute(select(FileObj.project_id, func.count()).where(FileObj.project_id.in_(ids), FileObj.deleted.is_(False), FileObj.kind == "material")
                            .group_by(FileObj.project_id)).all()) if ids else {}
    mems = dict(db.execute(select(Memory.scope_id, func.count()).where(Memory.scope == "project", Memory.scope_id.in_(ids)).group_by(Memory.scope_id)).all()) if ids else {}
    last = dict(db.execute(select(Conversation.project_id, func.max(Conversation.updated_at)).where(Conversation.project_id.in_(ids), Conversation.deleted.is_(False))
                           .group_by(Conversation.project_id)).all()) if ids else {}
    return [project_dict(p, {"conversations": convs.get(p.id, 0), "materials": files.get(p.id, 0), "memories": mems.get(p.id, 0),
                             "last_active": last[p.id].isoformat() if last.get(p.id) else None}) for p in ps]


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""


@router.post("/projects")
def create_project(body: ProjectIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = Project(user_id=user.id, name=body.name.strip(), description=body.description.strip()[:2000])
    db.add(p)
    db.commit()
    return project_dict(p)


class ProjectPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    archived: bool | None = None


@router.patch("/projects/{pid}")
def patch_project(pid: str, body: ProjectPatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = own_project(db, user, pid)
    if body.name is not None and body.name.strip():
        p.name = body.name.strip()[:120]
    if body.description is not None:
        p.description = body.description.strip()[:2000]
    if body.archived is not None:
        p.archived = body.archived
    p.updated_at = now()
    db.commit()
    return project_dict(p)


@router.delete("/projects/{pid}")
def delete_project(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """删除项目:会话和材料解除归属后保留,不连带删除。"""
    p = own_project(db, user, pid)
    for c in db.scalars(select(Conversation).where(Conversation.project_id == p.id)):
        c.project_id = None
    for f in db.scalars(select(FileObj).where(FileObj.project_id == p.id)):
        f.project_id = None
    for m in db.scalars(select(Memory).where(Memory.scope == "project", Memory.scope_id == p.id)):
        db.delete(m)
    # 证据夹条目也解除归属;如果"未归入项目"里已经有同一条,就不重复保留
    from ..models import EvidenceItem

    loose = {(e.kind, e.ref_id) for e in db.scalars(select(EvidenceItem).where(EvidenceItem.user_id == user.id, EvidenceItem.project_id == ""))}
    for e in db.scalars(select(EvidenceItem).where(EvidenceItem.user_id == user.id, EvidenceItem.project_id == p.id)):
        if (e.kind, e.ref_id) in loose:
            db.delete(e)
        else:
            e.project_id = ""
    db.delete(p)
    db.commit()
    return {"ok": True}


@router.get("/projects/{pid}")
def get_project(pid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = own_project(db, user, pid)
    convs = list(db.scalars(select(Conversation).where(Conversation.project_id == p.id, Conversation.deleted.is_(False), Conversation.hidden.is_(False))
                            .order_by(Conversation.updated_at.desc()).limit(50)))
    files = list(db.scalars(select(FileObj).where(FileObj.project_id == p.id, FileObj.deleted.is_(False)).order_by(FileObj.created_at.desc())))
    mems = list(db.scalars(select(Memory).where(Memory.scope == "project", Memory.scope_id == p.id).order_by(Memory.created_at.desc())))
    return {**project_dict(p),
            "conversations": [{"id": c.id, "title": c.title, "mode": c.mode, "updated_at": c.updated_at.isoformat()} for c in convs],
            "files": [file_dict(f) for f in files],
            "memories": [{"id": m.id, "content": m.content, "created_at": m.created_at.isoformat()} for m in mems]}


# ---------- 材料文件 ----------

@router.get("/files")
def list_files(kind: str | None = None, project_id: str | None = None, conversation_id: str | None = None,
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(FileObj).where(FileObj.user_id == user.id, FileObj.deleted.is_(False))
    if kind:
        stmt = stmt.where(FileObj.kind == kind)
    if project_id:
        stmt = stmt.where(FileObj.project_id == project_id)
    if conversation_id:
        stmt = stmt.where(FileObj.conversation_id == conversation_id)
    return [file_dict(f) for f in db.scalars(stmt.order_by(FileObj.created_at.desc()).limit(300))]


@router.post("/files")
async def upload_file(file: UploadFile = File(...), project_id: str | None = Form(None), conversation_id: str | None = Form(None),
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = get_settings()
    name = safe_name(file.filename or "未命名")
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, LEGACY_HINT.get(ext) or f"不支持这种格式({ext or '无扩展名'})。可以上传 PDF、Word、PPT、Excel、CSV、文本、图片等。")
    data = await file.read()
    if len(data) > s.upload_max_mb * 1024 * 1024:
        raise HTTPException(413, f"文件太大,单个文件不超过 {s.upload_max_mb} MB")
    if not data:
        raise HTTPException(400, "文件是空的")
    if project_id:
        own_project(db, user, project_id)
    if conversation_id:
        c = db.get(Conversation, conversation_id)
        if c is None or c.user_id != user.id:
            raise HTTPException(404, "会话不存在")
    f = store_bytes(db, user_id=user.id, name=name, data=data, kind="material", project_id=project_id, conversation_id=conversation_id)
    return file_dict(f)


@router.get("/files/formats")
def file_formats(_: User = Depends(current_user)):
    """能上传哪些格式、单个多大。前端的文件选择框和提示都读这里,和上传接口的校验是同一份清单。"""
    return {"extensions": sorted(ALLOWED_EXT), "max_mb": get_settings().upload_max_mb,
            "groups": {"文档": sorted(DOC_EXT), "图片": sorted(IMAGE_EXT), "文本与数据": sorted(TEXT_EXT), "压缩包": [".zip"]},
            "legacy": LEGACY_HINT}


@router.get("/files/{fid}/download")
def download_file(fid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f = own_file(db, user, fid)
    p = abs_path(f)
    if not p.exists():
        raise HTTPException(404, "文件内容已丢失")
    ext = f.name[f.name.rfind("."):] if "." in f.name else ""
    disp = f"attachment; filename=\"file{ext}\"; filename*=UTF-8''{quote(f.name)}"
    return FileResponse(p, media_type=f.mime, headers={"Content-Disposition": disp})


@router.get("/files/{fid}/text")
def file_text(fid: str, offset: int = 0, limit: int = Query(20000, le=200000), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """材料预览:取出纯文本的一段,前端的材料查看器用。"""
    f = own_file(db, user, fid)
    text = extract_text(abs_path(f), f.name)
    return {"id": f.id, "name": f.name, "total": len(text), "offset": offset, "text": text[offset:offset + limit],
            "readable": bool(text), "cut": was_cut(text)}


def _cell(v) -> str:
    """Excel 单元格的值变成给人看的字符串。"""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return f"{v:.10g}"
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d") if (v.hour, v.minute, v.second) == (0, 0, 0) else v.strftime("%Y-%m-%d %H:%M:%S")
    return str(v)[:500]


@router.get("/files/{fid}/sheets")
def file_sheets(fid: str, rows: int = Query(300, ge=1, le=1000), cols: int = Query(60, ge=1, le=200),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Excel 预览:每张工作表取前若干行,前端显示成表格。公式显示算好的值;文件里没存结果时显示公式本身。"""
    import openpyxl

    f = own_file(db, user, fid)
    p = abs_path(f)
    if not p.exists():
        raise HTTPException(404, "文件内容已丢失")
    try:
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        wf = openpyxl.load_workbook(p, read_only=True, data_only=False)
    except Exception:  # noqa: BLE001
        raise HTTPException(422, "这个表格文件打不开,可能已损坏,或者不是 xlsx 格式")
    out = []
    try:
        for ws, wsf in list(zip(wb.worksheets, wf.worksheets))[:20]:
            data: list[list[str]] = []
            for r, rf in zip(ws.iter_rows(max_row=rows, max_col=cols, values_only=True),
                             wsf.iter_rows(max_row=rows, max_col=cols, values_only=True)):
                data.append([_cell(v if v is not None else fv) for v, fv in zip(r, rf)])
            while data and not any(data[-1]):       # 去掉末尾的空行
                data.pop()
            width = max((max((i for i, v in enumerate(r) if v), default=-1) + 1 for r in data), default=0)
            total_rows, total_cols = ws.max_row or len(data), ws.max_column or width
            out.append({"name": ws.title, "rows": [r[:width] for r in data], "total_rows": max(total_rows, len(data)),
                        "total_cols": max(total_cols, width), "cut": total_rows > rows or total_cols > cols})
    finally:
        wb.close()
        wf.close()
    return {"sheets": out}


@router.patch("/files/{fid}")
def patch_file(fid: str, project_id: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f = own_file(db, user, fid)
    if project_id:
        own_project(db, user, project_id)
    f.project_id = project_id or None
    db.commit()
    return file_dict(f)


@router.delete("/files/{fid}")
def delete_file(fid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    f = own_file(db, user, fid)
    f.deleted = True
    db.commit()
    return {"ok": True}


# ---------- 记忆 ----------

def mem_dict(m: Memory, names: dict[str, str] | None = None) -> dict:
    return {"id": m.id, "scope": m.scope, "scope_id": m.scope_id, "scope_name": (names or {}).get(m.scope_id, ""),
            "content": m.content, "created_at": m.created_at.isoformat(), "updated_at": m.updated_at.isoformat()}


@router.get("/memories")
def list_memories(scope: str | None = None, scope_id: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Memory).where(Memory.user_id == user.id)
    if scope:
        stmt = stmt.where(Memory.scope == scope)
    if scope_id:
        stmt = stmt.where(Memory.scope_id == scope_id)
    ms = list(db.scalars(stmt.order_by(Memory.created_at.desc()).limit(300)))
    names = {p.id: p.name for p in db.scalars(select(Project).where(Project.user_id == user.id))}
    names.update({c.id: c.title for c in db.scalars(select(Conversation).where(Conversation.user_id == user.id))})
    return [mem_dict(m, names) for m in ms]


class MemoryIn(BaseModel):
    content: str = Field(min_length=1, max_length=1000)
    scope: str = "user"
    scope_id: str = ""


@router.post("/memories")
def create_memory(body: MemoryIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if body.scope not in ("user", "project", "conversation"):
        raise HTTPException(400, "范围不对")
    if body.scope == "project" and body.scope_id:
        own_project(db, user, body.scope_id)
    m = Memory(user_id=user.id, scope=body.scope, scope_id=body.scope_id if body.scope != "user" else "", content=body.content.strip())
    db.add(m)
    db.commit()
    return mem_dict(m)


@router.patch("/memories/{mid}")
def patch_memory(mid: str, body: MemoryIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = db.get(Memory, mid)
    if m is None or m.user_id != user.id:
        raise HTTPException(404, "没有这条记忆")
    m.content, m.updated_at = body.content.strip(), now()
    db.commit()
    return mem_dict(m)


@router.delete("/memories/{mid}")
def delete_memory(mid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = db.get(Memory, mid)
    if m is None or m.user_id != user.id:
        raise HTTPException(404, "没有这条记忆")
    db.delete(m)
    db.commit()
    return {"ok": True}


# ---------- 技能(用户视角:看清单、临时停用) ----------

@router.get("/skills")
def list_skills(user: User = Depends(current_user), db: Session = Depends(get_db)):
    off = set((user.prefs or {}).get("disabled_skills") or [])
    out = []
    for sk in db.scalars(select(Skill).order_by(Skill.name)):
        ver = db.scalar(select(SkillVersion).where(SkillVersion.skill_id == sk.id, SkillVersion.version == sk.current_version))
        out.append({"id": sk.id, "name": sk.name, "title": sk.title, "description": sk.description, "enabled": sk.enabled,
                    "version": sk.current_version, "disabled_by_me": sk.name in off,
                    "content": ver.content if ver else "", "updated_at": sk.updated_at.isoformat()})
    return out


class SkillToggle(BaseModel):
    name: str
    disabled: bool


@router.post("/skills/toggle")
def toggle_skill(body: SkillToggle, user: User = Depends(current_user), db: Session = Depends(get_db)):
    prefs = dict(user.prefs or {})
    off = set(prefs.get("disabled_skills") or [])
    off.add(body.name) if body.disabled else off.discard(body.name)
    prefs["disabled_skills"] = sorted(off)
    u = db.get(User, user.id)
    u.prefs = prefs
    db.commit()
    return {"disabled_skills": prefs["disabled_skills"]}


# ---------- 工作台首页 ----------

@router.get("/home", dependencies=[Depends(current_user),Depends(release_dependency)])
def home(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from ..kb import service

    convs = list(db.scalars(select(Conversation).where(Conversation.user_id == user.id, Conversation.deleted.is_(False), Conversation.hidden.is_(False))
                            .order_by(Conversation.updated_at.desc()).limit(6)))
    pnames = {p.id: p.name for p in db.scalars(select(Project).where(Project.user_id == user.id))}
    msg_counts = dict(db.execute(select(Message.conversation_id, func.count()).where(Message.conversation_id.in_([c.id for c in convs]))
                                 .group_by(Message.conversation_id)).all()) if convs else {}
    runs = list(db.scalars(select(Run).where(Run.user_id == user.id).order_by(Run.created_at.desc()).limit(50)))
    done = [r for r in runs if r.status == "completed"]
    kb = service.overview(db)
    stats = {
        "conversations": db.scalar(select(func.count()).select_from(Conversation).where(Conversation.user_id == user.id, Conversation.deleted.is_(False), Conversation.hidden.is_(False))),
        "messages": db.scalar(select(func.count()).select_from(Message).where(Message.user_id == user.id, Message.role == "user")),
        "materials": db.scalar(select(func.count()).select_from(FileObj).where(FileObj.user_id == user.id, FileObj.kind == "material", FileObj.deleted.is_(False))),
        "projects": db.scalar(select(func.count()).select_from(Project).where(Project.user_id == user.id, Project.archived.is_(False))),
        "avg_seconds": round(sum((r.stats or {}).get("seconds", 0) for r in done) / len(done), 1) if done else 0,
        "tokens_today": __import__("app.agent.manager", fromlist=["tokens_today"]).tokens_today(db, user.id),
    }
    return {"user": {"display_name": user.display_name or user.username, "is_admin": user.is_admin},
            "stats": stats, "kb": {"counts": kb["counts"], "dataset": kb.get("dataset"), "evidence_statistics": kb.get("evidence_statistics"),
                                   "field_coverage": kb["field_coverage"], "vector_status": kb["vector_status"],
                                   "hosts": [dict(row, name=row.get("label") or row.get("name")) for row in kb["hosts"]
                                             if (row.get("label") or row.get("name")) != "未提取宿主"][:6],
                                   "products": kb["products"][:6], "papers": len(kb["papers"])},
            "recent": [{"id": c.id, "title": c.title, "mode": c.mode, "kb_mode": c.kb_mode, "project": pnames.get(c.project_id or "", ""),
                        "messages": msg_counts.get(c.id, 0), "updated_at": c.updated_at.isoformat()} for c in convs],
            "projects": [{"id": p, "name": n} for p, n in list(pnames.items())[:8]]}
