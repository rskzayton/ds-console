#!/usr/bin/env python3
"""
DeepSeek Console — Real-time API Usage Monitor
═══════════════════════════════════════════════════

Runs a local API relay that forwards requests to DeepSeek,
captures token/cache usage from responses, and displays
a real-time TUI dashboard with charts and statistics.

Usage:
    python deepseek_console.py          # Run with TUI
    python deepseek_console.py --no-tui # Headless proxy only

Config:
    On first run, creates config.json with defaults.
    Edit config.json or use command-line flags.

Exit:
    Ctrl+C or 'q' in TUI mode.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Optional
import urllib.error as _urllib_error
import urllib.request as _urllib

# ── Optional TUI deps — gracefully fall back to headless mode ─────────────

try:
    from textual.app import App, ComposeResult
    from textual.containers import Container, Horizontal, Vertical
    from textual.widgets import Header, Footer, Static, DataTable, Label
    from textual.reactive import reactive
    from textual import work
    from textual.binding import Binding
    from textual.screen import ModalScreen
    from textual.widget import Widget
    import plotext as plt

    HAVE_TUI = True
except ImportError:
    HAVE_TUI = False

# ═══════════════════════════════════════════════════════════════════════════
#  Configuration
# ═══════════════════════════════════════════════════════════════════════════

def _app_dir() -> Path:
    """Return the directory containing the executable (or script)."""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    return Path(__file__).parent

CONFIG_PATH = _app_dir() / "config.json"

DEFAULT_CONFIG = {
    "listen_host": "127.0.0.1",
    "listen_port": 8080,
    "proxy_host": "api.deepseek.com",
    "proxy_protocol": "https",
    "history_size": 100,
    "save_interval": 30,  # seconds between data persistence writes
    "cost_model": "ds-v4-flash",
    "theme": "dark",
}

# Pricing (USD per 1M tokens)
PRICING = {
    "ds-v4-pro":   {"input": 0.55, "cache_hit": 0.14,   "output": 2.19},
    "ds-v4-flash": {"input": 0.14, "cache_hit": 0.0028, "output": 0.28},
    "ds-v3":       {"input": 0.27, "cache_hit": 0.07,   "output": 1.10},
}

PRICING_LABELS = {
    "ds-v4-pro":   "DeepSeek V4 Pro",
    "ds-v4-flash": "DeepSeek V4 Flash",
    "ds-v3":       "DeepSeek V3",
}


# ═══════════════════════════════════════════════════════════════════════════
#  Data Model
# ═══════════════════════════════════════════════════════════════════════════

@dataclass
class RequestRecord:
    timestamp: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_hit_tokens: int = 0
    cache_miss_tokens: int = 0
    cache_write_tokens: int = 0
    cost: float = 0.0
    model: str = ""
    status: str = "ok"
    elapsed_ms: int = 0


@dataclass
class SharedState:
    """Thread-safe shared state between proxy and TUI."""
    history: deque = field(default_factory=lambda: deque(maxlen=100))
    last_request: Optional[RequestRecord] = None
    total_prompt: int = 0
    total_completion: int = 0
    total_cache_hit: int = 0
    total_cache_miss: int = 0
    total_cache_write: int = 0
    total_requests: int = 0
    total_cost: float = 0.0
    start_time: float = field(default_factory=time.time)
    proxy_running: bool = False
    proxy_error: Optional[str] = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def add_request(self, rec: RequestRecord) -> None:
        with self._lock:
            self.history.append(rec)
            self.last_request = rec
            self.total_prompt += rec.prompt_tokens
            self.total_completion += rec.completion_tokens
            self.total_cache_hit += rec.cache_hit_tokens
            self.total_cache_miss += rec.cache_miss_tokens
            self.total_cache_write += rec.cache_write_tokens
            self.total_requests += 1
            self.total_cost += rec.cost

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "total_prompt": self.total_prompt,
                "total_completion": self.total_completion,
                "total_cache_hit": self.total_cache_hit,
                "total_cache_miss": self.total_cache_miss,
                "total_cache_write": self.total_cache_write,
                "total_requests": self.total_requests,
                "total_cost": self.total_cost,
                "proxy_running": self.proxy_running,
                "proxy_error": self.proxy_error,
                "uptime": time.time() - self.start_time,
                "last_request": asdict(self.last_request) if self.last_request else None,
                "history_len": len(self.history),
            }

    def reset(self) -> None:
        with self._lock:
            self.history.clear()
            self.last_request = None
            self.total_prompt = 0
            self.total_completion = 0
            self.total_cache_hit = 0
            self.total_cache_miss = 0
            self.total_cache_write = 0
            self.total_requests = 0
            self.total_cost = 0.0
            self.start_time = time.time()

    def get_history_slice(self, n: int = 30) -> list:
        with self._lock:
            return list(self.history)[-n:]


# ═══════════════════════════════════════════════════════════════════════════
#  Pricing Helpers
# ═══════════════════════════════════════════════════════════════════════════

def calc_cost(prompt: int, completion: int, cache_hit: int, cache_miss: int,
              model: str) -> float:
    prices = PRICING.get(model, PRICING["ds-v4-flash"])
    # Cache-hit input tokens are billed at cache_hit rate
    # Cache-miss input tokens are billed at input rate
    input_cost_hit = cache_hit * prices["cache_hit"] / 1_000_000
    input_cost_miss = (prompt - cache_hit) * prices["input"] / 1_000_000
    # Ensure non-negative
    input_cost_miss = max(0.0, input_cost_miss)
    output_cost = completion * prices["output"] / 1_000_000
    return round(input_cost_hit + input_cost_miss + output_cost, 6)


def format_number(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n:,}"
    return str(n)


def format_cost(c: float) -> str:
    if c >= 1.0:
        return f"${c:.4f}"
    if c >= 0.01:
        return f"${c:.4f}"
    return f"${c:.6f}"


def format_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def format_duration(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    if h > 0:
        return f"{h}h{m:02d}m{s:02d}s"
    return f"{m:02d}m{s:02d}s"


# ═══════════════════════════════════════════════════════════════════════════
#  Persistence
# ═══════════════════════════════════════════════════════════════════════════

DATA_DIR = _app_dir() / "data"
STATS_FILE = DATA_DIR / "stats.json"
HISTORY_FILE = DATA_DIR / "history.jsonl"


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def load_stats() -> dict:
    ensure_data_dir()
    if STATS_FILE.exists():
        try:
            return json.loads(STATS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_stats(state: SharedState) -> None:
    ensure_data_dir()
    snap = state.snapshot()
    STATS_FILE.write_text(
        json.dumps(snap, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def append_history(rec: RequestRecord) -> None:
    ensure_data_dir()
    try:
        with open(HISTORY_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")
    except Exception:
        pass


def export_csv() -> str:
    """Return CSV string of all history."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "timestamp", "time", "prompt", "completion", "total",
        "cache_hit", "cache_miss", "cache_write", "cost", "model", "status",
    ])
    if HISTORY_FILE.exists():
        for line in HISTORY_FILE.read_text(encoding="utf-8").strip().split("\n"):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                writer.writerow([
                    rec["timestamp"],
                    format_time(rec["timestamp"]),
                    rec["prompt_tokens"],
                    rec["completion_tokens"],
                    rec["total_tokens"],
                    rec["cache_hit_tokens"],
                    rec["cache_miss_tokens"],
                    rec["cache_write_tokens"],
                    rec["cost"],
                    rec.get("model", ""),
                    rec.get("status", ""),
                ])
            except Exception:
                continue
    return output.getvalue()


