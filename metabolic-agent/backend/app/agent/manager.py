"""运行管理器:一条用户消息 → 一次运行。负责准备工作区、启动 dsh、把 dsh 的事件翻译成界面看得懂的过程,
以及收尾(引用清洗、结果文件、引用核验、推荐追问)、停止、超时和重启后的恢复。"""
from __future__ import annotations

import datetime as dt
import json
import logging
import queue
import re
import shutil
import threading
import time
import traceback
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal, now
from ..files_util import abs_path, store_bytes
from ..models import Citation, Conversation, FileObj, Memory, Message, Project, Run, RunEvent, UsageLedger, User, Verification
from ..runtime import effective_limit, get_cfg
from . import sandbox
from .gateway import _record
from .hub import RunContext, hub
from .result_files import read_result
from .skills_seed import materialize
from .tools import TOOLS, tools_for
from .verify import summarize, verify_answer

ACTIVE = ("queued", "running", "waiting_user")
log = logging.getLogger(__name__)
# 不算进工具调用额度的 dsh 自带工具:它们不查资料也不干活,只是组织过程
FREE_TOOLS = {"skill", "todo_write", "ask_user_question"}


class _Slots:
    """同时进行的回答名额。两道上限都从后台配置里实时读,改了不用重启:全站一共多少个、每个账号多少个。
    排队按先来后到;但如果排在前面的人是被"每人上限"卡住的,不挡后面其他人。"""

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._total = 0
        self._per_user: dict[str, int] = {}
        self._queue: list[tuple[object, str]] = []

    def _limits(self) -> tuple[int, int]:
        lim = get_cfg()["limits"]
        return max(1, int(lim["concurrent_runs"])), max(1, int(lim["concurrent_per_user"]))

    def acquire(self, user_id: str, on_wait=None) -> None:
        ticket = (object(), user_id)
        told = ""
        with self._cv:
            self._queue.append(ticket)
            while True:
                total, per_user = self._limits()
                mine_full = self._per_user.get(user_id, 0) >= per_user
                if self._total < total and not mine_full:
                    # 前面有没有同样够条件的人?有就让他先走
                    ahead = next((t for t in self._queue if self._per_user.get(t[1], 0) < per_user), ticket)
                    if ahead is ticket:
                        self._queue.remove(ticket)
                        self._total += 1
                        self._per_user[user_id] = self._per_user.get(user_id, 0) + 1
                        return
                why = "mine" if mine_full else "all"
                if on_wait is not None and why != told:
                    told = why
                    on_wait(why, self._queue.index(ticket))
                self._cv.wait(timeout=2.0)      # 定时醒一下,后台把上限调大了也能及时放行

    def release(self, user_id: str) -> None:
        with self._cv:
            self._total = max(0, self._total - 1)
            left = self._per_user.get(user_id, 0) - 1
            if left > 0:
                self._per_user[user_id] = left
            else:
                self._per_user.pop(user_id, None)
            self._cv.notify_all()

    def snapshot(self) -> dict:
        with self._cv:
            return {"running": self._total, "queued": len(self._queue)}


slots = _Slots()

# 问答模式关掉的 dsh 内置能力(只读、不执行命令、不上网、不派生子智能体)
OFF_COMMON = ["tool-web", "tool-subagent", "tool-subagent-fork", "tool-subagent-control", "tool-agent-team", "tool-workflow",
              "tool-schedule", "tool-goal", "tool-plugin-manager", "tool-cordis", "session-title-llm", "session-telemetry-otel"]
OFF_QA = ["tool-pwsh", "tool-bash", "tool-jobs", "tool-fs", "tool-fs-search", "present"]

TOOL_TITLES = {
    "neo4j_semantic_search": "语义检索正式原文", "neo4j_read_passage": "回查正式原文片段",
    "corpus_find_papers": "查找正式论文", "corpus_read_source": "阅读正式论文原文",
    "neo4j_search": "查询固定版 Neo4j", "neo4j_read_record": "回查 Neo4j 原始记录", "neo4j_status": "检查 Neo4j 连接",
    "kb_overview": "查看知识库概况", "evidence_list": "查看证据夹", "kb_search": "检索知识库", "kb_read_source": "阅读论文原文", "kb_find_records": "筛选实验记录", "kb_get_record": "查看实验记录",
    "kb_entity": "查询图谱实体", "material_list": "查看材料清单", "material_read": "阅读材料", "memory_save": "记住",
    "skill": "加载技能", "ask_user_question": "向你确认", "todo_write": "更新计划", "read": "读取文件", "write": "写入文件",
    "edit": "修改文件", "apply_patch": "修改文件", "glob": "查找文件", "grep": "搜索文件内容", "pwsh": "运行命令", "bash": "运行命令",
    "present": "提交结果文件", "job_output": "查看命令输出", "job_list": "查看后台任务", "job_kill": "结束后台任务", "read_image": "查看图片",
}


def short_tool(name: str) -> str:
    for sep in ("__", ".", "/", ":"):
        if sep in name:
            name = name.rsplit(sep, 1)[1]
    return name


