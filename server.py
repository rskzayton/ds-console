#!/usr/bin/env python3
"""
DeepSeek API Console — 实时监控代理 + 可视化仪表盘
=====================================================
拦截 DeepSeek API 请求和响应，实时统计 token 用量、缓存命中、费用，
通过 Chart.js 仪表盘可视化展示。

用法:
  pip install aiohttp
  python server.py
  仪表盘: http://localhost:9876/dashboard
"""

import argparse
import asyncio
import json
import os
import sys
import time
import hashlib
from collections import defaultdict
from datetime import datetime, timedelta

import aiohttp
from aiohttp import web

# ============================================================
# Config
# ============================================================

UPSTREAM = "https://api.deepseek.com"
PORT = 9876
HOST = "127.0.0.1"

# PyInstaller 打包后 data 文件路径
def _data_path(filename):
    if getattr(sys, 'frozen', False):
        return os.path.join(sys._MEIPASS, filename)
    return os.path.join(os.path.dirname(__file__), filename)

# 人民币定价 (¥ / 百万 tokens)
PRICING = {
    "deepseek-chat":       {"input": 2.0, "cache_hit": 0.1, "output": 8.0},
    "deepseek-reasoner":   {"input": 4.0, "cache_hit": 1.0, "output": 16.0},
    "deepseek-v3":         {"input": 2.0, "cache_hit": 0.1, "output": 8.0},
    "deepseek-v4-pro":     {"input": 3.13, "cache_hit": 0.026, "output": 6.26},
    "deepseek-v4-flash":   {"input": 1.01, "cache_hit": 0.020, "output": 2.02},
}
FALLBACK_PRICE = {"input": 4.0, "cache_hit": 1.0, "output": 16.0}

# ============================================================
# Session Store
# ============================================================

class SessionStore:
    def __init__(self):
        self.requests: list[dict] = []
        self.total_prompt = 0
        self.total_completion = 0
        self.total_cache_hit = 0
        self.total_cache_miss = 0
        self.total_cost = 0.0
        self.total_saved = 0.0
        self.req_count = 0
        self.sessions: dict[str, dict] = {}  # by chat_id or model

    def record(self, model: str, usage: dict, elapsed_ms: float):
        prompt = usage.get("prompt_tokens", 0) or usage.get("input_tokens", 0)
        completion = usage.get("completion_tokens", 0) or usage.get("output_tokens", 0)

        # 缓存字段
        cache_hit = (usage.get("prompt_cache_hit_tokens", 0)
                     or usage.get("cache_read_input_tokens", 0)
                     or usage.get("prompt_tokens_details", {}).get("cached_tokens", 0)
                     or 0)
        cache_miss = usage.get("prompt_cache_miss_tokens")
        if cache_miss is None:
            cache_miss = prompt - cache_hit
        cache_miss = cache_miss or 0

        # 定价
        price = FALLBACK_PRICE
        for key, p in PRICING.items():
            if key in (model or "").lower():
                price = p
                break

        input_cost = (prompt - cache_hit) / 1_000_000 * price["input"]
        cache_cost = cache_hit / 1_000_000 * price["cache_hit"]
        output_cost = completion / 1_000_000 * price["output"]
        total = input_cost + cache_cost + output_cost
        saved = cache_hit / 1_000_000 * (price["input"] - price["cache_hit"])

        now = time.time()
        entry = {
            "id": self.req_count + 1,
            "time": datetime.now().isoformat(),
            "model": model or "unknown",
            "prompt": prompt,
            "completion": completion,
            "total": prompt + completion,
            "cache_hit": cache_hit,
            "cache_miss": cache_miss,
            "cache_rate": round(cache_hit / (prompt or 1) * 100, 1),
            "cost": round(total, 6),
            "saved": round(saved, 6),
            "elapsed_ms": round(elapsed_ms),
            "timestamp": now,
        }
        self.requests.append(entry)
        self.total_prompt += prompt
        self.total_completion += completion
        self.total_cache_hit += cache_hit
        self.total_cache_miss += cache_miss
        self.total_cost += total
        self.total_saved += saved
        self.req_count += 1

        # 按模型分组
        m_key = model or "unknown"
        if m_key not in self.sessions:
            self.sessions[m_key] = {"requests": 0, "total_prompt": 0, "total_completion": 0,
                                     "total_cost": 0, "total_cache_hit": 0, "total_cache_miss": 0}
        s = self.sessions[m_key]
        s["requests"] += 1
        s["total_prompt"] += prompt
        s["total_completion"] += completion
        s["total_cost"] += total
        s["total_cache_hit"] += cache_hit
        s["total_cache_miss"] += cache_miss

        return entry

    def get_summary(self):
        total_input = self.total_cache_hit + self.total_cache_miss
        return {
            "req_count": self.req_count,
            "total_prompt": self.total_prompt,
            "total_completion": self.total_completion,
            "total_cache_hit": self.total_cache_hit,
            "total_cache_miss": self.total_cache_miss,
            "cache_rate": round(self.total_cache_hit / (total_input or 1) * 100, 1),
            "total_cost": round(self.total_cost, 4),
            "total_saved": round(self.total_saved, 4),
            "models": {k: {kk: vv for kk, vv in v.items() if kk != "requests"}
                      for k, v in self.sessions.items()},
            "recent": [self._serialize(r) for r in self.requests[-50:]],
            "hourly": self._hourly_totals(),
        }

    def _hourly_totals(self):
        now = time.time()
        hours = defaultdict(lambda: {"prompt": 0, "completion": 0, "cost": 0, "cache_hit": 0})
        for r in self.requests:
            age_h = (now - r["timestamp"]) / 3600
            if age_h > 24:
                continue
            slot = f"{int(age_h)}h前"
            hours[slot]["prompt"] += r["prompt"]
            hours[slot]["completion"] += r["completion"]
            hours[slot]["cost"] += r["cost"]
            hours[slot]["cache_hit"] += r["cache_hit"]
        return dict(hours)

    @staticmethod
    def _serialize(r):
        return {k: v for k, v in r.items() if k != "timestamp"}

    def reset(self):
        self.__init__()


