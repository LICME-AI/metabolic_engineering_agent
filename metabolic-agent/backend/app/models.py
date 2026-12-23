"""核心业务表。知识库相关的表在 app/kb/models.py。"""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, new_id, now

ID = String(32)


def _pk() -> Mapped[str]:
    return mapped_column(ID, primary_key=True, default=new_id)


def _ts() -> Mapped[dt.datetime]:
    return mapped_column(DateTime(timezone=True), default=now)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = _pk()
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    display_name: Mapped[str] = mapped_column(String(64), default="")
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    daily_token_limit: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # None 表示用全局默认
    prefs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)             # 例如停用的技能
    created_at: Mapped[dt.datetime] = _ts()


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = _pk()
    user_id: Mapped[str] = mapped_column(ID, ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    is_example: Mapped[bool] = mapped_column(Boolean, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = _ts()
    updated_at: Mapped[dt.datetime] = _ts()


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = _pk()
    user_id: Mapped[str] = mapped_column(ID, ForeignKey("users.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(ID, ForeignKey("projects.id"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200), default="新会话")
    mode: Mapped[str] = mapped_column(String(8), default="qa")            # qa | task
    kb_mode: Mapped[str] = mapped_column(String(8), default="hybrid")     # none | text | hybrid(文本+图谱)
    compare_id: Mapped[str | None] = mapped_column(ID, nullable=True, index=True)  # 属于某次检索对照
    model_id: Mapped[str | None] = mapped_column(ID, nullable=True)        # 这个会话选用的模型(llm_models.id);空 = 站点默认模型
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)           # 对照实验的分支默认不进会话列表
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = _ts()
    updated_at: Mapped[dt.datetime] = _ts()


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("conversation_id", "client_msg_id", name="uq_msg_client"),)
    id: Mapped[str] = _pk()
    conversation_id: Mapped[str] = mapped_column(ID, ForeignKey("conversations.id"), index=True)
    user_id: Mapped[str] = mapped_column(ID, index=True)
    role: Mapped[str] = mapped_column(String(12))                         # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    client_msg_id: Mapped[str | None] = mapped_column(String(64), nullable=True)   # 前端生成,防重复提交
    run_id: Mapped[str | None] = mapped_column(ID, nullable=True, index=True)
    attachments: Mapped[list[str]] = mapped_column(JSONB, default=list)   # 选用的材料文件 id
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)     # 状态、核验概况、推荐追问等
    created_at: Mapped[dt.datetime] = _ts()


class Run(Base):
    """一次智能体运行。用户每发一条消息产生一条。"""
    __tablename__ = "runs"
    id: Mapped[str] = _pk()
    conversation_id: Mapped[str] = mapped_column(ID, ForeignKey("conversations.id"), index=True)
    user_id: Mapped[str] = mapped_column(ID, index=True)
    user_message_id: Mapped[str] = mapped_column(ID)
    assistant_message_id: Mapped[str | None] = mapped_column(ID, nullable=True)
    mode: Mapped[str] = mapped_column(String(8))
    kb_mode: Mapped[str] = mapped_column(String(8), default="hybrid")
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    # queued | running | waiting_user | completed | stopped | error | timeout | interrupted
    model: Mapped[str] = mapped_column(String(64), default="")
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True, default=new_id)  # 网关与 MCP 的本次运行令牌
    error: Mapped[str] = mapped_column(Text, default="")
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)    # 调用次数、token、耗时
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict) # 本次用到的 skill 版本、记忆、材料、开放的工具
    compare_id: Mapped[str | None] = mapped_column(ID, nullable=True, index=True)
    created_at: Mapped[dt.datetime] = _ts()
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RunEvent(Base):
    """运行事件:先入库再推送,浏览器刷新后按 seq 续传。"""
    __tablename__ = "run_events"
    __table_args__ = (Index("ix_run_events_run_seq", "run_id", "seq", unique=True),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ID, ForeignKey("runs.id"))
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(24))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[dt.datetime] = _ts()


class Citation(Base):
    """工具真实返回过的证据。只有这里登记过的编号才会渲染成可点击引用。"""
    __tablename__ = "citations"
    # 编号在一个会话内唯一并且连续(E1、E2…),这样多轮对话里旧编号不会和新编号撞车
    __table_args__ = (Index("ix_citations_conv_tag", "conversation_id", "tag", unique=True),
                      Index("ix_citations_conv_ref", "conversation_id", "kind", "ref_id"))
    id: Mapped[str] = _pk()
    run_id: Mapped[str] = mapped_column(ID, ForeignKey("runs.id"), index=True)
    conversation_id: Mapped[str] = mapped_column(ID, index=True)
    user_id: Mapped[str] = mapped_column(ID, index=True)
    tag: Mapped[str] = mapped_column(String(16))                           # E1、E2…;材料为 M1…
    kind: Mapped[str] = mapped_column(String(16))                          # chunk | source | field | record | entity | material
    ref_id: Mapped[str] = mapped_column(String(200))
    paper_id: Mapped[str] = mapped_column(String(200), default="")
    record_id: Mapped[str] = mapped_column(String(200), default="")
    title: Mapped[str] = mapped_column(Text, default="")
    quote: Mapped[str] = mapped_column(Text, default="")
    location: Mapped[str] = mapped_column(Text, default="")                # "正文第 146 行"之类,给人看的
    extra: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)     # 前后文、来源类型、DOI 等
    used: Mapped[bool] = mapped_column(Boolean, default=False)             # 最终回答里是否引用了它
    created_at: Mapped[dt.datetime] = _ts()


