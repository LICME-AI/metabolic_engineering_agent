"""模型网关:沙箱里的 dsh 只拿到本次运行的临时令牌,所有模型请求都打到这里。
网关换上真实密钥转发给上游,顺带做三件事:把流式正文分给界面、记用量、到上限时收尾。"""
from __future__ import annotations

import asyncio
import json
import re
import logging
import time
import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ..db import SessionLocal
from ..models import UsageLedger
from ..runtime import cost_of, get_cfg
from .hub import RunContext, hub
from .llm import SSEParser, UpstreamError, error_body, read_usage, sse, stream_messages

router = APIRouter()
log = logging.getLogger("app.gateway")
FIRST_BYTE = 75

WRAP_UP = "[系统提示] 本次运行的工具调用次数或时间已经用完。不要再调用任何工具,立刻根据已经拿到的信息给出最终回答(照常标注证据编号),并说明哪些内容没来得及查证。"
SOON = "[系统提示] 本次运行的工具调用次数或时间快用完了。最多再做一两次最必要的查询,然后根据已经拿到的信息给出最终回答。"


_learned_cap: dict[tuple[str, str], int] = {}     # (接口地址, 模型名) → 这个模型自己报的单次输出上限


def _parse_cap(text: str) -> int:
    """从"max_tokens 太大"的报错里读出模型允许的上限;读不出来就用哪家都接受的 8192。"""
    m = (re.search(r"\[\s*\d+\s*,\s*(\d{3,7})\s*\]", text or "")
         or re.search(r"(?:<=|≤|>|at most|maximum(?: value)?(?: is| of)?|up to|less than or equal to|not exceed|no more than|不能超过|最大为?)\s*(\d{3,7})", text or "", re.I))
    return max(1024, int(m.group(1))) if m else 8192


def _add_hint(body: dict, extra: str) -> None:
    """把提示接在最后一条用户消息的末尾,而不是系统提示词后面。
    系统提示词和前面的对话是每次请求都一样的前缀,模型服务会缓存;在系统提示词上加字会让整段缓存失效,接在末尾不会。"""
    msgs = body.get("messages") or []
    last = msgs[-1] if msgs and isinstance(msgs[-1], dict) and msgs[-1].get("role") == "user" else None
    if last is None:
        msgs.append({"role": "user", "content": extra})
        body["messages"] = msgs
    elif isinstance(last.get("content"), str):
        msgs[-1] = {**last, "content": last["content"] + "\n\n" + extra}
    else:
        msgs[-1] = {**last, "content": [*(last.get("content") or []), {"type": "text", "text": extra}]}


async def _local_message(text: str, model: str) -> AsyncIterator[bytes]:
    """不经过上游,直接让本轮以一段固定的话结束。"""
    yield sse("message_start", {"type": "message_start", "message": {"id": "msg_local_" + uuid.uuid4().hex[:12], "type": "message", "role": "assistant",
                                                                    "model": model, "content": [], "stop_reason": None, "usage": {"input_tokens": 0, "output_tokens": 0}}})
    yield sse("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
    yield sse("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}})
    yield sse("content_block_stop", {"type": "content_block_stop", "index": 0})
    yield sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 0}})
    yield sse("message_stop", {"type": "message_stop"})


def _record(ctx: RunContext, usage: dict[str, int], kind: str = "agent") -> None:
    if not (usage["input"] or usage["output"]):
        return
    cost = cost_of(usage)
    with ctx.lock:
        for k in ("input", "output", "cache_read"):
            ctx.usage[k] += usage[k]
        ctx.cost += cost
    with SessionLocal() as db:
        db.add(UsageLedger(user_id=ctx.user_id, run_id=ctx.run_id, kind=kind, model=ctx.model, input_tokens=usage["input"],
                           output_tokens=usage["output"], cache_read_tokens=usage["cache_read"], cost=cost, own_key=ctx.own_key))
        db.commit()