# ═══════════════════════════════════════════════════════════════════════════
#  Proxy Server
# ═══════════════════════════════════════════════════════════════════════════

def _build_proxy_handler(state: SharedState, config: dict):
    """Factory: returns a BaseHTTPRequestHandler subclass bound to state & config."""

    class DeepSeekProxyHandler(BaseHTTPRequestHandler):
        # Silence default logging
        def log_message(self, format, *args):
            pass

        def _add_cors(self):
            """Add CORS headers so browser-based apps (Cherry Studio etc.) can fetch."""
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header("Access-Control-Expose-Headers", "*")

        def do_OPTIONS(self):
            """Handle CORS preflight."""
            self.send_response(204)
            self._add_cors()
            self.end_headers()

        def do_POST(self):
            """Handle POST /v1/chat/completions and similar endpoints."""
            if "/v1/" not in self.path and "/chat/completions" not in self.path:
                self.send_error(404, "Only /v1/* endpoints are proxied.")
                return

            start = time.monotonic()
            content_len = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_len) if content_len > 0 else b""

            # Build upstream URL
            upstream = f"{config['proxy_protocol']}://{config['proxy_host']}{self.path}"

            # Forward headers, removing proxy-specific ones
            headers = {}
            skip_headers = {"host", "connection", "proxy-connection",
                            "transfer-encoding", "keep-alive", "upgrade"}
            for k, v in self.headers.items():
                if k.lower() not in skip_headers:
                    headers[k] = v

            rec = RequestRecord(
                timestamp=time.time(),
                elapsed_ms=int((time.monotonic() - start) * 1000),
                status="error",
            )

            try:
                req = _urllib.Request(upstream, data=body,
                                      headers=headers, method="POST")
                try:
                    sock = _urllib.urlopen(req, timeout=60)
                    resp_status = sock.status
                    resp_headers = dict(sock.headers.items())
                except _urllib_error.HTTPError as e:
                    resp_status = e.code
                    resp_headers = dict(e.headers.items())
                    # For errors, read body directly
                    resp_body = e.read()
                    rec.status = f"err-{resp_status}"
                    # Push to shared state
                    state.add_request(rec)
                    append_history(rec)
                    self.send_response(resp_status)
                    self._add_cors()
                    for k, v in resp_headers.items():
                        if k.lower() not in {"transfer-encoding", "content-encoding"}:
                            self.send_header(k, v)
                    self.send_header("Content-Length", len(resp_body))
                    self.end_headers()
                    self.wfile.write(resp_body)
                    return

                rec.status = "ok" if resp_status == 200 else f"err-{resp_status}"

                # Send response headers to client first (before reading body chunks)
                self.send_response(resp_status)
                self._add_cors()
                for k, v in resp_headers.items():
                    if k.lower() not in {"transfer-encoding", "content-encoding"}:
                        self.send_header(k, v)
                self.end_headers()

                # Read and forward chunks to client (supports streaming/SSE)
                resp_chunks = []
                while True:
                    chunk = sock.read(8192)
                    if not chunk:
                        break
                    resp_chunks.append(chunk)
                    self.wfile.write(chunk)
                    self.wfile.flush()
                sock.close()
                resp_body = b"".join(resp_chunks)

                # Parse usage from full accumulated body (for non-stream) or last chunk (SSE)
                try:
                    # Try non-streaming JSON first
                    resp_json = json.loads(resp_body)
                    usage = resp_json.get("usage", {}) or {}
                    rec.prompt_tokens = usage.get("prompt_tokens", 0)
                    rec.completion_tokens = usage.get("completion_tokens", 0)
                    rec.total_tokens = usage.get("total_tokens", 0)
                    rec.cache_hit_tokens = usage.get("prompt_cache_hit_tokens", 0)
                    rec.cache_miss_tokens = usage.get("prompt_cache_miss_tokens", 0)
                    rec.cache_write_tokens = usage.get("prompt_cache_write_tokens", 0)
                    rec.model = resp_json.get("model", "")
                    rec.cost = calc_cost(
                        rec.prompt_tokens, rec.completion_tokens,
                        rec.cache_hit_tokens, rec.cache_miss_tokens,
                        config.get("cost_model", "ds-v4-flash"),
                    )
                except Exception:
                    # SSE streaming: find the last valid JSON chunk with usage
                    last_usage = None
                    for line in resp_body.decode("utf-8", errors="ignore").split("\n"):
                        if line.startswith("data: "):
                            try:
                                data = json.loads(line[6:])
                                if "usage" in data:
                                    last_usage = data
                            except Exception:
                                continue
                    if last_usage:
                        usage = last_usage.get("usage", {})
                        rec.prompt_tokens = usage.get("prompt_tokens", 0)
                        rec.completion_tokens = usage.get("completion_tokens", 0)
                        rec.total_tokens = usage.get("total_tokens", 0)
                        rec.cache_hit_tokens = usage.get("prompt_cache_hit_tokens", 0)
                        rec.cache_miss_tokens = usage.get("prompt_cache_miss_tokens", 0)
                        rec.cache_write_tokens = usage.get("prompt_cache_write_tokens", 0)
                        rec.model = last_usage.get("model", "")
                        if rec.prompt_tokens > 0 or rec.completion_tokens > 0:
                            rec.cost = calc_cost(
                                rec.prompt_tokens, rec.completion_tokens,
                                rec.cache_hit_tokens, rec.cache_miss_tokens,
                                config.get("cost_model", "ds-v4-flash"),
                            )

                # Push to shared state
                state.add_request(rec)
                append_history(rec)

            except Exception as e:
                state.proxy_error = str(e)
                if not rec.status.startswith("err-"):
                    rec.status = f"fail-{type(e).__name__}"
                state.add_request(rec)
                self.send_error(502, f"Upstream error: {e}")

        def do_GET(self):
            """Health check endpoint."""
            if self.path == "/health":
                self.send_response(200)
                self._add_cors()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                snap = state.snapshot()
                snap["config"] = {
                    "listen": f"{config['listen_host']}:{config['listen_port']}",
                    "upstream": f"{config['proxy_protocol']}://{config['proxy_host']}",
                }
                self.wfile.write(json.dumps(snap, indent=2).encode())
                return
            self.send_error(404)

    return DeepSeekProxyHandler