def _args(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def step_view(name: str, args: dict, skills: dict[str, str]) -> dict:
    tool = short_tool(name)
    title = TOOL_TITLES.get(tool, tool)
    detail = ""
    if tool == "kb_search":
        detail = str(args.get("query", "")) + (f" · 限 {args['paper']}" if args.get("paper") else "")
    elif tool == "kb_read_source":
        rng = f" 第 {args.get('line_from')}–{args.get('line_to')} 行" if args.get("line_from") else ""
        detail = f"{args.get('paper', '')}{rng}"
    elif tool == "kb_find_records":
        detail = "，".join(f"{k}={v}" for k, v in args.items() if v and k != "limit")
    elif tool in ("kb_get_record", "kb_entity"):
        detail = str(args.get("record_id") or args.get("name") or "")
    elif tool == "material_read":
        detail = str(args.get("file", ""))
    elif tool == "memory_save":
        detail = str(args.get("content", ""))[:80]
    elif tool == "skill":
        detail = skills.get(str(args.get("name", "")), str(args.get("name", "")))
    elif tool in ("pwsh", "bash"):
        detail = str(args.get("command") or args.get("script") or "")[:160]
    elif tool in ("read", "write", "edit", "read_image"):
        detail = Path(str(args.get("path") or args.get("file_path") or "")).name
    elif tool in ("glob", "grep"):
        detail = str(args.get("pattern") or "")
    elif tool == "ask_user_question":
        qs = args.get("questions") or []
        detail = str(qs[0].get("question", "")) if qs and isinstance(qs[0], dict) else ""
    kind = "kb" if tool.startswith("kb_") else "material" if tool.startswith("material") else "skill" if tool == "skill" else \
        "ask" if tool == "ask_user_question" else "code" if tool in ("pwsh", "bash") else "file" if tool in ("read", "write", "edit", "apply_patch", "glob", "grep", "present") else "other"
    return {"tool": tool, "kind": kind, "title": title, "detail": detail[:200]}


# ---------- 引用清洗 ----------

TAG_GROUP = re.compile(r"[\[【]\s*((?:[EM]\d+)(?:\s*[,，、;；\s]\s*[EM]\d+)*)\s*[\]】]")


def clean_citations(text: str, valid: set[str]) -> tuple[str, list[str], int]:
    """统一引用写法;编号不是工具真实返回过的,直接去掉。返回 (正文, 用到的编号, 去掉的个数)。"""
    used: list[str] = []
    removed = 0

    def repl(m: re.Match) -> str:
        nonlocal removed
        out = ""
        for t in re.findall(r"[EM]\d+", m.group(1)):
            if t in valid:
                out += f"[{t}]"
                if t not in used:
                    used.append(t)
            else:
                removed += 1
        return out

    return TAG_GROUP.sub(repl, text), used, removed


def citation_dict(c: Citation) -> dict:
    return {"tag": c.tag, "kind": c.kind, "ref_id": c.ref_id, "paper_id": c.paper_id, "record_id": c.record_id, "title": c.title,
            "quote": (c.quote or "")[:1500], "location": c.location, "extra": c.extra or {}}


def citations_for(db: Session, conversation_id: str, tags: list[str]) -> list[dict]:
    if not tags:
        return []
    rows = {c.tag: c for c in db.scalars(select(Citation).where(Citation.conversation_id == conversation_id, Citation.tag.in_(tags)))}
    return [citation_dict(rows[t]) for t in tags if t in rows]


# ---------- 创建运行 ----------

def tokens_today(db: Session, user_id: str) -> int:
    start = dt.datetime.now(dt.timezone.utc).astimezone(dt.timezone(dt.timedelta(hours=8))).replace(hour=0, minute=0, second=0, microsecond=0)
    # 用自己密钥跑的不占站点额度,不算在内
    return int(db.scalar(select(func.coalesce(func.sum(UsageLedger.input_tokens + UsageLedger.output_tokens), 0))
                         .where(UsageLedger.user_id == user_id, UsageLedger.created_at >= start, UsageLedger.own_key.is_(False))) or 0)


def has_active_run(db: Session, conversation_id: str) -> bool:
    return db.scalar(select(func.count()).select_from(Run).where(Run.conversation_id == conversation_id, Run.status.in_(ACTIVE))) > 0


def start_run(db: Session, user: User, conv: Conversation, content: str, *, attachments: list[str] | None = None,
              client_msg_id: str | None = None, compare_id: str | None = None, knowledge_release_id: str | None = None) -> tuple[Run, Message, Message, bool]:
    """写入用户消息、助手占位消息和运行记录,然后在后台线程里执行。返回 (run, 用户消息, 助手消息, 是否是重复提交)。"""
    if client_msg_id:
        old = db.scalar(select(Message).where(Message.conversation_id == conv.id, Message.client_msg_id == client_msg_id))
        if old is not None and old.run_id:
            run = db.get(Run, old.run_id)
            return run, old, db.get(Message, run.assistant_message_id), True
    from ..routers.models import resolve as resolve_model
    queued_model = resolve_model(db, user, conv.model_id)["model"]
    um = Message(conversation_id=conv.id, user_id=user.id, role="user", content=content, client_msg_id=client_msg_id, attachments=attachments or [],meta={"knowledge_release_id":knowledge_release_id} if knowledge_release_id else {})
    db.add(um)
    db.flush()
    run = Run(conversation_id=conv.id, user_id=user.id, user_message_id=um.id, mode=conv.mode, kb_mode=conv.kb_mode, status="queued",
              model=queued_model, compare_id=compare_id)
    db.add(run)
    db.flush()
    am = Message(conversation_id=conv.id, user_id=user.id, role="assistant", content="", run_id=run.id, meta={"status": "running"})
    db.add(am)
    db.flush()
    um.run_id, run.assistant_message_id = run.id, am.id
    if conv.title in ("", "新会话"):
        conv.title = re.sub(r"\s+", " ", content).strip()[:30] or "新会话"
    conv.updated_at = now()
    db.commit()
    threading.Thread(target=_execute, args=(run.id,), name=f"run-{run.id[:8]}", daemon=True).start()
    return run, um, am, False


# ---------- 执行 ----------

NO_QUOTA = "这个账号还没有分到额度。请联系管理员分配;或者在输入框的模型菜单里添加自己的模型和密钥,用自己的密钥不占额度。"

PRESETS = {"read-only": {"sandbox": "read-only", "approval": "ask"}, "workspace-write": {"sandbox": "workspace-write", "approval": "ask"},
           "danger-full-access": {"sandbox": "danger-full-access", "approval": "never"}}


def _build_patch(ctx: RunContext, skills_dir: str, persona: str, perm: str, cwd: str) -> list[dict]:
    """本次运行的 dsh 配置补丁。注意:补丁里的 config 是整体替换,不是合并。"""
    s = get_settings()
    patch: list[dict] = [
        {"id": "system-prompt", "config": {"personaPrefix": persona}},
        {"id": "permission", "config": {"presets": PRESETS, "defaultPreset": perm}},
        {"id": "sandbox-policy", "config": {"mode": perm, "workspaceRoot": cwd}},
        {"id": "mcp-manager", "config": {"servers": {"lab": {
            "transport": "streamable-http", "url": s.public_base_url.rstrip("/") + "/mcp",
            "headers": {"Authorization": "Bearer " + ctx.token}, "toolLoading": "eager", "toolCallTimeoutMs": 60000, "startupTimeoutMs": 20000}}}},
        {"id": "skill-filesystem", "config": {"customSkillDirs": [skills_dir]}},
    ]
    for pid in OFF_COMMON + (OFF_QA if ctx.mode == "qa" else []):
        patch.append({"id": pid, "disabled": True})
    return patch


def _plain(s: str) -> str:
    """用户写的内容里如果带着和系统块一样的标签,换成全角括号,免得被当成系统填的背景。"""
    return re.sub(r"<(/?)(背景|此前的对话)", lambda m: "＜" + m.group(1) + m.group(2), s or "")


def _build_prompt(db: Session, ctx: RunContext, conv: Conversation, user: User, content: str, materials: list[FileObj],
                  attached: list[str] | None = None, redo: bool = False) -> tuple[str, list[dict]]:
    lines: list[str] = []
    if redo:
        lines.append("用户对上一次的回答不满意,要求把同一个问题重新回答一遍:请重新查证、完整作答,不要只说\"同上\"或只在上一版上做小修补。")
    mem_used: list[dict] = []
    if conv.project_id:
        p = db.get(Project, conv.project_id)
        if p is not None:
            lines.append(_plain(f"当前项目:{p.name}" + (f" —— {p.description[:300]}" if p.description else "")))
    mems = list(db.scalars(select(Memory).where(Memory.user_id == user.id, or_(
        Memory.scope == "user",
        (Memory.scope == "project") & (Memory.scope_id == (conv.project_id or "-")),
        (Memory.scope == "conversation") & (Memory.scope_id == conv.id))).order_by(Memory.created_at.desc()).limit(30)))
    # 取最新的 30 条(旧写法取的是最早的 30 条,新记的反而进不来);总长有上限,超了就丢最旧的
    kept, size = [], 0
    for m in mems:
        size += len(m.content)
        if kept and size > 6000:
            break
        kept.append(m)
    if kept:
        lines.append("用户让你记住的偏好与背景(从早到晚排列;内容有冲突时以后面的、日期更新的为准):")
        for m in reversed(kept):
            lines.append(f"- [{m.created_at.strftime('%Y-%m-%d')}] {_plain(m.content)}")
            mem_used.append({"id": m.id, "scope": m.scope, "content": m.content[:200]})
    if materials:
        how = "已放在工作目录的 inputs/ 下,也可以用 material_read 读取文本" if ctx.mode == "task" else "用 material_read 读取"
        picked = [f for f in materials if f.id in set(attached or [])]
        rest = [f for f in materials if f not in picked]
        if picked:
            lines.append(f"这条消息带上的材料(用户这次指的多半是它们;{how}):" + "、".join(_plain(f.name) for f in picked[:20]))
        if rest:
            more = f"等共 {len(rest)} 份" if len(rest) > 20 else ""
            lines.append((f"会话和项目里另有的材料(用得上再读):" if picked else f"用户材料({how}):") + "、".join(_plain(f.name) for f in rest[:20]) + more)
    lines.append({"none": "本次不使用知识库:没有知识库工具,直接凭你自己的知识回答,不要写 E 开头的证据编号,并在开头说明这是未查知识库的回答。读了用户材料的话照常标 M 编号。",
                  "text": "本次知识库只开放文本检索(kb_overview、kb_search、kb_read_source),另可用 evidence_list 读用户的证据夹。"
                          "本次没有 kb_find_records、kb_get_record、kb_entity:技能里提到这几个工具时,改用 kb_search 并把 type 设为 experiment_summary 来找实验记录。",
                  "hybrid": "本次知识库开放文本检索和图谱(kb_overview、kb_search、kb_read_source、kb_find_records、kb_get_record、kb_entity),另可用 evidence_list 读用户的证据夹。"}[ctx.kb_mode])
    if ctx.kb_mode == "hybrid" and get_settings().neo4j_enabled:
        lines.append("已接入用户自己的固定版 Neo4j。用户问自己的图谱、Neo4j、实体身份和关联文献时，优先用 neo4j_search；query 用单个英文实体名或实际 ID。"
                     "需要实验记录时按返回的 record_id 用 neo4j_read_record。neo4j_status 只查连接。"
                     +("kb_* 已接入同版全量抽取记录，用于字段/摘要检索、筛选及记录详情。原文用corpus_*核对；" if ctx.library_full else "原 kb_* 工具查询的是包内样例，不是完整 Neo4j；两者版本、记录编号和数量不得混用。")+
                     "歧义与scoped/typed身份必须保留，缺失值不是零，身份准入不等于科学验收。")
        if get_settings().neo4j_semantic_enabled:
            lines.append("已接通正式语料的 neo4j_semantic_search 原文语义检索。涉及具体宿主、产物、产量、改造策略和路线的文献问题，优先用它找原文；"
                         "实体身份或结构化实验记录再用 neo4j_search/neo4j_read_record 补查。需要复读原片段用 neo4j_read_passage。"
                         "样例库缺少记录不能推断完整语料没有研究。不得把有限命中当成全库最高值，缺失滴度不能排序，跨宿主结果分开说明。"
                         "不得把References中的参考条目当成被引论文的实验正文证据；遇到此类命中先查原论文。")
        if get_settings().corpus_enabled:
            lines.append("当前使用LLM主导的非向量取证流程，借鉴数据源规划、图谱取证、原文核对与综合的职责分工。"
                         "先明确问题的宿主、产物、要比较的指标和待查事实，选择必要的数据源，避免无关工具调用。"
                         "用neo4j_search定位归一化实体和来源记录，用neo4j_read_record读实验字段；有论文编号后用corpus_read_source核对原文。"
                         "缺少论文线索时用corpus_find_papers按简短英文标题关键词/DOI发现正式论文，再读原文。"
                         "该工具查标题元数据，不是全库正文检索；corpus_read_source的query才是在指定论文内找字面关键词。"
                         "先读摘要或大纲，再按关键词或行号读取结果/表格/补充材料，必要时根据返回的next_start续读。"
                         +("当前kb_*覆盖已发布全量抽取记录，检索返回仍是有限候选，不能据此声称全库最高或没有其他研究。" if ctx.library_full else "不要用24篇展示库的结果代表正式全库，不要把查询没命中当成没有相关研究。")
                         +"综合时区分已发表实验事实、跨研究比较和自己的推断；核对宿主、产物、单位、培养条件和基线。"
                         "References仅供发现文献，不是被引论文实验正文；身份映射或图关系也不能独立证明科学结论。"
                         "回答要直接总结已有水平、主要策略与起步选择，并给出实际读到的E引用；证据不足就明确缺口。"
                         "有限查询不能得出全库最高或最新纪录，跨宿主结果分开说明。")
    if ctx.kb_mode != "none":
        lines.append("这些工具是需要时才用的:寒暄、闲聊、通用知识、润色翻译这类不需要查资料的话直接回答,不要调用工具。")
        lines.append(f"本次最多可以调用 {ctx.max_tool_calls} 次工具(加载技能、更新计划、向用户提问不算),一次并行发出的调用不要超过 5 个。"
                     "问知识库概况(有哪些宿主、产物、论文,各有多少记录)先用 kb_overview,不要逐个筛选去数。")
    if ctx.mode == "task":
        lines.append(f"这是任务模式:可以读写工作目录里的文件、运行命令;本次最多可以调用 {ctx.max_tool_calls} 次工具(检索、读材料、运行命令、读写文件都算,加载技能和更新计划不算)。结果文件一律写到 outputs/ 目录,完成后在回答里列出文件名并说明各是什么(只写文件名,不要写完整路径,也不要给文件加链接,页面会自动把结果文件列在回答下面)。不要改动 inputs/ 里的原文件。"
                     "只有用 material_read 读过的材料才有 M 编号;用代码从 inputs/ 里的文件算出来的结果,写明来自哪个文件名即可,不要自己编 M 编号。")
    else:
        lines.append("这是问答模式:只读,不能运行命令或写文件。")
    return "<背景>\n" + "\n".join(lines) + "\n</背景>\n\n" + _plain(content), mem_used


def _fallback_context(db: Session, conv_id: str, before_id: str) -> str:
    msgs = list(db.scalars(select(Message).where(Message.conversation_id == conv_id, Message.id != before_id, Message.content != "")
                           .order_by(Message.created_at.desc()).limit(14)))
    msgs = [m for m in msgs if not (m.meta or {}).get("superseded")][:6]       # 被重新生成替换掉的旧回答不带
    if not msgs:
        return ""
    body = "\n".join(f"{'用户' if m.role == 'user' else '助手'}:{_plain(m.content[:1200])}" for m in reversed(msgs))
    return "<此前的对话(会话记录已重建,仅供延续上下文)>\n" + body + "\n</此前的对话>"


def _execute(run_id: str) -> None:
    hub.emit(run_id, "status", {"status": "queued", "label": "排队中"})
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        user_id = run.user_id if run is not None else ""

    def waiting(why: str, ahead: int) -> None:
        label = "排队中 · 你同时进行的回答已到上限,前一个结束后开始" if why == "mine" else f"排队中 · 现在用的人比较多,前面还有 {ahead} 个"
        hub.emit(run_id, "status", {"status": "queued", "label": label})

    slots.acquire(user_id, waiting)
    ctx: RunContext | None = None
    try:
        ctx = _prepare(run_id)
        if ctx is not None:
            from ..knowledge.releases.selection import release_scope
            with release_scope(ctx.knowledge_release):
                _drive(ctx)
    except Exception as e:  # 任何意外都要让这次运行有个明确的结局
        ctx = ctx or hub.by_run(run_id)
        _finalize(run_id, ctx, status="error", final_text="", error=f"{type(e).__name__}: {e}")
    finally:
        slots.release(user_id)
        if ctx is not None:
            hub.unregister(ctx)


def _prepare(run_id: str) -> RunContext | None:
    cfg = get_cfg()
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if run is None or run.status != "queued":
            return None
        conv, user = db.get(Conversation, run.conversation_id), db.get(User, run.user_id)
        um = db.get(Message, run.user_message_id)
        lim = cfg["limits"]
        from ..routers.models import resolve as resolve_model     # 放在这里导入,避开循环引用

        picked = resolve_model(db, user, conv.model_id)
        ctx = RunContext(run_id=run.id, token=run.token, user_id=user.id, conversation_id=conv.id, project_id=conv.project_id, mode=run.mode,
                         kb_mode=run.kb_mode, model=picked["model"] or cfg["model"]["default"],
                         max_seconds=lim["task_seconds"] if run.mode == "task" else lim["qa_seconds"],
                         max_tool_calls=lim["task_tool_calls"] if run.mode == "task" else lim["qa_tool_calls"])
        ctx.seq = db.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run.id)) or 0
        ctx.tokens_before = tokens_today(db, user.id)
        ctx.upstream, ctx.own_key, ctx.max_tokens = picked["upstream"], picked["own"], int(picked["max_tokens"] or 0)
        ctx.daily_limit = effective_limit(user.daily_token_limit)
        hub.register(ctx)
        if not ctx.own_key and ctx.tokens_before >= ctx.daily_limit:
            why = NO_QUOTA if ctx.daily_limit <= 0 else "今天的用量已经到上限,明天再继续;也可以请管理员调整上限,或换用自己密钥的模型。"
            _finalize(run_id, ctx, status="error", final_text="", error=why)
            hub.unregister(ctx)
            return None

        from ..knowledge.releases.selection import selected_release
        if run.kb_mode != "none":
            from ..knowledge.releases.selection import fetch_release
            requested=(um.meta or {}).get('knowledge_release_id')
            ctx.knowledge_release = fetch_release(requested) if requested else selected_release()
            if ctx.knowledge_release is not None:
                from ..knowledge.releases.selection import release_scope
                from ..knowledge.client import KnowledgeClient
                with release_scope(ctx.knowledge_release):
                    overview=KnowledgeClient.configured().query('kb.overview',kb_schema=ctx.knowledge_release.pins.demo_schema)
                ctx.library_full=bool((overview.get('dataset') or {}).get('full_library'))

        ud = sandbox.user_dir(user.id)
        ws = sandbox.workspace(user.id, conv.id)
        ctx.workspace = str(ws)
        skills_used = materialize(db, ud / "skills", set((user.prefs or {}).get("disabled_skills") or []))
        mat_q = select(FileObj).where(FileObj.user_id == user.id, FileObj.kind == "material", FileObj.deleted.is_(False))
        conds = [FileObj.conversation_id == conv.id]
        if conv.project_id:
            conds.append(FileObj.project_id == conv.project_id)
        materials = list(db.scalars(mat_q.where(or_(*conds)).order_by(FileObj.created_at)))
        if run.mode == "task":
            for f in materials:
                dst = ws / "inputs" / f.name
                src = abs_path(f)
                if src.exists() and (not dst.exists() or dst.stat().st_size != f.size):
                    shutil.copyfile(src, dst)
        redo = (db.scalar(select(func.count()).select_from(Run).where(Run.user_message_id == um.id, Run.id != run.id)) or 0) > 0
        prompt, mem_used = _build_prompt(db, ctx, conv, user, um.content, materials, um.attachments or [], redo)
        prior = db.scalar(select(func.count()).select_from(Run).where(Run.conversation_id == conv.id, Run.id != run.id, Run.started_at.is_not(None))) or 0
        docker = get_settings().sandbox_driver == "docker"
        perm = "read-only" if run.mode == "qa" else ("danger-full-access" if docker else get_settings().local_task_permission)
        patch_file = ud / "patches" / f"{run.id}.json"
        patch_file.write_text(json.dumps(_build_patch(ctx, sandbox.inner(user.id, ud / "skills"), cfg["persona"], perm, sandbox.inner(user.id, ws)),
                                         ensure_ascii=False, indent=1), encoding="utf-8")
        job = {
            "session_id": f"session-{conv.id}", "resume": prior > 0, "fallback_context": _fallback_context(db, conv.id, um.id) if prior else "",
            "prompt": prompt, "cwd": sandbox.inner(user.id, ws), "dsh_home": sandbox.inner(user.id, ud / "home"),
            "runtime_cwd": sandbox.runtime_cwd(),
            "model": ctx.model, "reasoning_effort": cfg["model"].get("reasoning_effort") or None,
            "base_url": get_settings().public_base_url.rstrip("/") + "/gw", "api_key": ctx.token,
            "patches": [sandbox.inner(user.id, patch_file)], "permission_mode": perm, "env": {"DSH_PERMISSION_MODE": perm},
            "approval": "allow" if run.mode == "task" else "reject", "time_zone": "Asia/Shanghai",
        }
        run.status, run.started_at, run.model = "running", now(), ctx.model
        run.snapshot = {"skills": skills_used, "memories": mem_used, "materials": [{"id": f.id, "name": f.name} for f in materials],
                        "tools": tools_for(ctx), "kb_mode": run.kb_mode, "mode": run.mode, "limits": {"seconds": ctx.max_seconds, "tool_calls": ctx.max_tool_calls},
                        "model": {"label": picked["label"], "name": ctx.model, "own_key": ctx.own_key}}
        if ctx.knowledge_release is not None:
            run.snapshot = {**run.snapshot, "knowledge_release": ctx.knowledge_release.model_dump()}
        db.commit()
        ctx._job = job                     # type: ignore[attr-defined]
        ctx._skills = {s["name"]: s["title"] for s in skills_used}   # type: ignore[attr-defined]
        ctx._question = um.content         # type: ignore[attr-defined]
        ctx._patch_file = patch_file       # type: ignore[attr-defined]
    hub.emit(run_id, "status", {"status": "running", "label": "启动中"})
    return ctx