store = SessionStore()

# ============================================================
# SSE Clients
# ============================================================

sse_clients: list[web.StreamResponse] = []

async def broadcast():
    data = json.dumps(store.get_summary(), ensure_ascii=False)
    msg = f"data: {data}\n\n"
    dead = []
    for c in sse_clients:
        try:
            await c.write(msg.encode())
        except Exception:
            dead.append(c)
    for d in dead:
        sse_clients.remove(d)


# ============================================================
# Proxy Handler
# ============================================================

async def proxy_handler(request: web.Request):
    path = request.match_info.get("tail", "")
    upstream_url = f"{UPSTREAM}/{path}"
    if request.query_string:
        upstream_url += f"?{request.query_string}"

    body = await request.read()
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in ("host", "transfer-encoding", "accept-encoding")}
    headers["accept-encoding"] = "identity"  # 禁止压缩，便于解析

    start = time.time()
    try:
        async with aiohttp.ClientSession() as client:
            async with client.request(
                    method=request.method, url=upstream_url,
                    headers=headers, data=body,
                    timeout=aiohttp.ClientTimeout(total=300),
            ) as upstream_resp:
                ct = upstream_resp.headers.get("content-type", "")
                is_stream = "event-stream" in ct or "stream" in ct

                if is_stream:
                    return await handle_stream(request, upstream_resp, body, start)
                else:
                    return await handle_nonstream(request, upstream_resp, body, start)
    except aiohttp.ClientError as e:
        return web.json_response({"error": str(e)}, status=502)


async def handle_stream(request, upstream_resp, req_body, start):
    resp = web.StreamResponse(
        status=upstream_resp.status,
        headers={k: v for k, v in upstream_resp.headers.items()
                 if k.lower() not in ("transfer-encoding", "content-length")},
    )
    await resp.prepare(request)

    raw = b""
    try:
        async for chunk in upstream_resp.content.iter_any():
            raw += chunk
            await resp.write(chunk)
    except Exception:
        pass
    finally:
        await resp.write_eof()

    usage = parse_stream_usage(raw.decode("utf-8", errors="replace"))
    model = extract_model(req_body)
    if usage:
        elapsed = (time.time() - start) * 1000
        store.record(model, usage, elapsed)
        await broadcast()
    return resp


async def handle_nonstream(request, upstream_resp, req_body, start):
    data = await upstream_resp.read()
    resp_headers = {k: v for k, v in upstream_resp.headers.items()
                    if k.lower() not in ("transfer-encoding",)}
    try:
        body = json.loads(data)
        usage = body.get("usage")
        model = extract_model(req_body) or body.get("model")
        if usage:
            elapsed = (time.time() - start) * 1000
            store.record(model, usage, elapsed)
            await broadcast()
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass

    return web.Response(status=upstream_resp.status, body=data, headers=resp_headers)


# ============================================================
# Parsers
# ============================================================