class Verification(Base):
    """引用核验:回答里的每条判断与所引原文是否一致。"""
    __tablename__ = "verifications"
    id: Mapped[str] = _pk()
    run_id: Mapped[str] = mapped_column(ID, ForeignKey("runs.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    claim: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    basis: Mapped[str] = mapped_column(String(16))        # literature | material | speculation
    verdict: Mapped[str] = mapped_column(String(16))      # supported | partial | unsupported | unchecked
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = _ts()


class FileObj(Base):
    __tablename__ = "files"
    id: Mapped[str] = _pk()
    user_id: Mapped[str] = mapped_column(ID, ForeignKey("users.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(ID, nullable=True, index=True)
    conversation_id: Mapped[str | None] = mapped_column(ID, nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(ID, nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(12))          # material | result | report
    name: Mapped[str] = mapped_column(String(255))
    rel_path: Mapped[str] = mapped_column(String(500))     # 相对 files_dir
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    mime: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = _ts()


class Memory(Base):
    __tablename__ = "memories"
    id: Mapped[str] = _pk()
    user_id: Mapped[str] = mapped_column(ID, ForeignKey("users.id"), index=True)
    scope: Mapped[str] = mapped_column(String(16))          # user | project | conversation
    scope_id: Mapped[str] = mapped_column(String(32), default="")
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _ts()
    updated_at: Mapped[dt.datetime] = _ts()


class Skill(Base):
    __tablename__ = "skills"
    id: Mapped[str] = _pk()
    name: Mapped[str] = mapped_column(String(64), unique=True)   # kebab-case,dsh 用它加载
    title: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[dt.datetime] = _ts()


class SkillVersion(Base):
    __tablename__ = "skill_versions"
    __table_args__ = (UniqueConstraint("skill_id", "version", name="uq_skill_version"),)
    id: Mapped[str] = _pk()
    skill_id: Mapped[str] = mapped_column(ID, ForeignKey("skills.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)               # SKILL.md 正文
    note: Mapped[str] = mapped_column(String(200), default="")
    author_id: Mapped[str | None] = mapped_column(ID, nullable=True)
    created_at: Mapped[dt.datetime] = _ts()


class EvidenceItem(Base):
    """证据夹条目。"""
    __tablename__ = "evidence_items"
    __table_args__ = (UniqueConstraint("user_id", "project_id", "kind", "ref_id", name="uq_evidence_item"),)
    id: Mapped[str] = _pk()
    user_id: Mapped[str] = mapped_column(ID, ForeignKey("users.id"), index=True)
    project_id: Mapped[str] = mapped_column(String(32), default="")   # 空串表示未归入项目
    kind: Mapped[str] = mapped_column(String(12))            # record | chunk | paper | entity
    ref_id: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[dt.datetime] = _ts()


class CompareExperiment(Base):
    """检索对照:同一问题按三种知识库配置各跑一遍。"""
    __tablename__ = "compare_experiments"
    id: Mapped[str] = _pk()
    user_id: Mapped[str] = mapped_column(ID, ForeignKey("users.id"), index=True)
    batch_id: Mapped[str | None] = mapped_column(ID, nullable=True, index=True)
    question: Mapped[str] = mapped_column(Text)
    arms: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)  # [{kb_mode, conversation_id, run_id}]
    created_at: Mapped[dt.datetime] = _ts()


class CompareBatch(Base):
    __tablename__ = "compare_batches"
    id: Mapped[str] = _pk()
    user_id: Mapped[str] = mapped_column(ID, ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    questions: Mapped[list[str]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(16), default="running")
    created_at: Mapped[dt.datetime] = _ts()


class UsageLedger(Base):
    __tablename__ = "usage_ledger"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ID, index=True)
    run_id: Mapped[str | None] = mapped_column(ID, nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(12))            # agent | verify | embed | rerank
    model: Mapped[str] = mapped_column(String(64), default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[float] = mapped_column(default=0.0)         # 人民币,按后台配置的单价估算
    own_key: Mapped[bool] = mapped_column(Boolean, default=False)   # 用的是成员自己的密钥:不占站点额度,也不算进全站费用
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class LlmModel(Base):
    """可以选用的模型。owner_id 为空是管理员建的全站模型(用站点的密钥,或这一条自己填的);
    有 owner_id 的是成员自己建的,必须带自己的密钥,只有本人看得到、用得了。"""
    __tablename__ = "llm_models"
    id: Mapped[str] = _pk()
    owner_id: Mapped[str | None] = mapped_column(ID, nullable=True, index=True)
    label: Mapped[str] = mapped_column(String(64))            # 给人看的名字
    model: Mapped[str] = mapped_column(String(120))           # 发给模型服务的模型名
    base_url: Mapped[str] = mapped_column(String(300), default="")   # 空 = 用站点的模型服务地址
    api_format: Mapped[str] = mapped_column(String(16), default="")  # anthropic | openai;空 = 跟站点一致
    api_key: Mapped[str] = mapped_column(String(400), default="")    # 空 = 用站点的密钥(只有全站模型可以留空)
    max_tokens: Mapped[int] = mapped_column(Integer, default=0)      # 单次输出上限;0 = 用站点的设置
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = _ts()


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[dt.datetime] = _ts()