def _drive(ctx: RunContext) -> None:
    job: dict = ctx._job  # type: ignore[attr-defined]
    skills: dict = ctx._skills  # type: ignore[attr-defined]
    t_start = time.time()
    proc = sandbox.spawn_runner(ctx.user_id, Path(ctx.workspace))
    ctx.proc = proc
    lines: queue.Queue = queue.Queue()
    ctx._lines = lines  # type: ignore[attr-defined]   # answer_question 往这里放"已作答"
    err_tail: list[str] = []

    def pump_out() -> None:
        dbg = open(Path(ctx.workspace).parent.parent / "patches" / f"{ctx.run_id}.log", "ab") if get_settings().run_debug else None
        for raw in iter(proc.stdout.readline, b""):
            if dbg:
                dbg.write(raw)
                dbg.flush()
            try:
                lines.put(json.loads(raw.decode("utf-8", "replace")))
            except ValueError:
                continue
        lines.put(None)

    def pump_err() -> None:
        for raw in iter(proc.stderr.readline, b""):
            err_tail.append(raw.decode("utf-8", "replace"))
            del err_tail[:-30]

    threading.Thread(target=pump_out, daemon=True).start()
    threading.Thread(target=pump_err, daemon=True).start()
    proc.stdin.write((json.dumps(job, ensure_ascii=False) + "\n").encode("utf-8"))
    proc.stdin.flush()

    result: dict | None = None
    error = ""
    presented: list[str] = []
    steps_open: dict[str, float] = {}
    waiting_since = 0.0
    seen_tags = 0
    while True:
        try:
            msg = lines.get(timeout=0.5)
        except queue.Empty:
            msg = {}
        if msg is None:
            break
        # --- 停止与超时 ---
        if waiting_since == 0.0 and not ctx.stop_reason and ctx.over_time():
            ctx.stop_reason = "timeout"
        if ctx.stop_reason in ("user", "timeout"):
            if proc.poll() is None:
                try:
                    proc.stdin.write(b'{"type":"cancel"}\n')
                    proc.stdin.flush()
                except OSError:
                    log.debug("Runner cancellation pipe already closed:\n%s", traceback.format_exc())
                time.sleep(0.8)
            # The runner can exit while a descendant still holds stdout open.
            # Cancellation must reclaim that group without waiting for pipe EOF.
            sandbox.kill_tree(proc)
            break
        if not msg:
            continue
        t = msg.get("type")
        if t == "ready":
            hub.emit(ctx.run_id, "status", {"status": "running", "label": "思考中", "resumed": msg.get("resumed")})
        elif t == "note":
            kind = msg.get("kind")
            if kind == "tool/call":
                ctx.tool_calls += 1
                args = _args(msg.get("arguments"))
                view = step_view(msg.get("name") or "", args, skills)
                if view["tool"] not in TOOLS and view["tool"] not in FREE_TOOLS:
                    with ctx.lock:      # 后端工具在工具服务那边计数;这里只数 dsh 自带的干活工具,两边加起来是同一个额度
                        ctx.local_calls += 1
                steps_open[msg.get("call_id") or ""] = time.time()
                if view["tool"] == "present":
                    presented += [str(f.get("path")) for f in args.get("files") or [] if isinstance(f, dict) and f.get("path")]
                hub.emit(ctx.run_id, "step", {"id": msg.get("call_id"), "state": "start", "n": ctx.tool_calls, **view})
            elif kind == "tool/result":
                cid = msg.get("call_id") or ""
                ms = int((time.time() - steps_open.pop(cid, time.time())) * 1000)
                text = msg.get("text") or ""
                hub.emit(ctx.run_id, "step", {"id": cid, "state": "error" if msg.get("is_error") else "done", "ms": ms,
                                              "summary": re.sub(r"\s+", " ", text)[:260], "length": msg.get("length", len(text))})
                with ctx.lock:
                    new = ctx.citations_new[seen_tags:]
                    seen_tags = len(ctx.citations_new)
                if new:
                    with SessionLocal() as db:
                        hub.emit(ctx.run_id, "citations", {"step": cid, "items": citations_for(db, ctx.conversation_id, new)})
            elif kind == "resume-failed":
                hub.emit(ctx.run_id, "warn", {"message": "之前的会话记录没能恢复,已带着最近几轮对话重新开始", "detail": msg.get("message")})
        elif t == "question":
            rid = str(msg.get("request_id"))
            ctx.answers[rid] = msg
            waiting_since = time.monotonic()
            _set_status(ctx.run_id, "waiting_user")
            hub.emit(ctx.run_id, "question", {"request_id": rid, "questions": msg.get("questions") or []})
        elif t == "answered":       # 由 answer_question 放进队列,表示用户已作答
            if waiting_since:
                ctx.started += time.monotonic() - waiting_since     # 等用户的时间不计入时限
                waiting_since = 0.0
            _set_status(ctx.run_id, "running")
        elif t == "approval":
            hub.emit(ctx.run_id, "note", {"text": f"{'已允许' if msg.get('outcome') == 'allowed-once' else '已拒绝'}操作:{msg.get('tool')}"})
        elif t == "result":
            result = msg
        elif t == "error":
            error = msg.get("message") or "运行器出错"
        if t == "note" and msg.get("kind") == "turn/end":
            reason = msg.get("reason") or {}
            if isinstance(reason, dict) and reason.get("kind") not in (None, "completed"):
                error = error or json.dumps(reason, ensure_ascii=False)[:600]
    ctx._lines = None  # type: ignore[attr-defined]
    try:
        proc.wait(timeout=5)
    except Exception:
        sandbox.kill_tree(proc)
    sandbox.touch(ctx.user_id)

    final = (result or {}).get("final_response") or ""
    if not final and not ctx.last_call_tools:
        final = ctx.last_call_text
    if ctx.stop_reason == "user":
        status = "stopped"
    elif ctx.stop_reason == "timeout":
        status = "timeout"
    elif result is not None and result.get("finish_reason") not in ("error",):
        status = "completed"
    elif result is not None and final:
        status = "completed"
    else:
        status = "error"
        error = error or ("模型服务没有正常返回" if result is not None else "运行器意外退出:" + "".join(err_tail)[-400:])
    _finalize(ctx.run_id, ctx, status=status, final_text=final, error=error, t_start=t_start, presented=presented)
    try:
        ctx._patch_file.unlink(missing_ok=True)  # type: ignore[attr-defined]   # 补丁文件里有本次运行的令牌,用完即删
    except OSError:
        pass


