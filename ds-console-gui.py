#!/usr/bin/env python3
"""
DeepSeek API Console — 图形化桌面版
=====================================
本地代理截获 DeepSeek API 流量，实时统计 token、缓存命中、费用。
自带 GUI 面板 + Chart.js Web 仪表盘，打包为独立 exe。

用法:
  pip install aiohttp
  python ds-console-gui.py
"""

import argparse
import asyncio
import json
import os
import sys
import time
import threading
import webbrowser
from collections import defaultdict
from datetime import datetime

import aiohttp
from aiohttp import web

# ============================================================
# Config
# ============================================================

UPSTREAM = "https://api.deepseek.com"
PORT = 9876
HOST = "127.0.0.1"

PRICING = {
    "deepseek-chat":       {"input": 2.0, "cache_hit": 0.1, "output": 8.0},
    "deepseek-v4-pro":     {"input": 3.13, "cache_hit": 0.026, "output": 6.26},
    "deepseek-v4-flash":   {"input": 1.01, "cache_hit": 0.020, "output": 2.02},
    "deepseek-v3":         {"input": 2.0, "cache_hit": 0.1, "output": 8.0},
    "deepseek-r1":         {"input": 4.0, "cache_hit": 1.0, "output": 16.0},
}
FALLBACK_PRICE = {"input": 4.0, "cache_hit": 1.0, "output": 16.0}

# PyInstaller path
def _data_path(filename):
    if getattr(sys, 'frozen', False):
        return os.path.join(sys._MEIPASS, filename)
    return os.path.join(os.path.dirname(__file__), filename)

# ============================================================
# Session Store
# ============================================================

class SessionStore:
    def __init__(self):
        self.reset()

    def reset(self):
        self.total_prompt = 0
        self.total_completion = 0
        self.total_cache_hit = 0
        self.total_cache_miss = 0
        self.total_cost = 0.0
        self.total_saved = 0.0
        self.req_count = 0
        self.last_request = None
        self.requests: list[dict] = []
        self.model_stats: dict[str, dict] = {}

    def record(self, model: str, usage: dict, elapsed_ms: float):
        prompt = usage.get("prompt_tokens", 0) or usage.get("input_tokens", 0)
        completion = usage.get("completion_tokens", 0) or usage.get("output_tokens", 0)
        cache_hit = (usage.get("prompt_cache_hit_tokens", 0)
                     or usage.get("cache_read_input_tokens", 0)
                     or usage.get("prompt_tokens_details", {}).get("cached_tokens", 0)
                     or 0)
        cache_miss = usage.get("prompt_cache_miss_tokens")
        if cache_miss is None:
            cache_miss = prompt - cache_hit
        cache_miss = cache_miss or 0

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

        self.total_prompt += prompt
        self.total_completion += completion
        self.total_cache_hit += cache_hit
        self.total_cache_miss += cache_miss
        self.total_cost += total
        self.total_saved += saved
        self.req_count += 1

        self.last_request = {
            "model": model or "unknown",
            "prompt": prompt, "completion": completion,
            "cache_hit": cache_hit, "cache_miss": cache_miss,
            "cache_rate": round(cache_hit / (prompt or 1) * 100, 1),
            "cost": round(total, 6), "saved": round(saved, 6),
            "elapsed_ms": round(elapsed_ms),
            "time": datetime.now().strftime("%H:%M:%S"),
        }

        m_key = model or "unknown"
        if m_key not in self.model_stats:
            self.model_stats[m_key] = {"cost": 0, "requests": 0}
        self.model_stats[m_key]["cost"] += total
        self.model_stats[m_key]["requests"] += 1

        self.requests.append(self.last_request)

    def get_meta(self):
        total_input = self.total_cache_hit + self.total_cache_miss
        return {
            "req_count": self.req_count,
            "total_prompt": self.total_prompt,
            "total_completion": self.total_completion,
            "total_cache_hit": self.total_cache_hit,
            "total_cache_miss": self.total_cache_miss,
            "cache_rate": round(self.total_cache_hit / (total_input or 1) * 100, 1),
            "total_cost": self.total_cost,
            "total_saved": self.total_saved,
            "last_request": self.last_request,
            "models": self.model_stats,
            "recent": list(reversed(self.requests[-20:])),
        }


store = SessionStore()

# ============================================================
# Proxy (same logic as server.py, but runs in a thread)
# ============================================================

