"""MCP 工具服务(Streamable HTTP,无状态,直接以 JSON 应答)。
dsh 连接时带着本次运行的令牌;令牌决定能看到哪些工具,也决定工具读的是谁的数据。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse, Response

from .hub import RunContext, hub
from .tools import TOOLS, call_tool, tools_for

router = APIRouter()
PROTOCOL = "2025-06-18"


def _handle(ctx: RunContext, msg: dict) -> dict | None:
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:           # 通知,不需要应答
        return None

    def ok(result: Any) -> dict:
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    if method == "initialize":
        return ok({"protocolVersion": params.get("protocolVersion") or PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "metabolic-lab", "version": "1.0.0"},
                   "instructions": "代谢工程知识库、用户材料与记忆工具。返回内容里的 [E1]、[M1] 是证据编号,回答时原样引用。"})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": [{"name": n, "description": TOOLS[n]["description"], "inputSchema": TOOLS[n]["schema"]} for n in tools_for(ctx)]})
    if method == "tools/call":
        from ..knowledge.releases.selection import release_scope
        with release_scope(ctx.knowledge_release):
            text, is_error = call_tool(ctx, params.get("name", ""), params.get("arguments") or {})
        return ok({"content": [{"type": "text", "text": text}], "isError": is_error})
    if method in ("resources/list", "resources/templates/list", "prompts/list"):
        key = {"resources/list": "resources", "resources/templates/list": "resourceTemplates", "prompts/list": "prompts"}[method]
        return ok({key: []})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


@router.post("/mcp")
def mcp_post(request: Request, payload: Any = Body(...)):
    token = request.headers.get("authorization", "").removeprefix("Bearer ").strip() or request.headers.get("x-run-token", "")
    ctx = hub.by_token(token)
    if ctx is None:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "运行令牌无效或本次运行已结束"}}, status_code=401)
    if isinstance(payload, list):
        out = [r for r in (_handle(ctx, m) for m in payload if isinstance(m, dict)) if r is not None]
        return JSONResponse(out) if out else Response(status_code=202)
    if not isinstance(payload, dict):
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, status_code=400)
    res = _handle(ctx, payload)
    return JSONResponse(res) if res is not None else Response(status_code=202)


@router.get("/mcp")
def mcp_get():
    # 不提供服务端主动推送的流;按规范返回 405,客户端会只用 POST
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp")
def mcp_delete():
    return Response(status_code=200)