def _set_status(run_id: str, status: str) -> None:
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if run is not None and run.status in ACTIVE:
            run.status = status
            db.commit()


def _collect_outputs(db: Session, ctx: RunContext, t_start: float, presented: list[str]) -> list[dict]:
    ws = Path(ctx.workspace)
    found: dict[str, tuple[Path, bool]] = {}
    out_dir = ws / "outputs"
    if out_dir.is_dir() and not out_dir.is_symlink() and out_dir.resolve().is_relative_to(ws.resolve()):
        for p in sorted(out_dir.rglob("*")):
            if p.is_file():
                found[str(p.absolute())] = (p, False)
    for raw in presented:
        p = Path(raw) if Path(raw).is_absolute() else ws / raw
        found[str(p.absolute())] = (p, True)
    items = []
    limit = get_settings().upload_max_mb * 1024 * 1024
    for p, explicit in found.values():
        data = read_result(ws, p, limit, newer_than=None if explicit else t_start - 2)
        if data is None:
            continue
        f = store_bytes(db, user_id=ctx.user_id, name=p.name, data=data, kind="result", project_id=ctx.project_id,
                        conversation_id=ctx.conversation_id, run_id=ctx.run_id)
        items.append({"id": f.id, "name": f.name, "size": f.size, "mime": f.mime})
        if len(items) >= 20:
            break
    return items


