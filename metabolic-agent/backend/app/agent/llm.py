"""模型上游:dsh 说的是 Anthropic Messages 格式。上游若是 OpenAI 兼容格式,这里做双向转换。
另有一个不联网的模拟模型(LLM_MOCK=true),用来在没有额度时把整条链路跑通。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import traceback
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx

from ..config import get_settings
from ..runtime import get_provider
from .endpoints import api_endpoint

TIMEOUT = httpx.Timeout(connect=20, read=300, write=60, pool=20)
log = logging.getLogger(__name__)
CLIENT_NAME = 'metabolic-agent/0.1'


def sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


def error_body(kind: str, message: str) -> dict:
    return {"type": "error", "error": {"type": kind, "message": message}}


class UpstreamError(Exception):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"上游返回 {status}: {body[:300]}")
        self.status, self.body = status, body


# ---------- Anthropic 请求 → OpenAI 请求 ----------

def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return "" if content is None else str(content)


def to_openai(body: dict) -> dict:
    msgs: list[dict] = []
    system = _text_of(body.get("system"))
    if system:
        msgs.append({"role": "system", "content": system})
    for m in body.get("messages") or []:
        role, content = m.get("role"), m.get("content")
        if isinstance(content, str):
            msgs.append({"role": role, "content": content})
            continue
        if role == "user":
            texts: list[str] = []
            images: list[dict] = []

            def flush() -> None:
                if images:      # 带图的消息用分块写法,图片转成 data URL
                    msgs.append({"role": "user", "content": [*images, {"type": "text", "text": "\n".join(texts) or "请看图。"}]})
                elif texts:
                    msgs.append({"role": "user", "content": "\n".join(texts)})
                texts.clear()
                images.clear()

            for b in content or []:
                if b.get("type") == "tool_result":
                    flush()
                    msgs.append({"role": "tool", "tool_call_id": b.get("tool_use_id"), "content": _text_of(b.get("content")) or "(空)"})
                elif b.get("type") == "text":
                    texts.append(b.get("text", ""))
                elif b.get("type") == "image":
                    src = b.get("source") or {}
                    if src.get("type") == "base64" and src.get("data"):
                        images.append({"type": "image_url", "image_url": {"url": f"data:{src.get('media_type') or 'image/png'};base64,{src['data']}"}})
            flush()
        else:
            text, reasoning, calls = [], [], []
            for b in content or []:
                t = b.get("type")
                if t == "text":
                    text.append(b.get("text", ""))
                elif t == "thinking":
                    reasoning.append(b.get("thinking", ""))
                elif t == "tool_use":
                    calls.append({"id": b.get("id"), "type": "function",
                                  "function": {"name": b.get("name"), "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}})
            msg: dict = {"role": "assistant", "content": "".join(text) or None}
            if calls:
                msg["tool_calls"] = calls
            if reasoning:
                msg["reasoning_content"] = "".join(reasoning)
            msgs.append(msg)
    out: dict = {"model": body.get("model"), "messages": msgs, "stream": True, "stream_options": {"include_usage": True}}
    if body.get("max_tokens"):
        out["max_tokens"] = body["max_tokens"]
    tools = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                               "parameters": t.get("input_schema") or {"type": "object", "properties": {}}}}
             for t in body.get("tools") or [] if t.get("name")]
    if tools:
        out["tools"] = tools
        choice = (body.get("tool_choice") or {}).get("type")
        if choice in ("none", "auto"):
            out["tool_choice"] = choice
    return out


async def _openai_stream_as_anthropic(resp: httpx.Response, model: str) -> AsyncIterator[bytes]:
    """把 OpenAI 流式分片改写成 Anthropic 的事件流。"""
    yield sse("message_start", {"type": "message_start", "message": {
        "id": "msg_" + uuid.uuid4().hex[:24], "type": "message", "role": "assistant", "model": model, "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 0, "output_tokens": 0}}})
    index = -1
    open_kind: str | None = None      # thinking | text | tool
    tool_slots: dict[int, int] = {}   # OpenAI 的 tool index → Anthropic 的 block index
    stop, usage = "end_turn", {"input_tokens": 0, "output_tokens": 0}

    def close() -> list[bytes]:
        nonlocal open_kind
        if open_kind is None:
            return []
        open_kind = None
        return [sse("content_block_stop", {"type": "content_block_stop", "index": index})]

    async for line in resp.aiter_lines():
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if raw == "[DONE]":
            break
        try:
            chunk = json.loads(raw)
        except ValueError:
            continue
        u = chunk.get("usage")
        if u:
            usage = {"input_tokens": u.get("prompt_tokens", 0), "output_tokens": u.get("completion_tokens", 0),
                     "cache_read_input_tokens": (u.get("prompt_tokens_details") or {}).get("cached_tokens", u.get("prompt_cache_hit_tokens", 0)) or 0}
        for ch in chunk.get("choices") or []:
            d = ch.get("delta") or {}
            if d.get("reasoning_content"):
                if open_kind != "thinking":
                    for b in close():
                        yield b
                    index += 1
                    open_kind = "thinking"
                    yield sse("content_block_start", {"type": "content_block_start", "index": index, "content_block": {"type": "thinking", "thinking": ""}})
                yield sse("content_block_delta", {"type": "content_block_delta", "index": index, "delta": {"type": "thinking_delta", "thinking": d["reasoning_content"]}})
            if d.get("content"):
                if open_kind != "text":
                    for b in close():
                        yield b
                    index += 1
                    open_kind = "text"
                    yield sse("content_block_start", {"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}})
                yield sse("content_block_delta", {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": d["content"]}})
            for tc in d.get("tool_calls") or []:
                slot = tc.get("index", 0)
                fn = tc.get("function") or {}
                if slot not in tool_slots:
                    for b in close():
                        yield b
                    index += 1
                    open_kind = "tool"
                    tool_slots[slot] = index
                    yield sse("content_block_start", {"type": "content_block_start", "index": index, "content_block": {
                        "type": "tool_use", "id": tc.get("id") or "call_" + uuid.uuid4().hex[:20], "name": fn.get("name", ""), "input": {}}})
                if fn.get("arguments"):
                    yield sse("content_block_delta", {"type": "content_block_delta", "index": tool_slots[slot],
                                                      "delta": {"type": "input_json_delta", "partial_json": fn["arguments"]}})
            fr = ch.get("finish_reason")
            if fr:
                stop = {"tool_calls": "tool_use", "length": "max_tokens"}.get(fr, "end_turn")
    for b in close():
        yield b
    yield sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": usage})
    yield sse("message_stop", {"type": "message_stop"})


# ---------- 上游调用 ----------

async def stream_messages(body: dict, upstream: dict | None = None) -> AsyncIterator[bytes]:
    """按 Anthropic 事件流格式产出字节。上游报错时抛 UpstreamError(在产出任何字节之前)。
    upstream 不传时用当前生效的模型服务(后台保存的优先,其次环境变量)。"""
    s = get_settings()
    if s.llm_mock:
        async for b in mock_stream(body):
            yield b
        return
    p = upstream or get_provider()
    base, key, openai = p["base_url"], p["api_key"], p["api_format"] == "openai"
    if not key.strip():
        raise UpstreamError(503, '尚未配置真实模型 API Key，请在管理后台或私有配置中保存。')
    if p.get('_member'):
        from .model_policy import validate_member_destination

        try:
            base = validate_member_destination(base)
        except (PermissionError, ValueError) as exc:
            log.warning('Member model destination rejected:\n%s', traceback.format_exc())
            raise UpstreamError(403, str(exc)) from exc
    target = api_endpoint(base, 'chat/completions' if openai else 'messages')
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        if openai:
            req = client.build_request("POST", target, json=to_openai(body),
                                       headers={"Authorization": "Bearer " + key, "Accept": "text/event-stream", "User-Agent": CLIENT_NAME})
        else:
            req = client.build_request("POST", target, json=body,
                                       headers={"x-api-key": key, "Authorization": "Bearer " + key,
                                                "anthropic-version": "2023-06-01", "Accept": "text/event-stream", "User-Agent": CLIENT_NAME})
        resp = await client.send(req, stream=True)
        try:
            ctype = resp.headers.get("content-type", "")
            if resp.status_code >= 400 or "html" in ctype:
                text = (await resp.aread()).decode("utf-8", "replace")
                detail = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).replace(key, '[redacted]')
                raise UpstreamError(resp.status_code if resp.status_code >= 400 else 502, detail[:600])
            if openai:
                async for b in _openai_stream_as_anthropic(resp, body.get("model", "")):
                    yield b
            else:
                async for b in resp.aiter_bytes():
                    yield b
        finally:
            await resp.aclose()


async def list_models(upstream: dict) -> list[str]:
    """向模型服务要它支持的模型名。各家路径不完全一样,挨个试;都不行就抛 UpstreamError。"""
    root, key = upstream["base_url"], upstream["api_key"]
    if not key.strip():
        raise UpstreamError(503, '尚未配置真实模型 API Key')
    roots = [root] + ([root[: -len("/anthropic")]] if root.endswith("/anthropic") else [])
    headers = {"Authorization": "Bearer " + key, "x-api-key": key, "anthropic-version": "2023-06-01", "User-Agent": CLIENT_NAME}
    last = (502, "没有拿到模型列表")
    async with httpx.AsyncClient(timeout=httpx.Timeout(15)) as client:
        urls = dict.fromkeys(url for r in roots for url in (api_endpoint(r, 'models'), r.rstrip('/') + '/models'))
        for url in urls:
            try:
                resp = await client.get(url, headers=headers)
            except httpx.HTTPError as e:
                log.warning('Model-list connection failed:\n%s', traceback.format_exc().replace(key, '[redacted]'))
                last = (502, f"连不上 {url}:{type(e).__name__}")
                continue
            if resp.status_code == 200 and "json" in resp.headers.get("content-type", ""):
                try:
                    data = resp.json()
                except ValueError:
                    log.warning('Invalid model-list JSON:\n%s', traceback.format_exc().replace(key, '[redacted]'))
                    continue
                items = (data.get("data") or data.get("models") or []) if isinstance(data, dict) else data
                ids = sorted({str(i.get("id") or i.get("name") or "") for i in items if isinstance(i, dict)} - {""})
                if ids:
                    return ids
            elif resp.status_code in (401, 403, 429):
                raise UpstreamError(resp.status_code, '密钥、模型权限或套餐额度未通过验证')
            elif last[0] == 502:
                last = (resp.status_code, "这个服务没有提供模型列表接口")
    raise UpstreamError(*last)


async def complete_text(system: str, user: str | list, *, model: str, max_tokens: int = 1500, upstream: dict | None = None) -> tuple[str, dict[str, int]]:
    """一次性(非工具)调用,核验、推荐追问和看图用。user 可以是一段文字,也可以是内容块列表(看图时带图片块)。返回 (正文, 用量)。"""
    body = {"model": model, "max_tokens": max_tokens, "stream": True, "system": system,
            "messages": [{"role": "user", "content": user}], "thinking": {"type": "disabled"}}

    async def once(b: dict) -> tuple[str, dict[str, int]]:
        text: list[str] = []
        usage = {"input": 0, "output": 0, "cache_read": 0}
        parser = SSEParser()
        async for chunk in stream_messages(b, upstream):
            for ev in parser.feed(chunk):
                t = ev.get("type")
                if t == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                    text.append(ev["delta"].get("text", ""))
                read_usage(ev, usage)
        return "".join(text), usage

    try:
        return await once(body)
    except UpstreamError as e:
        # 有的模型不认"关闭思考"这个参数(例如只接受 low / high 的):去掉它再试一次
        if e.status == 400 and any(k in (e.body or "").lower() for k in ("reasoning", "thinking")):
            body.pop("thinking", None)
            return await once(body)
        raise


class SSEParser:
    """从字节流里取出 data: 行的 JSON。"""

    def __init__(self) -> None:
        self._buf = b""

    def feed(self, chunk: bytes) -> list[dict]:
        self._buf += chunk
        out: list[dict] = []
        while True:
            i = self._buf.find(b"\n")
            if i < 0:
                break
            line, self._buf = self._buf[:i].strip(), self._buf[i + 1:]
            if line.startswith(b"data:"):
                raw = line[5:].strip()
                if raw and raw != b"[DONE]":
                    try:
                        out.append(json.loads(raw))
                    except ValueError:
                        pass
        return out


def read_usage(ev: dict, usage: dict[str, int]) -> None:
    u = None
    if ev.get("type") == "message_start":
        u = (ev.get("message") or {}).get("usage")
    elif ev.get("type") == "message_delta":
        u = ev.get("usage")
    if not u:
        return
    if u.get("input_tokens"):
        usage["input"] = max(usage["input"], int(u["input_tokens"]) + int(u.get("cache_read_input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0))
    if u.get("cache_read_input_tokens"):
        usage["cache_read"] = max(usage["cache_read"], int(u["cache_read_input_tokens"]))
    if u.get("output_tokens"):
        usage["output"] = max(usage["output"], int(u["output_tokens"]))


# ---------- 模拟模型 ----------

def _last_user_blocks(body: dict) -> tuple[str, list[str]]:
    """返回 (最后一条用户消息里的正文, 其中的工具结果文本)。跳过 dsh 注入的 system-reminder。"""
    for m in reversed(body.get("messages") or []):
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str):
            return c, []
        texts = [b.get("text", "") for b in c if b.get("type") == "text" and not b.get("text", "").lstrip().startswith(("<system-reminder>", "[系统提示]"))]
        results = [_text_of(b.get("content")) for b in c if b.get("type") == "tool_result"]
        return "\n".join(texts), results
    return "", []


def _tool_named(body: dict, suffix: str) -> str | None:
    for t in body.get("tools") or []:
        if t.get("name", "").endswith(suffix):
            return t["name"]
    return None


async def mock_stream(body: dict) -> AsyncIterator[bytes]:
    text, results = _last_user_blocks(body)
    system = _text_of(body.get("system"))
    tool_use: tuple[str, dict] | None = None
    answer = ""
    if "只输出 JSON" in system or "只输出 JSON" in text:                      # 核验 / 推荐追问
        tags = re.findall(r"\[(?:E|M)\d+\]", text)
        claims = [{"claim": "模拟核验:该判断与所引原文一致。", "tags": [t.strip("[]")], "basis": "literature", "verdict": "supported", "reason": "原文有直接表述"} for t in dict.fromkeys(tags[:3])]
        answer = json.dumps({"claims": claims, "followups": ["这些记录分别来自哪几篇论文?", "有没有报道具体产量的记录?", "换成大肠杆菌作宿主有哪些做法?"]}, ensure_ascii=False)
    elif results:
        tags = list(dict.fromkeys(re.findall(r"\[((?:E|M)\d+)\]", "\n".join(results))))
        if tags:
            cites = "".join(f"[{t}]" for t in tags[:2])
            more = f"另有片段提到相关的改造策略[{tags[2]}]。" if len(tags) > 2 else ""
            answer = (f"**(模拟模型的回答,仅用于联调)** 知识库里检索到了与问题相关的原文片段{cites}。{more}\n\n"
                      "推断:这些记录信息不完整、尚未独立科学验收,空缺的字段是\"未提取\",不能当作没有做。")
            if any("Neo4j 固定版本查询" in r for r in results):
                answer = (f"**(模拟模型的回答,仅用于联调)** 已从固定版 Neo4j 返回实体与来源提及{cites}。\n\n"
                          "引用中保留了实体版本、科学数据版本和记录编号。这里只验证查询与引用链路，不证明实体相关的实验结论已经验收。")
        else:
            answer = "(模拟模型)工具没有返回可引用的证据,知识库里没有找到相关内容。"
    elif not body.get("tools"):
        answer = "模拟会话"
    else:
        ask, search = _tool_named(body, "ask_user_question"), _tool_named(body, "kb_search")
        external = _tool_named(body, "neo4j_search")
        explicit = re.search(r"Neo4j\s*[:：]\s*([A-Za-z0-9_.:-]+)", text, re.I)
        record_reader = _tool_named(body, "neo4j_read_record")
        record_request = re.search(r"Neo4j\s+record\s*[:：]\s*([A-Za-z0-9_.:-]+)", text, re.I)
        if record_reader and record_request:
            tool_use = (record_reader, {"record_id": record_request.group(1)})
        elif external and explicit:
            tool_use = (external, {"query": explicit.group(1), "limit": 2})
        elif "澄清" in text and ask:
            tool_use = (ask, {"questions": [{"id": "host", "question": "你关心的是哪种宿主?", "header": "宿主",
                                             "options": [{"label": "酿酒酵母", "description": "Saccharomyces cerevisiae"},
                                                         {"label": "大肠杆菌", "description": "Escherichia coli"}]}]})
        elif search:
            tool_use = (search, {"query": "fatty acid production yeast" if re.search(r"[一-鿿]", text) else text[:80]})
        else:
            answer = "(模拟模型)这是不查知识库时的回答,没有引用任何文献证据。推断:需要结合具体宿主与产物才能判断。"

    usage = {"input_tokens": 1200 + len(json.dumps(body.get("messages"), ensure_ascii=False)) // 3, "output_tokens": 0}
    yield sse("message_start", {"type": "message_start", "message": {"id": "msg_mock_" + uuid.uuid4().hex[:12], "type": "message", "role": "assistant",
                                                                    "model": body.get("model", "mock"), "content": [], "stop_reason": None, "usage": usage}})
    if tool_use:
        name, args = tool_use
        yield sse("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
        for piece in ("先在知识库里", "检索一下相关原文。"):
            await asyncio.sleep(0.05)
            yield sse("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": piece}})
        yield sse("content_block_stop", {"type": "content_block_stop", "index": 0})
        yield sse("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_mock_" + uuid.uuid4().hex[:12], "name": name, "input": {}}})
        yield sse("content_block_delta", {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": json.dumps(args, ensure_ascii=False)}})
        yield sse("content_block_stop", {"type": "content_block_stop", "index": 1})
        stop, out_tokens = "tool_use", 40
    else:
        yield sse("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
        for i in range(0, len(answer), 6):
            await asyncio.sleep(0.02)
            yield sse("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": answer[i:i + 6]}})
        yield sse("content_block_stop", {"type": "content_block_stop", "index": 0})
        stop, out_tokens = "end_turn", max(1, len(answer) // 2)
    yield sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": out_tokens}})
    yield sse("message_stop", {"type": "message_stop"})
