from __future__ import annotations

import importlib
import json
import logging
import threading
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select

from .config import BACKEND_DIR, PROJECT_DIR, get_settings
from .db import SessionLocal, init_db
from .models import User
from .security import hash_password
from .release import STARTED_BUILD

log = logging.getLogger("app")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


def seed_users() -> None:
    """库里一个账号都没有时,按 seed_users.json 建初始账号(部署后请立刻改密码)。"""
    from .routers.auth import add_example_project

    path = BACKEND_DIR / "seed_users.json"
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(User)) or not path.exists():
            return
        for u in json.loads(path.read_text(encoding="utf-8")):
            user = User(username=u["username"], password_hash=hash_password(u["password"]), display_name=u.get("display_name", ""),
                        is_admin=bool(u.get("is_admin")))
            db.add(user)
            db.flush()
            add_example_project(db, user)
        db.commit()


def vector_bootstrap() -> None:
    """配了向量服务的密钥时:自检库里的向量和当前模型对不对得上,对不上就在后台重建。
    重建期间检索只用全文匹配,不影响使用;建完自动切换。"""
    from .kb import embed

    try:
        with SessionLocal() as db:
            status = embed.vector_status(db)
            log.info("向量检索状态: %s", status)
            if status == "mismatch":
                log.info("库内向量与当前向量模型不匹配,开始在后台重建…")
                log.info("向量重建结果: %s", embed.reindex_all(db))
    except Exception as e:  # 向量只是增强项,出错不影响网站
        log.warning("向量自检或重建失败: %s: %s", type(e).__name__, e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    init_db()
    from .agent import manager
    from .agent.skills_seed import seed_skills
    from .kb.importer import import_package

    if not s.knowledge_api_url:
        try:
            res = import_package()
            log.info("知识库: %s", res)
        except Exception:
            import traceback
            log.warning("知识库导入失败:\n%s", traceback.format_exc())
    with SessionLocal() as db:
        seed_skills(db)
    seed_users()
    from .agent import sandbox

    log.info("工作区目录权限: %s", sandbox.prepare_root())
    n = manager.recover_on_startup()
    if n:
        log.info("重启恢复: %d 个未完成的运行已标记为中断", n)
    threading.Thread(target=manager.janitor, daemon=True, name="janitor").start()
    if not s.knowledge_api_url and s.kb_vector_enabled and s.siliconflow_api_key:
        threading.Thread(target=vector_bootstrap, daemon=True, name="vector-bootstrap").start()
    if s.secret_key == "dev-only-change-me":
        log.warning("SECRET_KEY 还是开发默认值,部署前必须修改")
    try:
        yield
    finally:
        from .semantic.service import close_workers
        close_workers()


app = FastAPI(title=get_settings().app_name, lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
from .knowledge.contracts import KnowledgeError
from fastapi.responses import JSONResponse


@app.exception_handler(KnowledgeError)
async def knowledge_unavailable(request, exc):
    return JSONResponse(status_code=503, content={"detail": "知识库暂时不可用或固定版本校验失败。"})


app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

from .agent import gateway, mcp  # noqa: E402

app.include_router(gateway.router)
app.include_router(mcp.router)
for name in ("auth", "chat", "kb", "workspace", "evidence", "compare", "admin", "models", "neo4j", "corpus", "knowledge", "library"):
    try:
        app.include_router(importlib.import_module(f"app.routers.{name}").router)
    except ModuleNotFoundError as e:
        if e.name != f"app.routers.{name}":
            raise


@app.get("/api/health")
def health():
    from .agent.hub import hub

    s = get_settings()
    return {"ok": True, "active_runs": hub.active_count(), "sandbox": s.sandbox_driver, "mock": s.llm_mock,
            "build": dict(STARTED_BUILD),
            "neo4j": {"entity_release_id": s.neo4j_entity_release,
                      "quality_release_id": s.neo4j_quality_release} if s.neo4j_enabled else None}


# 生产环境由后端直接托管前端构建产物(也可以交给 Caddy)
DIST = PROJECT_DIR / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith(("api/", "gw/", "mcp")):
            raise HTTPException(404)
        f = (DIST / path).resolve()
        index = DIST / "index.html"
        if path and f != index.resolve() and f.is_file() and DIST.resolve() in f.parents:
            return FileResponse(f)
        # 入口页不让浏览器缓存:它里面写着带版本号的脚本文件名,缓存了就会在更新网站后还看到旧页面
        headers = {"Cache-Control": "no-cache"}
        number = get_settings().site_icp_number
        if not number:
            return FileResponse(index, headers=headers)

        # Serve the same crawlable link on login and every SPA route, outside the React root.
        html = index.read_text(encoding="utf-8")
        stylesheet = '<link rel="stylesheet" href="/assets/site-footer.css">'
        footer = (
            '<footer class="site-footer">'
            '<a href="https://beian.miit.gov.cn/" target="_blank" rel="noopener noreferrer">'
            f'{escape(number)}</a></footer>'
        )
        html = html.replace("</head>", stylesheet + "</head>", 1)
        return HTMLResponse(html.replace("</body>", footer + "</body>", 1), headers=headers)