def _hide_paths(text: str, ctx: RunContext | None) -> str:
    """回答里不该出现服务器上的绝对路径:把工作目录前缀去掉,只留 outputs/xxx 这样的相对路径。"""
    if not text or ctx is None or not ctx.workspace:
        return text
    ws = Path(ctx.workspace)
    roots = {str(ws), str(ws).replace("\\", "/"), str(ws).replace("\\", "\\\\"), sandbox.inner(ctx.user_id, ws)}
    for root in sorted(roots, key=len, reverse=True):
        for sep in ("\\\\", "\\", "/"):
            text = text.replace(root + sep, "")
        text = text.replace(root, "工作目录")
    return text


def explain_error(error: str, own: bool = False) -> str:
    """把运行器或模型服务的报错整理成一句给人看的话。原始报错仍然记在消息的 meta.error 和后台的运行记录里。"""
    raw = (error or "").strip()
    if not raw:
        return "未知原因。可以再试一次;反复出现请告诉管理员。"
    low = raw.lower()
    m = re.search(r"上游返回\s*(\d{3})", raw) or re.search(r"(?:status|http)[ _]?(?:code)?[\"':= ]+(\d{3})", low)
    code = int(m.group(1)) if m else 0
    who = "你自己的模型" if own else "站点的模型服务"
    fix = "在提问框的模型菜单里打开\"管理我的模型\"检查一下" if own else "请管理员到后台\"模型与提示词\"里检查"
    if code == 401 or "invalid token" in low or "invalid api key" in low or "authentication" in low:
        return f"{who}没有接受这把密钥(401)。多半是密钥填错了、过期了或被停用,{fix}。"
    if code == 402 or "insufficient balance" in low or "余额" in raw:
        return f"{who}的账户余额不足(402)。充值后再试,{fix}。"
    if code == 403:
        return f"{who}拒绝了这次请求(403):这把密钥没有用这个模型的权限,{fix}。"
    if code == 404 or "model not found" in low or "model_not_found" in low:
        return f"{who}找不到这个模型或地址(404)。模型名和接口地址要和服务商文档写的一致,{fix}。"
    if code == 429 or "rate limit" in low:
        return f"{who}限流了(429):同一时间的请求太多,或者账户额度用完了。等一会儿再试。"
    if code == 400 and "max_tokens" in low:
        return f"{who}不接受现在的\"单次最多输出\"设置(400)。把它调小一些,{fix}。"
    if code == 400:
        return f"{who}认为这次请求的格式不对(400)。常见原因是接口格式选错了(Anthropic / OpenAI)或模型不支持某个参数,{fix}。"
    if code >= 500:
        return f"{who}那边暂时出错了({code})。过一会儿再试;一直这样的话{fix}。"
    if "timeout" in low or "timed out" in low or "connecterror" in low or "connection" in low or "连不上" in raw:
        return f"连不上{who}(网络不通或超时)。过一会儿再试;一直这样的话{fix}。"
    msg = raw
    try:                               # 运行器给的是一段 JSON 时,只取里面那句话
        j = json.loads(raw)
        e = j.get("error") if isinstance(j, dict) else None
        msg = (e.get("message") if isinstance(e, dict) else e) or j.get("message") or raw
    except (ValueError, AttributeError):
        pass
    return str(msg)[:300]