def parse_stream_usage(text: str) -> dict | None:
    """从 SSE 流中提取 usage，逐行合并覆盖"""
    usage = {}
    for line in text.split("\n"):
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if not data_str or data_str == "[DONE]":
            continue
        try:
            chunk = json.loads(data_str)
            merge_usage(usage, chunk.get("usage"))
            merge_usage(usage, chunk.get("message", {}).get("usage"))
            if chunk.get("choices"):
                merge_usage(usage, chunk["choices"][0].get("usage"))
        except (json.JSONDecodeError, KeyError):
            continue
    return usage if usage else None


def merge_usage(target: dict, source):
    if not source or not isinstance(source, dict):
        return
    for k, v in source.items():
        if isinstance(v, (int, float)):
            if isinstance(target.get(k), (int, float)):
                target[k] = max(target[k], v)  # 取最大值（SSE 最后 chunk 通常最大）
            else:
                target[k] = v
        elif isinstance(v, dict):
            if k not in target:
                target[k] = {}
            merge_usage(target[k], v)


def extract_model(body: bytes) -> str:
    if not body:
        return "unknown"
    try:
        data = json.loads(body)
        return data.get("model", "unknown")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return "unknown"


# ============================================================
# Routes
# ============================================================

async def route_dashboard(request: web.Request):
    return web.FileResponse(_data_path("dashboard.html"))


async def route_sse(request: web.Request):
    resp = web.StreamResponse(status=200, headers={
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
    })
    await resp.prepare(request)
    sse_clients.append(resp)
    await resp.write(f"data: {json.dumps(store.get_summary(), ensure_ascii=False)}\n\n".encode())
    try:
        while True:
            await asyncio.sleep(30)
            await resp.write(": keepalive\n\n".encode())
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    finally:
        if resp in sse_clients:
            sse_clients.remove(resp)
    return resp


async def route_api_stats(request: web.Request):
    return web.json_response(store.get_summary())


async def route_api_reset(request: web.Request):
    store.reset()
    await broadcast()
    return web.json_response({"ok": True})


async def route_index(request: web.Request):
    return web.Response(text="""
<!DOCTYPE html><html><head><meta charset='utf-8'><title>DS Console</title>
<style>body{font-family:system-ui;background:#0f0f1a;color:#ddd;text-align:center;padding-top:80px}
h1{font-size:28px;margin-bottom:8px}a{color:#7c9eff;text-decoration:none;padding:8px 16px;border:1px solid #333;border-radius:6px;margin:0 6px}
a:hover{background:#1a1a2e}.links{margin-top:32px}</style></head><body>
<h1>DeepSeek API Console</h1><p>代理运行中</p>
<div class='links'>
<a href='/dashboard'>实时仪表盘</a> <a href='/api/stats'>JSON API</a>
</div>
<p style='margin-top:32px;color:#666'>将 DeepSeek API Base URL 改为 http://localhost:9876</p>
</body></html>
""", content_type="text/html")


# ============================================================
# Main
# ============================================================

def main():
    global UPSTREAM, PORT, HOST

    parser = argparse.ArgumentParser(description="DeepSeek API Console")
    parser.add_argument("--port", type=int, default=PORT, help=f"端口 (默认 {PORT})")
    parser.add_argument("--host", type=str, default=HOST)
    parser.add_argument("--upstream", type=str, default=UPSTREAM, help="DeepSeek API 地址")
    args = parser.parse_args()

    UPSTREAM = args.upstream
    PORT = args.port
    HOST = args.host

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", proxy_handler)
    app.router.add_get("/dashboard", route_dashboard)
    app.router.add_get("/api/stats", route_api_stats)
    app.router.add_post("/api/reset", route_api_reset)
    app.router.add_get("/api/sse", route_sse)
    app.router.add_get("/", route_index)

    print(f"""
╔══════════════════════════════════════════════════╗
║        DeepSeek API Console v1.0                 ║
╠══════════════════════════════════════════════════╣
║  代理: http://{HOST}:{PORT}                       ║
║  仪表盘: http://{HOST}:{PORT}/dashboard            ║
║  JSON API: http://{HOST}:{PORT}/api/stats         ║
╠══════════════════════════════════════════════════╣
║  将 DeepSeek Base URL 设为:                       ║
║  http://{HOST}:{PORT}                             ║
╚══════════════════════════════════════════════════╝
""")

    web.run_app(app, host=HOST, port=PORT, print=lambda _: None)


if __name__ == "__main__":
    main()