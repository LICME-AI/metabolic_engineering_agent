"""运行中的任务登记处:事件先入库再通知等待者;网关、工具服务、运行管理器共用同一份运行状态。"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select

from ..db import SessionLocal
from ..models import RunEvent


@dataclass
class RunContext:
    run_id: str
    token: str
    user_id: str
    conversation_id: str
    project_id: str | None
    mode: str                 # qa | task
    kb_mode: str              # none | text | hybrid
    model: str
    max_seconds: int
    max_tool_calls: int
    workspace: str = ""
    started: float = field(default_factory=time.monotonic)
    seq: int = 0
    llm_calls: int = 0
    tool_calls: int = 0                # 界面上显示的步骤数:所有工具调用都算(含加载技能、更新计划)
    mcp_calls: int = 0                 # 到达后端的工具调用数(检索、读材料等;并行调用时逐个计)
    local_calls: int = 0               # dsh 自带工具里要算进额度的调用数(运行命令、读写文件等)
    grace: float = 0.0                 # 已经在写最终回答时,在时限之外多给的秒数
    upstream: dict | None = None       # 这次运行用的模型服务;None = 站点的
    own_key: bool = False              # 用的是成员自己的密钥(不占站点额度)
    max_tokens: int = 0                # 这个模型的单次输出上限;0 = 用站点的设置
    wrap_calls: int = 0                # 已经要求过几次"不要再用工具,直接作答"
    usage: dict[str, int] = field(default_factory=lambda: {"input": 0, "output": 0, "cache_read": 0})
    cost: float = 0.0
    stop_reason: str = ""              # 非空表示正在被终止:user | timeout | limit | quota
    proc: Any = None
    last_call_text: str = ""           # 最近一次模型调用输出的正文
    last_call_tools: bool = False
    answers: dict[str, dict] = field(default_factory=dict)     # 待回答的提问 request_id → 问题
    lock: threading.RLock = field(default_factory=threading.RLock)
    tokens_before: int = 0             # 该用户今天在本次运行之前已经用掉的 token
    daily_limit: int = 10**12
    citations_new: list[str] = field(default_factory=list)     # 本次运行里工具返回过的证据编号
    seen_refs: set[str] = field(default_factory=set)            # 本次运行里已经完整返回过的片段
    _buf: dict[str, list[tuple[int, str]]] = field(default_factory=lambda: {"delta": [], "thinking": []})
    library_full: bool = False
    knowledge_release: Any = None      # immutable bundle captured once for the whole run
    _buf_at: float = 0.0

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def over_time(self) -> bool:
        return self.elapsed() > self.max_seconds + self.grace

    def budget_used(self) -> int:
        """已经用掉的工具调用额度。全站只有这一个口径:后端工具 + dsh 自带的干活工具;
        加载技能、更新计划、向用户提问不算。网关、工具服务和提示词里说的"最多 N 次"都按它算。"""
        return self.mcp_calls + self.local_calls


class Hub:
    def __init__(self) -> None:
        self._by_token: dict[str, RunContext] = {}
        self._by_run: dict[str, RunContext] = {}
        self._cond = threading.Condition()
        self._conv_locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # ---- 登记 ----
    def register(self, ctx: RunContext) -> None:
        with self._guard:
            self._by_token[ctx.token] = ctx
            self._by_run[ctx.run_id] = ctx

    def unregister(self, ctx: RunContext) -> None:
        with self._guard:
            self._by_token.pop(ctx.token, None)
            self._by_run.pop(ctx.run_id, None)

    def by_token(self, token: str | None) -> RunContext | None:
        return self._by_token.get(token or "")

    def by_run(self, run_id: str) -> RunContext | None:
        return self._by_run.get(run_id)

    def active_count(self) -> int:
        return len(self._by_run)

    def active_for_user(self, user_id: str) -> int:
        return sum(1 for c in self._by_run.values() if c.user_id == user_id)

    def conv_lock(self, conversation_id: str) -> threading.Lock:
        with self._guard:
            return self._conv_locks.setdefault(conversation_id, threading.Lock())

    # ---- 事件 ----
    def emit(self, run_id: str, type_: str, data: dict | None = None) -> int:
        """写入一条事件并唤醒正在等待的推送连接。返回事件序号。"""
        ctx = self._by_run.get(run_id)
        with (ctx.lock if ctx else threading.RLock()):
            with SessionLocal() as db:
                if ctx is not None:
                    ctx.seq += 1
                    seq = ctx.seq
                else:
                    seq = (db.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run_id)) or 0) + 1
                db.add(RunEvent(run_id=run_id, seq=seq, type=type_, data=data or {}))
                db.commit()
        with self._cond:
            self._cond.notify_all()
        return seq

    def buffer_text(self, ctx: RunContext, kind: str, call: int, text: str) -> None:
        """模型流式输出的片段先攒着,约 120 毫秒合并成一条事件入库,避免一个字一条记录。
        这里只动内存(网关在事件循环里调用),落库由 flush_text 在线程里做。"""
        if not text:
            return
        with ctx.lock:
            ctx._buf[kind].append((call, text))
            if not ctx._buf_at:
                ctx._buf_at = time.monotonic()

    def flush_due(self, ctx: RunContext) -> bool:
        return bool(ctx._buf_at) and time.monotonic() - ctx._buf_at > 0.12

    def flush_text(self, ctx: RunContext) -> None:
        with ctx.lock:
            self._flush_locked(ctx)

    def _flush_locked(self, ctx: RunContext) -> None:
        for kind in ("thinking", "delta"):
            parts = ctx._buf[kind]
            ctx._buf[kind] = []
            # 按所属的模型调用分组(通常只有一组),保持先后顺序
            groups: list[tuple[int, list[str]]] = []
            for call, text in parts:
                if groups and groups[-1][0] == call:
                    groups[-1][1].append(text)
                else:
                    groups.append((call, [text]))
            for call, texts in groups:
                self.emit(ctx.run_id, kind, {"call": call, "text": "".join(texts)})
        ctx._buf_at = 0.0

    def wait(self, timeout: float = 1.0) -> None:
        with self._cond:
            self._cond.wait(timeout)


hub = Hub()