def _finalize(run_id: str, ctx: RunContext | None, *, status: str, final_text: str, error: str = "", t_start: float | None = None,
              presented: list[str] | None = None) -> None:
    cfg = get_cfg()
    final_text = _hide_paths(final_text, ctx)
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if run is None or run.status not in ACTIVE:
            return
        am = db.get(Message, run.assistant_message_id) if run.assistant_message_id else None
        um = db.get(Message, run.user_message_id)
        valid = set(db.scalars(select(Citation.tag).where(Citation.conversation_id == run.conversation_id)))
        text, used, removed = clean_citations(final_text or "", valid)
        if status == "stopped":
            text = (text + "\n\n" if text else "") + "*(已停止)*"
        elif status == "timeout":
            text = (text + "\n\n" if text else "") + "*(超过了本次运行的时间上限,已停止。可以把问题拆小一点再问。)*"
        elif status == "error":
            why = explain_error(error, own=bool(ctx and ctx.own_key))
            text = text + f"\n\n*(回答到一半出错了,上面的内容不完整:{why})*" if text else "这次没有成功:" + why
        # 没来得及写完就被上限或时限截住的:把已经查到的资料列出来,不让查过的东西白查
        if ctx is not None and (status == "timeout" or ctx.stop_reason == "limit"):
            spare = [t for t in ctx.citations_new if t in valid and t not in used][:12]
            if spare:
                text += "\n\n这次已经查到、但没来得及写进结论的资料(点编号可以看原文):" + " ".join(f"[{t}]" for t in spare)
                used = used + spare
        cites = citations_for(db, run.conversation_id, used)
        retrieved = list(ctx.citations_new) if ctx else []
        files = _collect_outputs(db, ctx, t_start, presented or []) if (ctx and t_start and run.mode == "task") else []
        meta: dict[str, Any] = {"status": status, "citations": used, "removed_tags": removed, "retrieved": retrieved, "files": files,
                                "kb_mode": run.kb_mode, "mode": run.mode, "error": error if status == "error" else ""}
        if am is not None:
            am.content, am.meta = text, meta
        db.commit()
        hub.emit(run_id, "final", {"message_id": am.id if am else None, "content": text, "status": status, "citations": cites,
                                   "retrieved": retrieved, "removed_tags": removed, "files": files, "error": meta["error"]})

        # 引用核验与推荐追问(只在正常完成时做)。闲聊式的短回答——没查任何资料、没有引用、几句话——不值得再调一次模型去核验
        # 判断依据不看字数:没调用任何工具、没有任何引用,就没有东西可核对(实测一句"你是谁"的自我介绍也有三百多字)。
        # 用户主动选了"不查知识库"时照旧核验,检索对照页要靠它显示"这一栏全是推断"
        small_talk = ctx is not None and not used and ctx.tool_calls == 0 and run.kb_mode != "none"
        # 到上限后用固定的话收场的(ctx.stop_reason 有值)也不核验:那段话不是模型的结论
        if ctx is not None and status == "completed" and text and not small_talk and not ctx.stop_reason and (cfg["features"]["verify"] or cfg["features"]["followups"]):
            hub.emit(run_id, "status", {"status": "running", "label": "核验引用"})
            rows = list(db.scalars(select(Citation).where(Citation.conversation_id == run.conversation_id, Citation.tag.in_(used)))) if used else []
            # 用自己密钥的,核验也走他自己的模型,不花站点的钱
            v_model, v_up = (ctx.model, ctx.upstream) if ctx.own_key else (cfg["model"]["verify"], None)
            res, usage = verify_answer(um.content if um else "", text, rows, model=v_model, kb_mode=run.kb_mode, upstream=v_up)
            _record(ctx, usage, kind="verify")
            claims = res["claims"] if cfg["features"]["verify"] else []
            for i, c in enumerate(claims):
                db.add(Verification(run_id=run_id, idx=i, claim=c["claim"], tags=c["tags"], basis=c["basis"], verdict=c["verdict"], reason=c["reason"]))
            meta = {**meta, "verify": {"summary": summarize(claims), "claims": claims, "failed": bool(res.get("failed"))},
                    "followups": res["followups"] if cfg["features"]["followups"] else []}
            if am is not None:
                am.meta = meta
            db.commit()
            hub.emit(run_id, "verify", meta["verify"])
            if meta["followups"]:
                hub.emit(run_id, "followups", {"items": meta["followups"]})

        stats = {"llm_calls": ctx.llm_calls if ctx else 0, "tool_calls": ctx.tool_calls if ctx else 0, "usage": dict(ctx.usage) if ctx else {},
                 "cost": round(ctx.cost, 6) if ctx else 0, "seconds": round(time.time() - t_start, 1) if t_start else 0}
        if ctx is not None and ctx.knowledge_release is not None:
            stats["knowledge_release_id"] = ctx.knowledge_release.release_id
        run.status, run.ended_at, run.error, run.stats = status, now(), error[:2000], stats
        if am is not None:
            am.meta = {**(am.meta or {}), "stats": stats}
        conv = db.get(Conversation, run.conversation_id)
        if conv is not None:
            conv.updated_at = now()
        db.commit()
    hub.emit(run_id, "done", {"status": status, "stats": stats})


