"""运行配置。全部来自环境变量或 backend/.env,不在代码里写任何密钥。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BACKEND_DIR / ".env"), env_file_encoding="utf-8", extra="ignore")

    # --- 基础 ---
    app_name: str = "代谢工程智能体"
    site_icp_number: str = Field(default="", pattern=r"^(?:[一-龥]ICP备[0-9]{6,16}号(?:-[0-9]+)?)?$")
    secret_key: str = "dev-only-change-me"          # 部署时必须改
    token_hours: int = 72
    cookie_secure: bool = False                      # 网站走 HTTPS 时设为 true,登录凭证只在加密连接里发送
    public_base_url: str = "http://127.0.0.1:8000"  # 沙箱里的 dsh 用它回连后端(网关与 MCP)
    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173"

    # --- 存储 ---
    database_url: str = ""                           # 留空时本机起一个内嵌 PostgreSQL(仅开发用)
    data_dir: Path = PROJECT_DIR / "data"
    kb_package_dir: Path = PROJECT_DIR / "data" / "kb" / "data-examples-handoff-20261113" / "knowledge_sample"
    demo_kb_schema: str = "public"                 # operator-selected immutable display dataset

    # --- 模型 ---
    llm_api_key: str = ""                           # provider-neutral private configuration
    llm_base_url: str = ""                          # falls back to legacy DeepSeek fields
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/anthropic"   # dsh 走 Anthropic 兼容接口
    deepseek_openai_base_url: str = "https://api.deepseek.com"       # 核验等后台调用走 OpenAI 兼容接口
    model_default: str = "deepseek-flash"
    model_verify: str = "deepseek-flash"
    llm_mock: bool = False                           # True 时不调真实模型,用内置脚本应答(开发与自测)
    llm_api_format: str = "anthropic"                # 上游接口格式:anthropic(/v1/messages)或 openai(/v1/chat/completions)
    llm_max_tokens: int = 393216                     # 单次输出上限。默认是 DeepSeek 官方的最大值 384K(393216);中转服务不接受这么大时在后台调小

    # --- 向量与重排(硅基流动) ---
    kb_vector_enabled: bool = False                  # explicit opt-in; disabled for the non-vector workflow
    siliconflow_api_key: str = ""
    siliconflow_base_url: str = "https://api.siliconflow.cn/v1"
    embed_model: str = "Qwen/Qwen3-Embedding-4B"
    embed_dim: int = 1024
    rerank_model: str = "BAAI/bge-reranker-v2-m3"

    # --- 已发布 Neo4j 只读接入；地址和版本仅由操作者配置 ---
    neo4j_enabled: bool = False
    neo4j_endpoint: str = ""
    neo4j_entity_release: str = ""
    neo4j_quality_release: str = ""
    neo4j_timeout_seconds: float = Field(default=25, gt=0, le=45)
    neo4j_max_response_bytes: int = Field(default=524288, ge=4096, le=1048576)
    neo4j_pointer_path: Path | None = None
    neo4j_query_python: Path | None = None
    neo4j_query_script: Path | None = None
    neo4j_semantic_enabled: bool = False
    neo4j_semantic_profile: Path | None = None
    neo4j_semantic_timeout_seconds: float = Field(default=60, gt=0, le=120)
    corpus_enabled: bool = False
    corpus_profile: Path | None = None
    corpus_pointer_snapshot: Path | None = None
    neo4j_pinned_release: bool = False

    # --- 独立只读知识服务；空 URL 使用原本机后端 ---
    knowledge_api_url: str = ""
    knowledge_api_token: str = ""
    knowledge_release_mode: Literal['pinned', 'registry'] = 'pinned'
    knowledge_bundle_manifest: Path | None = None
    knowledge_catalog_manifest: Path | None = None
    knowledge_corpus_version: str = ""
    knowledge_profile_fingerprint: str = ""
    knowledge_timeout_seconds: float = Field(default=40, gt=0, le=45)
    knowledge_max_response_bytes: int = Field(default=1048576, ge=4096, le=2097152)

    # --- 智能体与沙箱 ---
    sandbox_driver: str = "local"                    # local:本机进程;docker:每个用户一个容器
    sandbox_image: str = "metabolic-agent-sandbox:latest"
    sandbox_network: str = ""                        # docker 模式下沙箱容器加入的网络(只能通到后端)
    # 只在 local 模式下生效:任务模式里命令能写哪里。workspace-write = 只能写本会话的工作目录(默认,靠 dsh 自带的文件沙箱);
    # danger-full-access = 不限制(只应在自己的开发机上临时用;docker 模式下容器本身就是边界,不看这一项)
    local_task_permission: str = "workspace-write"
    sandbox_idle_minutes: int = 20
    sandbox_cpus: float = 1.0
    sandbox_memory: str = "2g"
    sandbox_pids: int = 256
    qa_max_seconds: int = 300
    qa_max_tool_calls: int = 20
    task_max_seconds: int = 900
    task_max_tool_calls: int = 60
    max_concurrent_runs: int = 6                    # 全站同时进行的回答数上限,超过的排队(后台可改)
    max_concurrent_per_user: int = 3                 # 每个账号同时进行的回答数上限,免得一个人占满名额(后台可改)
    run_debug: bool = False                          # True 时把运行器的原始输出记到沙箱目录,排查问题用

    # --- 限额 ---
    daily_token_limit: int = 30_000_000  # 每人每天的 token 上限(输入+输出,含多轮累计),后台可改
    upload_max_mb: int = 20

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def sandboxes_dir(self) -> Path:
        return self.data_dir / "sandboxes"

    @property
    def pg_dir(self) -> Path:
        return self.data_dir / "pg"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    for d in (s.data_dir, s.files_dir, s.sandboxes_dir):
        d.mkdir(parents=True, exist_ok=True)
    return s