def run_proxy(state: SharedState, config: dict, ready_event: threading.Event = None):
    """Run the HTTP proxy server in a background thread."""
    handler = _build_proxy_handler(state, config)
    server = HTTPServer((config["listen_host"], config["listen_port"]), handler)
    state.proxy_running = True
    state.proxy_error = None
    if ready_event:
        ready_event.set()
    try:
        server.serve_forever()
    except Exception as e:
        state.proxy_running = False
        state.proxy_error = str(e)


# ═══════════════════════════════════════════════════════════════════════════
#  Chart Helpers (plotext-based)
# ═══════════════════════════════════════════════════════════════════════════

def render_trend_chart(history: list, width: int = 50, height: int = 12) -> str:
    """Render a stacked line chart of prompt/completion tokens over last N requests."""
    if not history:
        return "[No data yet]"

    n = min(len(history), 30)
    slice = history[-n:]

    prompts = [r.prompt_tokens for r in slice]
    completions = [r.completion_tokens for r in slice]
    labels = [str(i + 1) for i in range(n)]

    plt.clear_figure()
    plt.plot(prompts, label="Prompt", color="cyan")
    plt.plot(completions, label="Completion", color="magenta")
    plt.title("Token Trend (last {})".format(n))
    plt.xlabel("Request #")
    plt.ylabel("Tokens")
    plt.ylim(0, max(max(prompts or [1]), max(completions or [1])) * 1.2 + 100)
    plt.ticks_color("white")
    plt.canvas_color("black")
    plt.axes_color("white")
    plt.xlabel_color("white")
    plt.ylabel_color("white")
    plt.title_color("white")
    plt.plot_size(width, height)
    return str(plt.build())