# ---------- 对外操作 ----------

def stop_run(run_id: str) -> bool:
    ctx = hub.by_run(run_id)
    if ctx is None:
        return False
    ctx.stop_reason = "user"
    return True


def answer_question(run_id: str, request_id: str, answers: list[dict]) -> bool:
    ctx = hub.by_run(run_id)
    if ctx is None or request_id not in ctx.answers or ctx.proc is None:
        return False
    ctx.answers.pop(request_id, None)
    line = json.dumps({"type": "answer", "request_id": request_id, "answers": answers}, ensure_ascii=False) + "\n"
    try:
        ctx.proc.stdin.write(line.encode("utf-8"))
        ctx.proc.stdin.flush()
    except OSError:
        return False
    q = getattr(ctx, "_lines", None)
    if q is not None:
        q.put({"type": "answered"})   # 主循环据此把等待用户的时间从时限里扣掉
    hub.emit(run_id, "answered", {"request_id": request_id, "answers": answers})
    _set_status(run_id, "running")
    return True


def recover_on_startup() -> int:
    """后端重启后,把上次没跑完的运行标记为"已中断",保留已经生成的内容,用户可以点重新生成。"""
    n = 0
    with SessionLocal() as db:
        for run in db.scalars(select(Run).where(Run.status.in_(ACTIVE))):
            parts = [e.data.get("text", "") for e in db.scalars(select(RunEvent).where(RunEvent.run_id == run.id, RunEvent.type == "delta").order_by(RunEvent.seq))]
            last_call = db.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run.id, RunEvent.type == "call_end")) or 0
            tail = [e.data.get("text", "") for e in db.scalars(select(RunEvent).where(RunEvent.run_id == run.id, RunEvent.type == "delta", RunEvent.seq > last_call).order_by(RunEvent.seq))]
            text = "".join(tail) if parts else ""
            am = db.get(Message, run.assistant_message_id) if run.assistant_message_id else None
            if am is not None:
                am.content = (text + "\n\n" if text else "") + "*(服务重启,这次回答被中断了。点\"重新生成\"可以再来一次。)*"
                am.meta = {**(am.meta or {}), "status": "interrupted"}
            run.status, run.ended_at, run.error = "interrupted", now(), "服务重启导致中断"
            seq = (db.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run.id)) or 0) + 1
            db.add(RunEvent(run_id=run.id, seq=seq, type="final", data={"message_id": am.id if am else None, "content": am.content if am else "", "status": "interrupted", "citations": []}))
            db.add(RunEvent(run_id=run.id, seq=seq + 1, type="done", data={"status": "interrupted"}))
            n += 1
        db.commit()
    return n