@router.post("/gw/v1/messages")
async def gw_messages(request: Request):
    token = request.headers.get("x-api-key") or request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    ctx = hub.by_token(token)
    if ctx is None:
        return JSONResponse(error_body("authentication_error", "运行令牌无效或本次运行已结束"), status_code=401)
    body = await request.json()
    cfg = get_cfg()
    body["model"] = ctx.model
    cap = ctx.max_tokens or cfg["model"]["max_tokens"]
    cap_key = ((ctx.upstream or {}).get("base_url", ""), ctx.model)
    if _learned_cap.get(cap_key):          # 这个模型以前说过自己最多输出多少:直接按它的来
        cap = min(cap or _learned_cap[cap_key], _learned_cap[cap_key])
    if cap and body.get("max_tokens", 0) > cap:
        body["max_tokens"] = cap
    main = bool(body.get("tools"))          # 带工具的是智能体主循环;不带工具的是 dsh 自己的小请求(如生成标题)
    call = 0
    local: str | None = None
    forced = False
    if main:
        with ctx.lock:
            ctx.llm_calls += 1
            call = ctx.llm_calls
        used_today = ctx.tokens_before + ctx.usage["input"] + ctx.usage["output"]
        if ctx.stop_reason:
            local = "本次运行已停止。"
        elif not ctx.own_key and used_today >= ctx.daily_limit:
            ctx.stop_reason = "quota"
            local = "今天的用量已经到上限,本次回答到此为止。可以明天继续,或请管理员调整上限。"
        elif ctx.wrap_calls >= 3:
            # 已经三次要求收尾,模型仍然只想调工具:不再耗下去
            ctx.stop_reason = "limit"
            local = "这个问题需要的查询步骤超过了单次回答的上限,没能在限额内得出结论。可以把问题拆小一点再问,或请管理员调高工具调用上限。"
        elif ctx.budget_used() >= ctx.max_tool_calls or ctx.elapsed() > ctx.max_seconds * 0.85:
            # 到上限:这一轮不允许再调工具,必须用已经拿到的证据作答
            ctx.wrap_calls += 1
            forced = True
            # 正在写最终回答时不要被时限拦腰截断:在时限之外再留一段时间把话说完
            ctx.grace = max(ctx.grace, 60.0, ctx.max_seconds * 0.25)
            _add_hint(body, WRAP_UP)
            body["tool_choice"] = {"type": "none"}
        elif ctx.budget_used() >= ctx.max_tool_calls - 3 or ctx.elapsed() > ctx.max_seconds * 0.7:
            _add_hint(body, SOON)

    # 上游偶尔会接了请求却迟迟不出第一个字:等 FIRST_BYTE 秒没动静就断开重发一次
    t0 = time.monotonic()
    size = len(json.dumps(body, ensure_ascii=False)) if log.isEnabledFor(logging.INFO) else 0
    first = b""
    try:
        attempt, cap_fixed, choice_fixed = 0, False, False
        while True:
            agen = _local_message(local, ctx.model) if local else stream_messages(body, ctx.upstream)
            try:
                first = await asyncio.wait_for(agen.__anext__(), timeout=FIRST_BYTE)
                break
            except UpstreamError as e:
                # 模型嫌"单次最多输出"太大(各家上限不一样):按它报的上限改小重发,并记住,之后直接用
                if not cap_fixed and e.status == 400 and "max_tokens" in (e.body or "").lower() and body.get("max_tokens"):
                    cap_fixed = True
                    limit = min(_parse_cap(e.body), int(body["max_tokens"]))
                    if limit < int(body["max_tokens"]):
                        _learned_cap[cap_key] = limit
                        body["max_tokens"] = limit
                        log.warning("run %s: 模型 %s 的单次输出上限是 %s,已按它调小", ctx.run_id[:8], ctx.model, limit)
                        continue
                # 个别上游不认 tool_choice=none:去掉它重发一次(超出的工具调用仍会被工具服务拒绝)
                if forced and not choice_fixed and "tool_choice" in body and 400 <= e.status < 500:
                    choice_fixed = True
                    body.pop("tool_choice", None)
                    continue
                raise
            except asyncio.TimeoutError:
                attempt += 1
                await agen.aclose()
                log.warning("run %s call %s: 上游 %ss 无响应(第 %s 次)", ctx.run_id[:8], call, FIRST_BYTE, attempt)
                if attempt == 2 or ctx.stop_reason:
                    await asyncio.to_thread(hub.emit, ctx.run_id, "warn", {"message": "模型服务长时间没有响应"})
                    return JSONResponse(error_body("api_error", "模型服务长时间没有响应"), status_code=504)
                await asyncio.to_thread(hub.emit, ctx.run_id, "note", {"text": "模型服务响应慢,正在重试…"})
        log.info("run %s call %s: %s 字节, 首字 %.1fs", ctx.run_id[:8], call, size, time.monotonic() - t0)
    except StopAsyncIteration:
        first = b""
    except UpstreamError as e:
        await asyncio.to_thread(hub.emit, ctx.run_id, "warn", {"message": f"模型服务返回错误({e.status})", "detail": e.body[:300]})
        return JSONResponse(error_body("api_error", str(e)), status_code=e.status if 400 <= e.status < 600 else 502)
    except Exception as e:  # 连接失败等
        await asyncio.to_thread(hub.emit, ctx.run_id, "warn", {"message": "连不上模型服务", "detail": f"{type(e).__name__}: {e}"[:300]})
        return JSONResponse(error_body("api_error", f"连接模型服务失败: {type(e).__name__}"), status_code=502)

    async def relay() -> AsyncIterator[bytes]:
        parser = SSEParser()
        usage = {"input": 0, "output": 0, "cache_read": 0}
        text: list[str] = []
        state = {"tool": False, "stop": ""}
        kinds: dict[int, str] = {}
        chunk = first
        try:
            while True:
                for ev in parser.feed(chunk):
                    t = ev.get("type")
                    if t == "content_block_start":
                        kind = (ev.get("content_block") or {}).get("type", "")
                        kinds[ev.get("index", 0)] = kind
                        if kind == "tool_use":
                            state["tool"] = True
                    elif t == "content_block_delta" and main:
                        d = ev.get("delta") or {}
                        if d.get("type") == "text_delta":
                            text.append(d.get("text", ""))
                            hub.buffer_text(ctx, "delta", call, d.get("text", ""))
                        elif d.get("type") == "thinking_delta":
                            hub.buffer_text(ctx, "thinking", call, d.get("thinking", ""))
                    elif t == "message_delta":
                        state["stop"] = (ev.get("delta") or {}).get("stop_reason") or state["stop"]
                    read_usage(ev, usage)
                if main and hub.flush_due(ctx):
                    await asyncio.to_thread(hub.flush_text, ctx)
                if chunk:
                    yield chunk
                chunk = await agen.__anext__()
        except StopAsyncIteration:
            pass
        finally:
            def finish() -> None:
                if main:
                    hub.flush_text(ctx)
                    ctx.last_call_text = "".join(text)
                    ctx.last_call_tools = state["tool"]
                    hub.emit(ctx.run_id, "call_end", {"call": call, "stop": "tool_use" if state["tool"] else (state["stop"] or "end_turn")})
                _record(ctx, usage)
            await asyncio.shield(asyncio.to_thread(finish))

    return StreamingResponse(relay(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/gw/v1/messages/count_tokens")
async def gw_count_tokens(request: Request):
    body = await request.json()
    return {"input_tokens": len(str(body.get("messages"))) // 3}