def render_cache_bar(history: list, width: int = 40, height: int = 10) -> str:
    """Render a grouped bar chart of cache hit vs miss vs write for last N requests."""
    if not history:
        return "[No data yet]"

    n = min(len(history), 20)
    slice = history[-n:]

    hits = [r.cache_hit_tokens for r in slice]
    misses = [r.cache_miss_tokens for r in slice]
    total = [max(h + m, 1) for h, m in zip(hits, misses)]
    hit_pct = [round(h / t * 100, 1) if t > 0 else 0 for h, t in zip(hits, total)]
    labels = [str(i + 1) for i in range(n)]

    plt.clear_figure()
    plt.bar(labels, hit_pct, color="green", label="Cache Hit %")
    plt.title("Cache Hit Rate (last {})".format(n))
    plt.xlabel("Request #")
    plt.ylabel("Hit %")
    plt.ylim(0, 105)
    plt.ticks_color("white")
    plt.canvas_color("black")
    plt.axes_color("white")
    plt.xlabel_color("white")
    plt.ylabel_color("white")
    plt.title_color("white")
    plt.plot_size(width, height)
    return str(plt.build())


def render_cache_pie(history: list, width: int = 30, height: int = 10) -> str:
    """Render a pie chart of total cache hit vs miss vs write."""
    total_hit = sum(r.cache_hit_tokens for r in history)
    total_miss = sum(r.cache_miss_tokens for r in history)
    total_write = sum(r.cache_write_tokens for r in history)
    total = total_hit + total_miss + total_write

    if total == 0:
        return "[No cache data]"

    labels = [f"Hit ({total_hit})", f"Miss ({total_miss})"]
    sizes = [total_hit, total_miss]
    colors = ["green", "red"]

    if total_write > 0:
        labels.append(f"Write ({total_write})")
        sizes.append(total_write)
        colors.append("yellow")

    plt.clear_figure()
    plt.pie(sizes, labels=labels, colors=colors)
    plt.title("Cache Breakdown")
    plt.plot_size(width, height)
    return str(plt.build())


