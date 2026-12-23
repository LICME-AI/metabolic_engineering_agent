"""dsh 运行器。作为独立进程启动(本机直接起,或在用户的沙箱容器里 docker exec),
只依赖标准库和 deepseek_harness SDK,与后端通过标准输入输出的 JSON 行通信。

后端 → 运行器(stdin):
  第一行是任务配置;之后可以有 {"type":"answer","request_id":..,"answers":[..]} 和 {"type":"cancel"}。
运行器 → 后端(stdout):
  {"type":"ready"} / {"type":"note",...} / {"type":"question",...} / {"type":"approval",...}
  / {"type":"result",...} / {"type":"error",...}
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import traceback

_out_lock = threading.Lock()


def out(obj: dict) -> None:
    line = json.dumps(obj, ensure_ascii=False, default=str)
    with _out_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


# 只把后端用得到的事件送回去,并裁掉体积大的字段(模型请求上下文、流式分片录像等)
KEEP = {"turn/start", "step/start", "assistant/message", "tool/call", "tool/result", "step/end", "turn/end", "session/title"}
RESULT_MAX = 6000


def slim(method: str, payload: dict) -> dict | None:
    if method == "session.status":
        return {"type": "note", "kind": "status", "status": payload.get("status"), "session": payload.get("sessionId")}
    if method != "session.event":
        return None
    ev = payload.get("event") or {}
    et = ev.get("type")
    if et not in KEEP:
        return None
    data = ev.get("data") or {}
    o: dict = {"type": "note", "kind": et, "seq": ev.get("seq"), "session": payload.get("sessionId")}
    if et == "assistant/message":
        blocks = []
        for b in (data.get("message") or {}).get("content") or []:
            t = b.get("type")
            if t == "text":
                blocks.append({"type": "text", "text": b.get("text", "")})
            elif t == "reasoning":
                blocks.append({"type": "reasoning", "text": (b.get("text") or b.get("reasoning") or "")[:4000]})
            elif t == "tool-call":
                blocks.append({"type": "tool-call", "id": b.get("id"), "name": b.get("name"), "arguments": b.get("arguments")})
        o["content"] = blocks
        o["usage"] = data.get("usage") or {}
    elif et == "tool/call":
        o.update(call_id=data.get("callId"), name=data.get("name"), arguments=data.get("arguments"))
    elif et == "tool/result":
        msg = data.get("message") or {}
        text = "".join(p.get("text", "") for p in msg.get("content") or [] if isinstance(p, dict) and p.get("type") == "text")
        o.update(call_id=msg.get("toolCallId"), is_error=bool(msg.get("isError")), text=text[:RESULT_MAX], length=len(text))
    elif et == "turn/end":
        o["reason"] = data.get("reason")
    elif et == "session/title":
        o["title"] = data.get("title")
    return o


def main() -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    job = json.loads(sys.stdin.readline())

    from deepseek_harness import DeepSeekHarness  # 延迟导入,配置读坏时能先报错

    pending: dict[str, queue.Queue] = {}
    stop = threading.Event()
    holder: dict = {}

    def read_stdin() -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("type") == "answer":
                q = pending.get(str(msg.get("request_id")))
                if q is not None:
                    q.put(msg)
            elif msg.get("type") == "cancel":
                break
        # 收到取消或后端关闭了管道:结束等待中的提问,关掉 dsh,然后退出
        stop.set()
        for q in list(pending.values()):
            q.put({"cancelled": True})
        h = holder.get("harness")
        try:
            if h is not None:
                h.close()
        finally:
            os._exit(3)

    threading.Thread(target=read_stdin, daemon=True).start()

    def on_question(request, cancelled: threading.Event):
        rid = str(request.request_id)
        q: queue.Queue = queue.Queue()
        pending[rid] = q
        out({"type": "question", "request_id": rid, "questions": request.questions})
        try:
            while not cancelled.is_set() and not stop.is_set():
                try:
                    msg = q.get(timeout=0.5)
                except queue.Empty:
                    continue
                if msg.get("cancelled"):
                    return {"cancelled": True}
                return {"answers": msg.get("answers") or []}
            return {"cancelled": True}
        finally:
            pending.pop(rid, None)

    env = dict(job.get("env") or {})
    harness = DeepSeekHarness(
        dsh_home=job["dsh_home"],
        cwd=job["cwd"],
        runtime_cwd=job.get("runtime_cwd") or None,
        provider=job.get("provider") or "deepseek-official",
        model=job["model"],
        reasoning_effort=job.get("reasoning_effort"),
        max_tokens=job.get("max_tokens"),
        profile="sdk",
        patches=tuple(job.get("patches") or ()),
        env=env,
        base_url=job["base_url"],
        api_key=job["api_key"],
        on_user_question=on_question,
        approval_requests=True,
        request_timeout_seconds=None,
    )
    holder["harness"] = harness
    allow = job.get("approval", "reject") == "allow"

    def approvals() -> None:
        # 需要人工批准的操作:任务模式在沙箱里一律放行,问答模式一律拒绝
        while not stop.is_set():
            try:
                req = harness.client.next_request()
            except BaseException:
                return
            if req.method == "approval/request":
                outcome = "allowed-once" if allow else "rejected"
                out({"type": "approval", "tool": req.payload.get("toolName"), "reason": req.payload.get("reason"), "outcome": outcome})
                try:
                    harness.client.respond(req.id, {"outcome": outcome})
                except BaseException:
                    return
            else:
                try:
                    harness.client.respond_error(req.id, -32601, f"unsupported request {req.method}")
                except BaseException:
                    return

    try:
        harness.start()
        threading.Thread(target=approvals, daemon=True).start()
        sid = job["session_id"]
        resumed = False
        prompt = job["prompt"]
        if job.get("resume"):
            try:
                session = harness.resume_session(sid, {"permission_mode": job["permission_mode"]} if job.get("permission_mode") else None)
                resumed = True
            except Exception as e:  # 会话文件丢了(例如沙箱被清理):开新会话,并把近期对话贴在前面
                out({"type": "note", "kind": "resume-failed", "message": str(e)[:300]})
                session = harness.start_session(sid)
                if job.get("fallback_context"):
                    prompt = job["fallback_context"] + "\n\n" + prompt
        else:
            session = harness.start_session(sid)
        out({"type": "ready", "resumed": resumed})

        def on_note(n) -> None:
            o = slim(n.method, n.payload)
            if o is not None:
                out(o)

        result = session.run(prompt, on_notification=on_note, time_zone=job.get("time_zone") or "Asia/Shanghai")
        out({"type": "result", "finish_reason": result.finish_reason, "final_response": result.final_response, "session_id": result.session_id})
        code = 0
    except BaseException as e:
        out({"type": "error", "message": f"{type(e).__name__}: {e}"[:2000], "trace": traceback.format_exc()[-3000:]})
        code = 1
    try:
        harness.close()
    except BaseException:
        pass
    return code


if __name__ == "__main__":
    os._exit(main())