def parse_stream_usage(text: str) -> dict | None:
    usage = {}
    for line in text.split("\n"):
        line = line.strip()
        if not line.startswith("data:"):
            continue
        ds = line[5:].strip()
        if not ds or ds == "[DONE]":
            continue
        try:
            chunk = json.loads(ds)
            for src in [chunk.get("usage"), chunk.get("message", {}).get("usage")]:
                if src and isinstance(src, dict):
                    for k, v in src.items():
                        if isinstance(v, (int, float)):
                            usage[k] = max(usage.get(k, 0), v)
                        elif isinstance(v, dict):
                            usage.setdefault(k, {}).update(v)
            if chunk.get("choices"):
                u = chunk["choices"][0].get("usage")
                if u and isinstance(u, dict):
                    for k, v in u.items():
                        if isinstance(v, (int, float)):
                            usage[k] = max(usage.get(k, 0), v)
        except (json.JSONDecodeError, KeyError):
            continue
    return usage if usage else None


async def proxy_handler(request: web.Request):
    path = request.match_info.get("tail", "")
    upstream_url = f"{UPSTREAM}/{path}"
    if request.query_string:
        upstream_url += f"?{request.query_string}"

    body = await request.read()
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in ("host", "transfer-encoding", "accept-encoding")}
    headers["accept-encoding"] = "identity"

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
                    return await _handle_stream(request, upstream_resp, body, start)
                else:
                    return await _handle_nonstream(request, upstream_resp, body, start)
    except aiohttp.ClientError as e:
        return web.json_response({"error": str(e)}, status=502)


async def _handle_stream(request, upstream_resp, req_body, start):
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
    if usage:
        model = _extract_model(req_body)
        elapsed = (time.time() - start) * 1000
        store.record(model, usage, elapsed)
    return resp


async def _handle_nonstream(request, upstream_resp, req_body, start):
    data = await upstream_resp.read()
    resp_headers = {k: v for k, v in upstream_resp.headers.items()
                    if k.lower() not in ("transfer-encoding",)}
    try:
        body = json.loads(data)
        usage = body.get("usage")
        model = _extract_model(req_body) or body.get("model", "unknown")
        if usage:
            store.record(model, usage, (time.time() - start) * 1000)
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass
    return web.Response(status=upstream_resp.status, body=data, headers=resp_headers)


def _extract_model(body: bytes) -> str:
    if not body:
        return "unknown"
    try:
        return json.loads(body).get("model", "unknown")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return "unknown"


async def route_dashboard(request: web.Request):
    return web.FileResponse(_data_path("dashboard.html"))


async def route_api_stats(request: web.Request):
    return web.json_response(store.get_meta())


async def route_api_reset(request: web.Request):
    store.reset()
    return web.json_response({"ok": True})


# ============================================================
# Server runner
# ============================================================

_server_task = None
_server_runner = None

async def _run_server():
    global _server_runner
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", proxy_handler)
    app.router.add_get("/dashboard", route_dashboard)
    app.router.add_static("/static", os.path.dirname(__file__))
    app.router.add_get("/api/stats", route_api_stats)
    app.router.add_post("/api/reset", route_api_reset)

    _server_runner = web.AppRunner(app)
    await _server_runner.setup()
    site = web.TCPSite(_server_runner, HOST, PORT)
    await site.start()

    # Keep running
    while True:
        await asyncio.sleep(3600)


def start_server():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(_run_server())


def stop_server():
    global _server_runner
    if _server_runner:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(_server_runner.cleanup())
        loop.close()


# ============================================================
# GUI (Tkinter)
# ============================================================

import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext


def fmt(n):
    if n is None or n == 0:
        return "0"
    n = int(n)
    if n >= 1e8:
        return f"{n/1e8:.1f}亿"
    if n >= 1e4:
        return f"{n/1e4:.1f}万"
    return f"{n:,}"


def fmt_cost(n):
    n = float(n or 0)
    if n >= 1:
        return f"¥{n:.2f}"
    return f"¥{n:.4f}"


class DSConsoleGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("DeepSeek API Console")
        self.root.geometry("640x560")
        self.root.minsize(540, 440)
        self.root.configure(bg="#1a1a2e")

        # Style
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TFrame", background="#1a1a2e")
        style.configure("TLabel", background="#1a1a2e", foreground="#e0e0f0", font=("Microsoft YaHei UI", 10))
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 16, "bold"), foreground="#7c9eff")
        style.configure("Stat.TLabel", font=("Microsoft YaHei UI", 14, "bold"), foreground="#e0e0f0")
        style.configure("Green.TLabel", foreground="#4ade80")
        style.configure("Red.TLabel", foreground="#f87171")
        style.configure("Yellow.TLabel", foreground="#facc15")
        style.configure("Purple.TLabel", foreground="#c084fc")
        style.configure("Muted.TLabel", foreground="#8888aa", font=("Microsoft YaHei UI", 9))
        style.configure("TButton", font=("Microsoft YaHei UI", 10))
        style.configure("TEntry", font=("Microsoft YaHei UI", 10))
        style.configure("TLabelframe", background="#1a1a2e", foreground="#e0e0f0")
        style.configure("TLabelframe.Label", background="#1a1a2e", foreground="#e0e0f0", font=("Microsoft YaHei UI", 10, "bold"))

        self.server_thread = None
        self.is_running = False
        self._poll_timer = None

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._auto_start)

    def _build_ui(self):
        # Title
        ttk.Label(self.root, text="DeepSeek API Console", style="Title.TLabel").pack(pady=(16, 4))
        ttk.Label(self.root, text="本地代理 + 实时统计 + 缓存命中监控", style="Muted.TLabel").pack(pady=(0, 16))

        # Control bar
        ctrl = ttk.Frame(self.root)
        ctrl.pack(fill=tk.X, padx=16, pady=(0, 8))

        self.btn_start = ttk.Button(ctrl, text="▶ 启动代理", command=self._toggle_server)
        self.btn_start.pack(side=tk.LEFT, padx=(0, 8))

        self.status_label = ttk.Label(ctrl, text="● 已停止", foreground="#f87171", font=("Microsoft YaHei UI", 10))
        self.status_label.pack(side=tk.LEFT, padx=8)

        ttk.Label(ctrl, text="端口:").pack(side=tk.LEFT, padx=(16, 4))
        self.port_var = tk.StringVar(value=str(PORT))
        self.port_entry = ttk.Entry(ctrl, textvariable=self.port_var, width=6)
        self.port_entry.pack(side=tk.LEFT)

        ttk.Button(ctrl, text="打开仪表盘", command=lambda: webbrowser.open(f"http://{HOST}:{self.port_var.get()}/dashboard")).pack(side=tk.RIGHT, padx=(0, 4))
        ttk.Button(ctrl, text="重置统计", command=self._reset_stats).pack(side=tk.RIGHT, padx=4)

        addr_label = ttk.Label(self.root, text=f"代理地址: http://{HOST}:{PORT}   仪表盘: http://{HOST}:{PORT}/dashboard", style="Muted.TLabel")
        addr_label.pack(pady=(0, 8))

        # Stats Frame
        stats_frame = ttk.LabelFrame(self.root, text="实时统计", padding=12)
        stats_frame.pack(fill=tk.X, padx=16, pady=(0, 8))

        grid = ttk.Frame(stats_frame)
        grid.pack(fill=tk.X)

        def stat_row(parent, label, row, col, style="Stat.TLabel"):
            ttk.Label(parent, text=label, style="Muted.TLabel").grid(row=row, column=col*2, sticky="w", padx=(0, 16), pady=4)
            val = ttk.Label(parent, text="0", style=style)
            val.grid(row=row, column=col*2+1, sticky="e", pady=4)
            return val

        self.lbl_prompt = stat_row(grid, "输入 Tokens", 0, 0)
        self.lbl_completion = stat_row(grid, "输出 Tokens", 0, 1, "Purple.TLabel")
        self.lbl_cache_hit = stat_row(grid, "缓存命中", 1, 0, "Green.TLabel")
        self.lbl_cache_miss = stat_row(grid, "缓存未命中", 1, 1, "Red.TLabel")
        self.lbl_cost = stat_row(grid, "累计费用", 2, 0, "Yellow.TLabel")
        self.lbl_saved = stat_row(grid, "已节省", 2, 1, "Green.TLabel")

        for i in range(3):
            grid.grid_rowconfigure(i, weight=1)
        for i in range(4):
            grid.grid_columnconfigure(i, weight=1)

        # Last request frame
        last_frame = ttk.LabelFrame(self.root, text="最近一次请求", padding=12)
        last_frame.pack(fill=tk.X, padx=16, pady=(0, 8))

        lgrid = ttk.Frame(last_frame)
        lgrid.pack(fill=tk.X)
        self.lbl_last_model = ttk.Label(lgrid, text="等待请求...", style="Muted.TLabel")
        self.lbl_last_model.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.lbl_last_detail = ttk.Label(lgrid, text="", style="Muted.TLabel")
        self.lbl_last_detail.grid(row=1, column=0, columnspan=2, sticky="w")

        # Request count
        self.count_label = ttk.Label(self.root, text="请求数: 0", style="Muted.TLabel")
        self.count_label.pack(pady=(0, 8))

        # Progress bar for cache efficiency
        self.progress_frame = ttk.Frame(self.root)
        self.progress_frame.pack(fill=tk.X, padx=16, pady=(0, 4))
        ttk.Label(self.progress_frame, text="缓存效率: 0%", style="Muted.TLabel").pack(side=tk.LEFT)
        self.eff_label = ttk.Label(self.progress_frame, text="", font=("Microsoft YaHei UI", 10, "bold"))
        self.eff_label.pack(side=tk.RIGHT)

        self.canvas = tk.Canvas(self.root, height=10, bg="#1a1a2e", highlightthickness=0)
        self.canvas.pack(fill=tk.X, padx=16)

    def _auto_start(self):
        self._toggle_server()

    def _toggle_server(self):
        if self.is_running:
            self.btn_start.config(text="▶ 启动代理", state="disabled")
            self.status_label.config(text="● 停止中...", foreground="#facc15")
            self.root.update()
            stop_server()
            if self.server_thread and self.server_thread.is_alive():
                self.server_thread.join(timeout=3)
            self.is_running = False
            if self._poll_timer:
                self.root.after_cancel(self._poll_timer)
            self.status_label.config(text="● 已停止", foreground="#f87171")
            self.btn_start.config(text="▶ 启动代理", state="normal")
        else:
            global PORT
            try:
                new_port = int(self.port_var.get())
                if new_port != PORT:
                    PORT = new_port
            except ValueError:
                pass
            self.btn_start.config(text="停止", state="disabled")
            self.status_label.config(text="● 启动中...", foreground="#facc15")
            self.root.update()
            self.server_thread = threading.Thread(target=start_server, daemon=True)
            self.server_thread.start()
            self.is_running = True
            self.root.after(500, self._check_running)

    def _check_running(self):
        if self.is_running:
            self.status_label.config(text="● 运行中", foreground="#4ade80")
            self.btn_start.config(text="■ 停止代理", state="normal")
            self._poll()

    def _poll(self):
        if not self.is_running:
            return
        try:
            import urllib.request
            data = json.loads(urllib.request.urlopen(f"http://{HOST}:{PORT}/api/stats", timeout=2).read())
            self._update_stats(data)
        except Exception:
            pass
        self._poll_timer = self.root.after(2000, self._poll)

    def _update_stats(self, data):
        self.lbl_prompt.config(text=fmt(data.get("total_prompt")))
        self.lbl_completion.config(text=fmt(data.get("total_completion")))
        self.lbl_cache_hit.config(text=fmt(data.get("total_cache_hit")))
        self.lbl_cache_miss.config(text=fmt(data.get("total_cache_miss")))
        self.lbl_cost.config(text=fmt_cost(data.get("total_cost")))
        self.lbl_saved.config(text=fmt_cost(data.get("total_saved")))
        self.count_label.config(text=f"请求数: {data.get('req_count', 0)}")

        lr = data.get("last_request")
        if lr:
            rate = lr.get("cache_rate", 0)
            color = "#4ade80" if rate >= 70 else "#facc15" if rate >= 30 else "#f87171"
            self.lbl_last_model.config(
                text=f"模型: {lr['model']} | 输入:{fmt(lr['prompt'])} | 输出:{fmt(lr['completion'])} | 耗时:{lr['elapsed_ms']}ms",
                foreground="#e0e0f0")
            self.lbl_last_detail.config(
                text=f"缓存命中: {fmt(lr['cache_hit'])} ({rate}%) | 费用: {fmt_cost(lr['cost'])} | 节省: {fmt_cost(lr['saved'])}",
                foreground=color)

        rate = data.get("cache_rate", 0)
        color = "#4ade80" if rate >= 70 else "#facc15" if rate >= 30 else "#f87171"
        label = "优秀" if rate >= 70 else "良好" if rate >= 40 else "一般" if rate >= 15 else "较低"
        self.eff_label.config(text=f"{label} {rate}%", foreground=color)

        w = self.canvas.winfo_width()
        self.canvas.delete("all")
        if w > 10:
            bar_w = max(0, int(w * rate / 100))
            self.canvas.create_rectangle(0, 0, bar_w, 10, fill=color, outline="")

    def _reset_stats(self):
        try:
            import urllib.request
            urllib.request.urlopen(f"http://{HOST}:{PORT}/api/reset", data=b"", timeout=2)
        except Exception:
            pass

    def _on_close(self):
        if self.is_running:
            if messagebox.askokcancel("退出", "代理正在运行，退出后将停止。确定退出吗？"):
                stop_server()
                self.root.destroy()
        else:
            self.root.destroy()


# ============================================================
# Main
# ============================================================

def main():
    global PORT, HOST, UPSTREAM

    parser = argparse.ArgumentParser(description="DeepSeek API Console GUI")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--host", type=str, default=HOST)
    parser.add_argument("--upstream", type=str, default=UPSTREAM)
    parser.add_argument("--no-gui", action="store_true", help="仅启动代理，不显示 GUI")
    args = parser.parse_args()

    PORT = args.port
    HOST = args.host
    UPSTREAM = args.upstream

    if args.no_gui:
        import asyncio as _asyncio
        _asyncio.run(_run_server())
        return

    gui = DSConsoleGUI()
    gui.root.mainloop()


if __name__ == "__main__":
    main()