# ═══════════════════════════════════════════════════════════════════════════
#  TUI — Main Dashboard App
# ═══════════════════════════════════════════════════════════════════════════

if HAVE_TUI:

    class StatsPanel(Static):
        """Panel showing last request and session totals."""
        last_rec: Optional[RequestRecord] = None
        snap: dict = {}

        def render(self) -> str:
            if not self.snap:
                return "Waiting for data..."

            last = self.snap.get("last_request")
            lines = []

            # ── Last Request ──
            lines.append("[bold cyan]╭─ Last Request ──────────────────────────╮[/]")
            if last:
                p = last["prompt_tokens"]
                c = last["completion_tokens"]
                t = last["total_tokens"]
                ch = last["cache_hit_tokens"]
                cm = last["cache_miss_tokens"]
                rate = f"{ch / max(ch + cm, 1) * 100:.1f}%" if (ch + cm) > 0 else "N/A"
                lines.append(f"│ Prompt: [bold]{format_number(p)}[/]  "
                             f"Completion: [bold]{format_number(c)}[/]  "
                             f"Total: [bold]{format_number(t)}[/]")
                lines.append(f"│ Cache Hit: [bold green]{format_number(ch)}[/]  "
                             f"Miss: [bold red]{format_number(cm)}[/]  "
                             f"Rate: [bold]{rate}[/]")
                lines.append(f"│ Cost: [bold yellow]{format_cost(last['cost'])}[/]  "
                             f"Model: {last.get('model', 'N/A')}  "
                             f"({last.get('elapsed_ms', 0)}ms)")
            else:
                lines.append("│ [dim]No requests yet[/]")
            lines.append("[bold cyan]╰──────────────────────────────────────────╯[/]")

            # ── Session Totals ──
            s = self.snap
            lines.append("")
            lines.append("[bold cyan]╭─ Session Totals ─────────────────────────╮[/]")
            lines.append(f"│ Requests: [bold]{s.get('total_requests', 0)}[/]  "
                         f"Total Prompt: [bold]{format_number(s.get('total_prompt', 0))}[/]")
            lines.append(f"│ Total Completion: [bold]{format_number(s.get('total_completion', 0))}[/]  "
                         f"Total Cache Hit: [bold green]{format_number(s.get('total_cache_hit', 0))}[/]")
            lines.append(f"│ Total Cache Miss: [bold red]{format_number(s.get('total_cache_miss', 0))}[/]  "
                         f"Total Cost: [bold yellow]{format_cost(s.get('total_cost', 0))}[/]")
            uptime = format_duration(s.get("uptime", 0))
            lines.append(f"│ Uptime: [bold]{uptime}[/]  "
                         f"History: {s.get('history_len', 0)} records")
            lines.append("[bold cyan]╰──────────────────────────────────────────╯[/]")

            return "\n".join(lines)


    class ChartPanel(Static):
        """Panel showing token trend and cache charts."""
        history: list = []

        def render(self) -> str:
            if not self.history:
                return "[dim]Waiting for data...[/]"

            lines = []
            # Line chart
            lines.append("[bold cyan]╭─ Token Trend (last 30) ──────────────────╮[/]")
            chart = render_trend_chart(self.history, width=55, height=10)
            for line in chart.split("\n"):
                lines.append(f"│{line}│")
            lines.append("[bold cyan]╰──────────────────────────────────────────╯[/]")

            lines.append("")
            lines.append("[bold cyan]╭─ Cache Hit Rate (last 20) ───────────────╮[/]")
            chart2 = render_cache_bar(self.history, width=55, height=8)
            for line in chart2.split("\n"):
                lines.append(f"│{line}│")
            lines.append("[bold cyan]╰──────────────────────────────────────────╯[/]")

            # Quick stats line
            total_hit = sum(r.cache_hit_tokens for r in self.history)
            total_miss = sum(r.cache_miss_tokens for r in self.history)
            total_all = total_hit + total_miss
            overall_rate = f"{total_hit / max(total_all, 1) * 100:.1f}%"
            lines.append(f"  Overall Cache Hit Rate: [bold green]{overall_rate}[/]  "
                         f"Total Cached: [bold]{format_number(total_hit)}[/]  "
                         f"Total Miss: [bold red]{format_number(total_miss)}[/]")

            return "\n".join(lines)


    class LogTable(Static):
        """Scrollable request log."""
        history: list = []

        def render(self) -> str:
            lines = []
            lines.append("[bold cyan]╭─ Request Log ───────────────────────────────────────────────────────────────╮[/]")

            if not self.history:
                lines.append("│ [dim]No requests yet[/]")
            else:
                # Header
                header = "│ [bold]Time    │ Prompt+Compl  │ Cache Hit/Miss │ Rate  │ Cost        │ Model[/]"
                lines.append(header)
                lines.append("│─────────┼──────────────┼────────────────┼───────┼─────────────┼────────[/]")

                # Body (last 15 entries, most recent first)
                for rec in reversed(self.history[-15:]):
                    t = format_time(rec.timestamp)
                    pc = f"{format_number(rec.prompt_tokens)}+{format_number(rec.completion_tokens)}"
                    ch = format_number(rec.cache_hit_tokens)
                    cm = format_number(rec.cache_miss_tokens)
                    total = rec.cache_hit_tokens + rec.cache_miss_tokens
                    rate = f"{rec.cache_hit_tokens / max(total, 1) * 100:.0f}%" if total > 0 else "N/A"
                    cost = format_cost(rec.cost)
                    # Truncate model name
                    model = rec.model[:12] if rec.model else "N/A"
                    # Color the rate
                    if total > 0 and rec.cache_hit_tokens / total > 0.5:
                        rate_str = f"[green]{rate}[/]"
                    else:
                        rate_str = f"[red]{rate}[/]"
                    lines.append(f"│ {t} │ {pc:<12} │ {ch:<6}/{cm:<6} │ {rate_str:<5} │ {cost:<11} │ {model:<12}")

            lines.append("[bold cyan]╰──────────────────────────────────────────────────────────────────────────╯[/]")
            return "\n".join(lines)


    class DeepSeekConsoleApp(App):
        """Main TUI application."""

        TITLE = "DeepSeek Console"
        SUB_TITLE = "Real-time API Usage Monitor"
        CSS = """
        Screen {
            background: #0a0a1a;
        }

        Header {
            background: #16213e;
            color: #d8d8f0;
        }

        Footer {
            background: #0d1117;
            color: #8b949e;
        }

        #main-layout {
            layout: grid;
            grid-size: 2 2;
            grid-rows: auto 1fr;
            grid-columns: 2fr 3fr;
            height: 100%;
        }

        #stats-panel {
            padding: 0 1;
            height: auto;
            max-height: 20;
        }

        #chart-panel {
            padding: 0 1;
            height: auto;
        }

        #log-panel {
            column-span: 2;
            padding: 0 1;
            height: 1fr;
        }

        .panel-frame {
            border: solid #2a2a4e;
            border-radius: 1;
            padding: 0 1;
            margin: 0 0;
        }
        """

        BINDINGS = [
            Binding("q", "quit", "Quit", show=True),
            Binding("r", "reset", "Reset Stats", show=True),
            Binding("e", "export_csv", "Export CSV", show=True),
            Binding("h", "toggle_health", "Health", show=True),
        ]

        state: SharedState
        config: dict
        update_timer: Any = None

        def __init__(self, state: SharedState, config: dict):
            super().__init__()
            self.state = state
            self.config = config

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            with Container(id="main-layout"):
                with Vertical(id="stats-panel", classes="panel-frame"):
                    yield StatsPanel(id="stats")
                with Vertical(id="chart-panel", classes="panel-frame"):
                    yield ChartPanel(id="charts")
                with Vertical(id="log-panel", classes="panel-frame"):
                    yield LogTable(id="log")
            yield Footer()

        def on_mount(self) -> None:
            self.set_interval(1, self.update_dashboard)
            # Show startup info in status bar
            host = self.config["listen_host"]
            port = self.config["listen_port"]
            upstream = f"{self.config['proxy_protocol']}://{self.config['proxy_host']}"
            self.sub_title = f"Proxy: {host}:{port} → {upstream}  |  Model: {PRICING_LABELS.get(self.config['cost_model'], self.config['cost_model'])}"

        async def update_dashboard(self) -> None:
            snap = self.state.snapshot()
            history = list(self.state.history)

            # Update stats panel
            stats_widget = self.query_one("#stats", StatsPanel)
            stats_widget.snap = snap
            stats_widget.refresh()

            # Update chart panel
            chart_widget = self.query_one("#charts", ChartPanel)
            chart_widget.history = history
            chart_widget.refresh()

            # Update log table
            log_widget = self.query_one("#log", LogTable)
            log_widget.history = history
            log_widget.refresh()

            # Periodic persistence
            if int(time.time()) % self.config.get("save_interval", 30) == 0:
                save_stats(self.state)

        def action_reset(self) -> None:
            self.state.reset()
            save_stats(self.state)
            self.notify("Statistics reset", severity="warning", timeout=3)

        def action_export_csv(self) -> None:
            csv_data = export_csv()
            export_path = Path.home() / "Desktop" / f"deepseek_export_{int(time.time())}.csv"
            try:
                export_path.write_text(csv_data, encoding="utf-8")
                self.notify(f"Exported to {export_path}", severity="information", timeout=5)
            except Exception as e:
                self.notify(f"Export failed: {e}", severity="error", timeout=5)

        def action_toggle_health(self) -> None:
            snap = self.state.snapshot()
            self.notify(
                f"Proxy: {'[green]Running[/]' if snap.get('proxy_running') else '[red]Stopped[/]'} | "
                f"Requests: {snap.get('total_requests', 0)} | "
                f"Upstream: {self.config['proxy_protocol']}://{self.config['proxy_host']}",
                severity="information",
                timeout=5,
            )