def stream_events(run_id: str, after: int = 0) -> Iterator[str]:
    """把运行事件按 SSE 推给浏览器。事件都在库里,所以刷新页面后带上 after 就能接着收。"""
    last, idle = after, 0
    yield ": ok\n\n"
    while True:
        with SessionLocal() as db:
            rows = list(db.scalars(select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.seq > last).order_by(RunEvent.seq).limit(500)))
            status = db.scalar(select(Run.status).where(Run.id == run_id))
        for r in rows:
            last = r.seq
            yield f"id: {r.seq}\nevent: {r.type}\ndata: {json.dumps(r.data, ensure_ascii=False)}\n\n"
        if any(r.type == "done" for r in rows):
            return
        if not rows:
            if status is None or (status not in ACTIVE and hub.by_run(run_id) is None):
                yield f"event: done\ndata: {json.dumps({'status': status or 'missing'})}\n\n"
                return
            hub.wait(1.0)
            idle += 1
            if idle % 15 == 0:
                yield ": ping\n\n"
        else:
            idle = 0


def janitor() -> None:
    """后台清理线程:回收空闲的沙箱容器。"""
    while True:
        time.sleep(60)
        try:
            sandbox.reap_idle({c.user_id for c in list(hub._by_run.values())})
        except Exception:
            pass


def rerun(db: Session, user: User, conv: Conversation, um: Message, old_am: Message | None) -> tuple[Run, Message]:
    """重新生成:沿用原来的用户消息再跑一遍。上一次的回答不删,标成"旧版本"留着,页面上可以翻回去看。"""
    from ..routers.models import resolve as resolve_model
    queued_model = resolve_model(db, user, conv.model_id)["model"]
    if old_am is not None:
        old_am.meta = {**(old_am.meta or {}), "superseded": True}
    run = Run(conversation_id=conv.id, user_id=user.id, user_message_id=um.id, mode=conv.mode, kb_mode=conv.kb_mode, status="queued",
              model=queued_model)
    db.add(run)
    db.flush()
    am = Message(conversation_id=conv.id, user_id=user.id, role="assistant", content="", run_id=run.id, meta={"status": "running"})
    db.add(am)
    db.flush()
    um.run_id, run.assistant_message_id = run.id, am.id
    conv.updated_at = now()
    db.commit()
    threading.Thread(target=_execute, args=(run.id,), name=f"run-{run.id[:8]}", daemon=True).start()
    return run, am
