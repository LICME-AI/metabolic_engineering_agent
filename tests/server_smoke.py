"""Exercise a running server without external model calls or deleting test data."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import time
import traceback
import uuid

from dotenv import dotenv_values
import httpx


def require(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def json_response(response: httpx.Response) -> object:
    response.raise_for_status()
    return response.json()


def agent_probe(client: httpx.Client, mode: str, kb_mode: str) -> dict:
    conv = json_response(client.post("/api/conversations", json={
        "title": f"[smoke] {mode} {uuid.uuid4().hex[:8]}", "mode": mode, "kb_mode": kb_mode,
    }))
    message = json_response(client.post(f"/api/conversations/{conv['id']}/messages", json={
        "content": "请查知识库中酵母脂肪酸生产的相关原文。" if kb_mode != "none" else "你好，请简短介绍你能做什么。",
    }))
    run_id = message["run_id"]
    deadline = time.monotonic() + 210
    while time.monotonic() < deadline:
        trace = json_response(client.get(f"/api/runs/{run_id}/trace"))
        state = trace["run"]["status"]
        if state not in ("queued", "running", "waiting_user"):
            require(state == "completed", f"{mode} failed: {state}: {trace['run'].get('error')}")
            break
        time.sleep(0.5)
    else:
        client.post(f"/api/runs/{run_id}/stop").raise_for_status()
        raise TimeoutError(f"{mode} run exceeded smoke-test deadline")
    detail = json_response(client.get(f"/api/conversations/{conv['id']}"))
    assistant = [m for m in detail["messages"] if m["role"] == "assistant"][-1]
    require(assistant["content"], f"{mode} returned an empty response")
    if kb_mode != "none":
        require(assistant.get("citations"), "Knowledge answer has no resolved citations")
        require(re.search(r"\[E\d+\]", assistant["content"]), "Knowledge answer lacks evidence tags")
    return {"run_id": run_id, "status": state, "citations": len(assistant.get("citations", [])),
            "events": len(trace["events"])}


def exercise(config: Path, report: dict) -> None:
    values = dotenv_values(config)
    base = values["PUBLIC_BASE_URL"].rstrip("/")
    account_path = Path(values["DATA_DIR"]) / "server" / "admin-credentials.json"
    account = json.loads(account_path.read_text(encoding="utf-8"))
    with httpx.Client(base_url=base, timeout=30, trust_env=False) as client:
        health = json_response(client.get("/api/health"))
        require(health["ok"] and health["mock"], "This test requires an explicitly enabled mock model")
        report["health"] = health
        page = client.get("/")
        page.raise_for_status()
        require("text/html" in page.headers.get("content-type", ""), "Homepage is not HTML")
        assets = re.findall(r'(?:src|href)="(/assets/[^\"]+)"', page.text)
        require(assets, "Homepage has no static assets")
        for asset in assets:
            response = client.get(asset)
            response.raise_for_status()
            require(response.content, f"Empty asset: {asset}")
        report["homepage_assets"] = len(assets)
        require(client.get("/api/kb/overview").status_code == 401, "Knowledge API accepted anonymous access")
        require(client.get("/api/conversations").status_code == 401, "Chat API accepted anonymous access")
        report["anonymous_access"] = "rejected"
        auth = json_response(client.post("/api/auth/login", json=account))
        require(auth["user"]["is_admin"], "Bootstrap account is not an administrator")
        report["admin_login"] = "passed"
        overview = json_response(client.get("/api/kb/overview"))
        counts = overview["counts"]
        manifest = json.loads((Path(values["KB_PACKAGE_DIR"]) / "COUNTS.json").read_text())
        for field, expected in [("papers", "papers"), ("records", "published_records"), ("chunks", "chunks")]:
            require(counts[field] == manifest[expected], f"Knowledge count mismatch: {field}")
        report["knowledge_counts"] = counts
        hits = json_response(client.get("/api/kb/search", params={"q": "fatty acid production yeast", "top_k": 3}))
        require(hits["hits"], "Knowledge search returned no results")
        report["search_hits"] = len(hits["hits"])
        payload = b"Server smoke test material; no private user content.\n"
        uploaded = json_response(client.post("/api/files", files={
            "file": (f"smoke-{uuid.uuid4().hex[:8]}.txt", payload, "text/plain"),
        }))
        download = client.get(f"/api/files/{uploaded['id']}/download")
        download.raise_for_status()
        require(download.content == payload, "Uploaded and downloaded bytes differ")
        report["file_roundtrip"] = "passed"
        report["qa_mock"] = agent_probe(client, "qa", "hybrid")
        report["task_mock"] = agent_probe(client, "task", "none")
        report["real_model"] = "not tested: credentials and spending authorization required"
        report["agent_generated_files"] = "not tested: original mock model does not generate files"


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=root / "configs" / "server.env")
    parser.add_argument("--output", type=Path, default=root / "outputs" / "server" / "smoke.json")
    args = parser.parse_args()
    report = {"passed": False}
    try:
        exercise(args.config, report)
        report["passed"] = True
    except Exception:
        report["error"] = traceback.format_exc()
        print(report["error"])
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