# ═══════════════════════════════════════════════════════════════════════════
#  Main Entry Point
# ═══════════════════════════════════════════════════════════════════════════

def load_config() -> dict:
    """Load config from file or create with defaults."""
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            merged = {**DEFAULT_CONFIG, **user}
            return merged
        except Exception as e:
            print(f"[!] Config error: {e}, using defaults")
    # Write defaults
    CONFIG_PATH.write_text(
        json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"[i] Created config: {CONFIG_PATH}")
    return dict(DEFAULT_CONFIG)


def parse_args():
    """Simple arg parser (avoid argparse dependency for PyInstaller cross-version compat)."""
    args = {
        "no_tui": False,
        "headless": False,
        "port": None,
        "host": None,
    }
    for arg in sys.argv[1:]:
        if arg in ("--no-tui", "--headless"):
            args["no_tui"] = True
            args["headless"] = True
        elif arg.startswith("--port="):
            try:
                args["port"] = int(arg.split("=", 1)[1])
            except (ValueError, IndexError):
                pass
        elif arg.startswith("--host="):
            args["host"] = arg.split("=", 1)[1]
        elif arg in ("-h", "--help"):
            print(__doc__)
            sys.exit(0)
    return args


def main():
    args = parse_args()
    config = load_config()

    # Override from CLI
    if args["port"] is not None:
        config["listen_port"] = args["port"]
    if args["host"] is not None:
        config["listen_host"] = args["host"]

    # Shared state between proxy thread and TUI
    state = SharedState()
    state.history = deque(maxlen=config.get("history_size", 100))

    # Load persisted stats on startup
    persisted = load_stats()
    if persisted:
        state.total_prompt = persisted.get("total_prompt", 0)
        state.total_completion = persisted.get("total_completion", 0)
        state.total_cache_hit = persisted.get("total_cache_hit", 0)
        state.total_cache_miss = persisted.get("total_cache_miss", 0)
        state.total_cache_write = persisted.get("total_cache_write", 0)
        state.total_requests = persisted.get("total_requests", 0)
        state.total_cost = persisted.get("total_cost", 0.0)

    # Start proxy server in background thread
    ready = threading.Event()
    proxy_thread = threading.Thread(
        target=run_proxy,
        args=(state, config, ready),
        daemon=True,
    )
    proxy_thread.start()
    ready.wait(timeout=5)

    addr = f"{config['listen_host']}:{config['listen_port']}"
    upstream = f"{config['proxy_protocol']}://{config['proxy_host']}"

    if not state.proxy_running:
        print(f"[!] Failed to start proxy on {addr}")
        print(f"    Error: {state.proxy_error}")
        sys.exit(1)

    print(f"[i] Proxy running on http://{addr} -> {upstream}")
    print(f"[i] Configure your app to use http://{addr} as the API base URL")
    print(f"[i] Health check: http://{addr}/health")

    # Headless mode: just run proxy, wait for Ctrl+C
    if args["headless"] or not HAVE_TUI:
        print("[i] Running in headless mode (no TUI). Press Ctrl+C to stop.")
        try:
            while True:
                time.sleep(1)
                # Periodic persistence
                if int(time.time()) % config.get("save_interval", 30) == 0:
                    save_stats(state)
        except KeyboardInterrupt:
            print("\n[i] Shutting down...")
            save_stats(state)
            sys.exit(0)

    # TUI mode
    if not HAVE_TUI:
        print("[!] textual/plotext not installed. Run headless or install deps:")
        print("    pip install textual plotext")
        sys.exit(1)

    app = DeepSeekConsoleApp(state, config)
    try:
        app.run()
    except KeyboardInterrupt:
        pass
    finally:
        save_stats(state)
        print("[i] Stats saved. Goodbye.")


if __name__ == "__main__":
    main()
