#!/usr/bin/env python3
"""
DeepSeek Console — GUI Edition
═══════════════════════════════

CodeWhale-inspired dark desktop GUI for monitoring DeepSeek API usage in real-time.
Runs a local API relay proxy and displays token/cache/cost data with charts.

Usage:
    python deepseek_gui.py          # Launch GUI
    python deepseek_gui.py --no-tui # Fallback: headless proxy only

Build EXE:
    pyinstaller --onefile --windowed --name deepseek-console-gui deepseek_gui.py
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import platform
import sys
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from tkinter import Canvas, font as tkfont
from typing import Optional

import customtkinter as ctk

# ── Import backend (proxy, data model, persistence) ──────────────────────
sys.path.insert(0, str(Path(__file__).parent.resolve()))
from deepseek_console import (
    SharedState,
    RequestRecord,
    PRICING,
    PRICING_LABELS,
    _app_dir,
    append_history,
    calc_cost,
    export_csv,
    format_cost,
    format_duration,
    format_number,
    format_time,
    load_config,
    load_stats,
    run_proxy,
    save_stats,
)

# ═══════════════════════════════════════════════════════════════════════════
#  CodeWhale-inspired Color Palette
# ═══════════════════════════════════════════════════════════════════════════

COLORS = {
    "bg":            "#0d1117",
    "card_bg":       "#161b22",
    "card_border":   "#30363d",
    "text":          "#c9d1d9",
    "text_dim":      "#8b949e",
    "text_bright":   "#e6edf3",
    "accent":        "#8957e5",  # CodeWhale purple
    "accent_hover":  "#a371f7",
    "accent_blue":   "#58a6ff",
    "green":         "#3fb950",
    "red":           "#f85149",
    "yellow":        "#d29922",
    "orange":        "#d4760a",
    "chart_grid":    "#21262d",
    "chart_line":    "#58a6ff",
    "chart_line2":   "#8957e5",
    "header_bg":     "#0d1117",
}

# ═══════════════════════════════════════════════════════════════════════════
#  Themes (swap COLORS values in-place when user changes)
# ═══════════════════════════════════════════════════════════════════════════

THEMES = {
    "codewhale": {  # Default: dark purple (CodeWhale style)
        "bg": "#0d1117", "card_bg": "#161b22", "card_border": "#30363d",
        "text": "#c9d1d9", "text_dim": "#8b949e", "text_bright": "#e6edf3",
        "accent": "#8957e5", "accent_hover": "#a371f7", "accent_blue": "#58a6ff",
        "green": "#3fb950", "red": "#f85149", "yellow": "#d29922",
        "orange": "#d4760a", "chart_grid": "#21262d", "chart_line": "#58a6ff",
        "chart_line2": "#8957e5", "header_bg": "#0d1117",
    },
    "deepblue": {  # Dark ocean blue
        "bg": "#0a1628", "card_bg": "#0f1d35", "card_border": "#1a3258",
        "text": "#c5d5ea", "text_dim": "#7a9bcb", "text_bright": "#e2ecf8",
        "accent": "#1e6ff0", "accent_hover": "#3d8bff", "accent_blue": "#58a6ff",
        "green": "#34d399", "red": "#f87171", "yellow": "#fbbf24",
        "orange": "#fb923c", "chart_grid": "#152a4a", "chart_line": "#60a5fa",
        "chart_line2": "#1e6ff0", "header_bg": "#0a1628",
    },
    "midnight": {  # Pure dark / green accent
        "bg": "#000000", "card_bg": "#0d1117", "card_border": "#21262d",
        "text": "#c9d1d9", "text_dim": "#6e7681", "text_bright": "#f0f6fc",
        "accent": "#2ea043", "accent_hover": "#3fb950", "accent_blue": "#58a6ff",
        "green": "#3fb950", "red": "#f85149", "yellow": "#d29922",
        "orange": "#d4760a", "chart_grid": "#161b22", "chart_line": "#2ea043",
        "chart_line2": "#58a6ff", "header_bg": "#000000",
    },
    "light": {  # Clean light theme
        "bg": "#f5f5f5", "card_bg": "#ffffff", "card_border": "#d0d0d0",
        "text": "#333333", "text_dim": "#888888", "text_bright": "#1a1a1a",
        "accent": "#6c47d1", "accent_hover": "#8260e8", "accent_blue": "#2563eb",
        "green": "#16a34a", "red": "#dc2626", "yellow": "#ca8a04",
        "orange": "#ea580c", "chart_grid": "#e0e0e0", "chart_line": "#2563eb",
        "chart_line2": "#6c47d1", "header_bg": "#eaeaea",
    },
}

THEME_NAMES = {
    "codewhale": "CodeWhale Dark",
    "deepblue":  "Deep Blue",
    "midnight":  "Midnight",
    "light":     "Light",
}

# ═══════════════════════════════════════════════════════════════════════════
#  Font preferences (mutable globals)
# ═══════════════════════════════════════════════════════════════════════════

UI_FONT = "Segoe UI"
MONO_FONT = "Consolas"

# ═══════════════════════════════════════════════════════════════════════════
#  Language Strings (Chinese / English)
# ═══════════════════════════════════════════════════════════════════════════

L10N = {}

L10N["zh"] = {
    "app_title":            "DeepSeek Console",
    "proxy_on":             "● 运行中",
    "proxy_off":            "● 已停止",
    "status_title":         "服务器状态",
    "session_title":        "会话统计",
    "last_request":         "最新请求",
    "log_title":            "请求日志",
    "status_proxy":         "代理",
    "status_upstream":      "上游",
    "status_port":          "端口",
    "status_uptime":        "运行时长",
    "session_requests":     "请求数",
    "session_tokens":       "总 Token",
    "session_cache":        "缓存效率",
    "session_cost":         "总费用",
    "req_prompt":           "提示",
    "req_completion":       "补全",
    "req_total":            "总计",
    "req_cache":            "缓存",
    "req_cost":             "费用",
    "btn_reset":            "⟳  重置",
    "btn_export":           "⇓  导出 CSV",
    "btn_settings":         "⚙  设置",
    "settings_title":       "设置",
    "settings_port":        "监听端口",
    "settings_autostart":   "开机自启动",
    "settings_language":    "语言",
    "settings_theme":       "主题",
    "settings_font_ui":     "界面字体",
    "settings_font_mono":   "等宽字体",
    "settings_guide":       "打开使用说明",
    "settings_close":       "关闭",
    "theme_codewhale":      "CodeWhale 暗色",
    "theme_deepblue":       "深海蓝",
    "theme_midnight":       "午夜黑",
    "theme_light":          "明亮",
    "log_empty":            "暂无请求  |  通过代理发送请求后，数据将显示在此处",
    "chart_trend":          "Token 趋势",
    "chart_cache":          "缓存分布",
    "no_data":              "暂无数据",
    "no_cache":             "暂无缓存数据",
    "model_label":          "模型",
    "toast_port_restart":   "修改端口需重启",
    "toast_port_invalid":   "无效端口 (1024\u201365535)",
    "toast_port_number":    "无效端口号",
    "toast_exported":       "已导出到桌面",
    "toast_export_fail":    "导出失败",
    "toast_autostart_on":   "开机自启已开启",
    "toast_autostart_off":  "开机自启已关闭",
    "toast_autostart_exe":  "仅 EXE 版本支持开机自启",
    "toast_autostart_fail": "开机自启设置失败",
    "lang_zh":              "中文",
    "lang_en":              "English",
}

L10N["en"] = {
    "app_title":            "DeepSeek Console",
    "proxy_on":             "● Running",
    "proxy_off":            "● Stopped",
    "status_title":         "Server Status",
    "session_title":        "Session Totals",
    "last_request":         "Last Request",
    "log_title":            "Request Log",
    "status_proxy":         "Proxy",
    "status_upstream":      "Upstream",
    "status_port":          "Port",
    "status_uptime":        "Uptime",
    "session_requests":     "Requests",
    "session_tokens":       "Total Tokens",
    "session_cache":        "Cache Efficiency",
    "session_cost":         "Total Cost",
    "req_prompt":           "Prompt",
    "req_completion":       "Completion",
    "req_total":            "Total",
    "req_cache":            "Cache",
    "req_cost":             "Cost",
    "btn_reset":            "⟳  Reset",
    "btn_export":           "⇓  Export CSV",
    "btn_settings":         "⚙  Settings",
    "settings_title":       "Settings",
    "settings_port":        "Listen Port",
    "settings_autostart":   "Launch on system startup",
    "settings_language":    "Language",
    "settings_theme":       "Theme",
    "settings_font_ui":     "UI Font",
    "settings_font_mono":   "Mono Font",
    "settings_guide":       "Open User Guide",
    "settings_close":       "Close",
    "theme_codewhale":      "CodeWhale Dark",
    "theme_deepblue":       "Deep Blue",
    "theme_midnight":       "Midnight",
    "theme_light":          "Light",
    "log_empty":            "No requests yet  |  Send requests through the proxy to see them here.",
    "chart_trend":          "Token Trend",
    "chart_cache":          "Cache Breakdown",
    "no_data":              "No data yet",
    "no_cache":             "No cache data",
    "model_label":          "Model",
    "toast_port_restart":   "Port change requires restart",
    "toast_port_invalid":   "Invalid port (1024\u201365535)",
    "toast_port_number":    "Invalid port number",
    "toast_exported":       "Exported to Desktop",
    "toast_export_fail":    "Export failed",
    "toast_autostart_on":   "Auto-start enabled",
    "toast_autostart_off":  "Auto-start disabled",
    "toast_autostart_exe":  "Auto-start only works with the EXE build",
    "toast_autostart_fail": "Auto-start failed",
    "lang_zh":              "中文",
    "lang_en":              "English",
}

# ═══════════════════════════════════════════════════════════════════════════
#  Chart Drawing Helpers (tkinter Canvas, no matplotlib)
# ═══════════════════════════════════════════════════════════════════════════

class ChartMixin:
    """Mixin with static methods for drawing charts on tkinter Canvas."""

    @staticmethod
    def draw_line_chart(canvas: Canvas, data_points: list[float],
                        width: int, height: int,
                        line_color: str = COLORS["chart_line"],
                        fill_color: str = "#58a6ff20",
                        title: str = "",
                        y_label: str = "") -> None:
        """Draw a filled line chart on the canvas."""
        canvas.delete("all")
        # Background
        canvas.create_rectangle(0, 0, width, height, fill=COLORS["card_bg"], outline="")

        if not data_points or max(data_points) == 0:
            canvas.create_text(width // 2, height // 2,
                               text="No data yet", fill=COLORS["text_dim"],
                               font=(UI_FONT, 11))
            return

        # Title
        if title:
            canvas.create_text(width // 2, 14, text=title, fill=COLORS["text"],
                               font=(UI_FONT, 10, "bold"))

        # Margins
        ml, mr, mt, mb = 40, 12, 26, 22
        pw = width - ml - mr
        ph = height - mt - mb

        if pw <= 0 or ph <= 0:
            return

        # Grid
        for i in range(5):
            y = mt + ph * i / 4
            canvas.create_line(ml, y, width - mr, y, fill=COLORS["chart_grid"], width=1)

        # Y-axis labels
        max_val = max(data_points) * 1.15
        min_val = 0
        for i in range(5):
            y = mt + ph * (1 - i / 4)
            val = min_val + (max_val - min_val) * i / 4
            canvas.create_text(ml - 6, y, text=format_number(int(val)),
                               fill=COLORS["text_dim"], font=(UI_FONT, 8),
                               anchor="e")

        # Y-axis label
        if y_label:
            canvas.create_text(10, mt + ph // 2, text=y_label, fill=COLORS["text_dim"],
                               font=(UI_FONT, 8), angle=90)

        # X-axis labels
        n = len(data_points)
        if n > 1:
            for i in range(min(6, n)):
                x = ml + pw * i / max(n - 1, 1)
                canvas.create_text(x, height - 4, text=str(i + 1),
                                   fill=COLORS["text_dim"], font=(UI_FONT, 7))

        # Draw polyline + fill
        if n >= 2:
            points = []
            for i, val in enumerate(data_points):
                x = ml + pw * i / max(n - 1, 1)
                y = mt + ph * (1 - (val - min_val) / max(max_val - min_val, 1))
                points.extend([x, y])
                # Dot
                canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill=line_color, outline="")

            # Fill area under curve
            fill_pts = [ml + pw * 0 / max(n - 1, 1), mt + ph] + points + [
                ml + pw * (n - 1) / max(n - 1, 1), mt + ph]
            canvas.create_polygon(fill_pts, fill=fill_color, outline="")

            # Line
            canvas.create_line(points, fill=line_color, width=1.5, smooth=True)

    @staticmethod
    def draw_bar_chart(canvas: Canvas, values: list[float],
                       labels: list[str], colors: list[str],
                       width: int, height: int,
                       title: str = "",
                       y_label: str = "") -> None:
        """Draw a vertical bar chart on the canvas."""
        canvas.delete("all")
        canvas.create_rectangle(0, 0, width, height, fill=COLORS["card_bg"], outline="")

        if not values:
            canvas.create_text(width // 2, height // 2,
                               text="No data yet", fill=COLORS["text_dim"],
                               font=(UI_FONT, 11))
            return

        if title:
            canvas.create_text(width // 2, 14, text=title, fill=COLORS["text"],
                               font=(UI_FONT, 10, "bold"))

        ml, mr, mt, mb = 36, 12, 26, 28
        pw = width - ml - mr
        ph = height - mt - mb

        if pw <= 0 or ph <= 0:
            return

        # Grid
        for i in range(5):
            y = mt + ph * i / 4
            canvas.create_line(ml, y, width - mr, y, fill=COLORS["chart_grid"], width=1)

        # Y-axis labels
        max_val = max(values) * 1.2 if max(values) > 0 else 1
        for i in range(5):
            y = mt + ph * (1 - i / 4)
            val = max_val * i / 4
            canvas.create_text(ml - 6, y, text=f"{val:.0f}",
                               fill=COLORS["text_dim"], font=(UI_FONT, 8), anchor="e")

        if y_label:
            canvas.create_text(10, mt + ph // 2, text=y_label, fill=COLORS["text_dim"],
                               font=(UI_FONT, 8), angle=90)

        # Bars
        n = len(values)
        bar_w = min(pw / n * 0.6, 30)
        for i, val in enumerate(values):
            x = ml + pw * (i + 0.5) / n - bar_w / 2
            bh = ph * (val / max_val) if max_val > 0 else 0
            y = mt + ph - bh
            color = colors[i] if i < len(colors) else COLORS["accent"]
            canvas.create_rectangle(x, y, x + bar_w, mt + ph,
                                    fill=color, outline="", width=0)
            if labels and i < len(labels):
                canvas.create_text(x + bar_w / 2, height - 4,
                                   text=labels[i], fill=COLORS["text_dim"],
                                   font=(UI_FONT, 7))

    @staticmethod
    def draw_pie_chart(canvas: Canvas, values: list[float],
                       labels: list[str], colors: list[str],
                       width: int, height: int,
                       title: str = "") -> None:
        """Draw a simple pie chart on the canvas."""
        canvas.delete("all")
        canvas.create_rectangle(0, 0, width, height, fill=COLORS["card_bg"], outline="")

        total = sum(values)
        if total == 0:
            canvas.create_text(width // 2, height // 2,
                               text="No cache data", fill=COLORS["text_dim"],
                               font=(UI_FONT, 11))
            return

        if title:
            canvas.create_text(width // 2, 14, text=title, fill=COLORS["text"],
                               font=(UI_FONT, 10, "bold"))

        # Pie dimensions
        cx, cy = width // 2 - 20, height // 2 + 8
        r = min(width, height) // 3 - 12

        # Draw arcs
        start_angle = 90
        for i, val in enumerate(values):
            extent = -360 * val / total
            color = colors[i] if i < len(colors) else COLORS["accent"]
            canvas.create_arc(cx - r, cy - r, cx + r, cy + r,
                              start=start_angle, extent=extent,
                              fill=color, outline=COLORS["card_border"], width=1)
            start_angle += extent

        # Legend on right side
        lx = cx + r + 16
        ly = cy - r + 4
        for i, val in enumerate(values):
            y = ly + i * 20
            color = colors[i] if i < len(colors) else COLORS["accent"]
            canvas.create_rectangle(lx, y, lx + 10, y + 10,
                                    fill=color, outline="")
            pct = val / total * 100
            lbl = f"{labels[i]}: {pct:.0f}%"
            canvas.create_text(lx + 16, y + 5, text=lbl, fill=COLORS["text"],
                               font=(UI_FONT, 9), anchor="w")


# ═══════════════════════════════════════════════════════════════════════════
#  GUI Application
# ═══════════════════════════════════════════════════════════════════════════

class DeepSeekGUI(ctk.CTk):
    """Main GUI application — CodeWhale-inspired dark theme."""

    def __init__(self):
        super().__init__()

        # ── Window setup ──
        self.title("DeepSeek Console")
        # Set window icon (if available) or use default
        try:
            if platform.system() == "Windows":
                self.iconbitmap(default="")
        except Exception:
            pass

        # Get screen dimensions for responsive sizing
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        w = min(960, sw - 100)
        h = min(740, sh - 100)
        x = (sw - w) // 2
        y = (sh - h) // 2
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(800, 640)

        # ── Theme ──
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")
        self.configure(fg_color=COLORS["bg"])

        # ── Backend state ──
        self.config = load_config()

        # ── Language ──
        self._lang = self.config.get("language", "zh")
        if self._lang not in L10N:
            self._lang = "zh"

        # ── Theme & Font ──
        self._theme = self.config.get("theme", "codewhale")
        if self._theme not in THEMES:
            self._theme = "codewhale"
        self._apply_theme(self._theme)
        global UI_FONT, MONO_FONT
        UI_FONT = self.config.get("ui_font", "Segoe UI")
        MONO_FONT = self.config.get("mono_font", "Consolas")
        self._ds = SharedState()
        self._ds.history = deque(maxlen=self.config.get("history_size", 100))

        # Load persisted stats
        persisted = load_stats()
        if persisted:
            for attr in ("total_prompt", "total_completion", "total_cache_hit",
                         "total_cache_miss", "total_cache_write", "total_requests",
                         "total_cost"):
                setattr(self._ds, attr, persisted.get(attr, 0))

        # ── Start proxy in background thread ──
        self.proxy_ready = threading.Event()
        self.proxy_thread = threading.Thread(
            target=run_proxy,
            args=(self._ds, self.config, self.proxy_ready),
            daemon=True,
        )
        self.proxy_thread.start()
        self.proxy_ready.wait(timeout=5)

        # ── Build UI ──
        self._build_ui()

        # ── Start update loop ──
        self.after(1000, self._update_dashboard)

        # ── Bind close event ──
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── Translation helper ─────────────────────────────────────────────

    def _tr(self, key: str) -> str:
        """Return translated string for the current language."""
        lang_dict = L10N.get(self._lang, L10N["zh"])
        return lang_dict.get(key, key)

    def _rebuild_ui(self):
        """Destroy and rebuild the entire UI after language/config change."""
        for child in self.winfo_children():
            child.destroy()
        self._build_ui()
        self._update_dashboard()

    # ── UI Construction ──────────────────────────────────────────────────

    def _build_ui(self):
        """Build the complete GUI layout."""
        # ── Header ──
        self._header_frame = ctk.CTkFrame(self, height=44, fg_color=COLORS["header_bg"],
                                          corner_radius=0)
        self._header_frame.pack(fill="x", padx=0, pady=0)
        self._header_frame.pack_propagate(False)

        # Title + status
        self._title_label = ctk.CTkLabel(
            self._header_frame, text="●  DeepSeek Console",
            font=(UI_FONT, 14, "bold"), text_color=COLORS["text_bright"])
        self._title_label.pack(side="left", padx=(16, 0), pady=8)

        self._status_label = ctk.CTkLabel(
            self._header_frame, text="Proxy: Starting...",
            font=(UI_FONT, 11), text_color=COLORS["text_dim"])
        self._status_label.pack(side="left", padx=(12, 0), pady=8)

        # Model selector in header
        self._model_var = ctk.StringVar(value=self.config.get("cost_model", "ds-v4-flash"))
        self._model_menu = ctk.CTkOptionMenu(
            self._header_frame,
            values=list(PRICING_LABELS.keys()),
            variable=self._model_var,
            command=self._on_model_change,
            fg_color=COLORS["card_bg"],
            button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            dropdown_fg_color=COLORS["card_bg"],
            dropdown_hover_color=COLORS["accent"],
            font=(UI_FONT, 10),
            width=140,
        )
        self._model_menu.pack(side="right", padx=(0, 12), pady=8)

        model_name = PRICING_LABELS.get(self._model_var.get(), self._model_var.get())
        self._model_label = ctk.CTkLabel(
            self._header_frame, text=model_name,
            font=(UI_FONT, 10), text_color=COLORS["accent_blue"])
        self._model_label.pack(side="right", padx=(0, 6), pady=8)

        # ── Main scrollable content ──
        self._main_frame = ctk.CTkScrollableFrame(
            self, fg_color=COLORS["bg"], corner_radius=0)
        self._main_frame.pack(fill="both", expand=True, padx=0, pady=0)

        # ── Top row: Status panel + Session totals ──
        top_row = ctk.CTkFrame(self._main_frame, fg_color="transparent")
        top_row.pack(fill="x", padx=12, pady=(12, 6))

        # Left card: Server status
        self._status_card = ctk.CTkFrame(top_row, fg_color=COLORS["card_bg"],
                                          corner_radius=8,
                                          border_color=COLORS["card_border"],
                                          border_width=1)
        self._status_card.pack(side="left", fill="both", expand=True, padx=(0, 6))
        self._build_status_card(self._status_card)

        # Right card: Session totals
        self._session_card = ctk.CTkFrame(top_row, fg_color=COLORS["card_bg"],
                                           corner_radius=8,
                                           border_color=COLORS["card_border"],
                                           border_width=1)
        self._session_card.pack(side="left", fill="both", expand=True, padx=(6, 0))
        self._build_session_card(self._session_card)

        # ── Last Request card ──
        self._last_req_card = ctk.CTkFrame(self._main_frame, fg_color=COLORS["card_bg"],
                                            corner_radius=8,
                                            border_color=COLORS["card_border"],
                                            border_width=1)
        self._last_req_card.pack(fill="x", padx=12, pady=6)
        self._build_last_request_card(self._last_req_card)

        # ── Charts row ──
        charts_row = ctk.CTkFrame(self._main_frame, fg_color="transparent")
        charts_row.pack(fill="x", padx=12, pady=6)

        # Token trend chart (left)
        self._trend_frame = ctk.CTkFrame(charts_row, fg_color=COLORS["card_bg"],
                                          corner_radius=8,
                                          border_color=COLORS["card_border"],
                                          border_width=1)
        self._trend_frame.pack(side="left", fill="both", expand=True, padx=(0, 6))
        self._trend_canvas = Canvas(self._trend_frame, height=180,
                                    bg=COLORS["card_bg"], highlightthickness=0)
        self._trend_canvas.pack(fill="both", expand=True, padx=0, pady=0)

        # Cache pie chart (right)
        self._pie_frame = ctk.CTkFrame(charts_row, fg_color=COLORS["card_bg"],
                                        corner_radius=8,
                                        border_color=COLORS["card_border"],
                                        border_width=1)
        self._pie_frame.pack(side="left", fill="both", expand=True, padx=(6, 0))
        self._pie_canvas = Canvas(self._pie_frame, height=180,
                                  bg=COLORS["card_bg"], highlightthickness=0)
        self._pie_canvas.pack(fill="both", expand=True, padx=0, pady=0)

        # ── Request log ──
        self._log_card = ctk.CTkFrame(self._main_frame, fg_color=COLORS["card_bg"],
                                       corner_radius=8,
                                       border_color=COLORS["card_border"],
                                       border_width=1)
        self._log_card.pack(fill="x", padx=12, pady=6)

        log_header = ctk.CTkLabel(self._log_card, text=self._tr("log_title"),
                                  font=(UI_FONT, 10, "bold"),
                                  text_color=COLORS["text_dim"])
        log_header.pack(anchor="w", padx=12, pady=(6, 2))

        self._log_text = ctk.CTkTextbox(self._log_card, height=140,
                                         fg_color=COLORS["bg"],
                                         text_color=COLORS["text"],
                                         font=(MONO_FONT, 10),
                                         border_width=0,
                                         corner_radius=4)
        self._log_text.pack(fill="x", padx=12, pady=(0, 8))

        # ── Bottom action bar ──
        self._build_action_bar(self._main_frame)

    def _build_status_card(self, parent):
        """Build the server status panel."""
        title = ctk.CTkLabel(parent, text=self._tr("status_title"),
                             font=(UI_FONT, 10, "bold"),
                             text_color=COLORS["text_dim"])
        title.pack(anchor="w", padx=12, pady=(8, 4))

        self._s_proxy = ctk.CTkLabel(parent, text=self._tr("status_proxy") + ": ● Starting...",
                                      font=(UI_FONT, 11),
                                      text_color=COLORS["text"])
        self._s_proxy.pack(anchor="w", padx=12, pady=1)

        self._s_upstream = ctk.CTkLabel(parent,
                                         text=self._tr("status_upstream") + f": {self.config['proxy_protocol']}://{self.config['proxy_host']}",
                                         font=(UI_FONT, 10),
                                         text_color=COLORS["text_dim"])
        self._s_upstream.pack(anchor="w", padx=12, pady=1)

        self._s_port = ctk.CTkLabel(parent,
                                     text=self._tr("status_port") + f": {self.config['listen_host']}:{self.config['listen_port']}",
                                     font=(UI_FONT, 10),
                                     text_color=COLORS["text_dim"])
        self._s_port.pack(anchor="w", padx=12, pady=1)

        self._s_uptime = ctk.CTkLabel(parent, text=self._tr("status_uptime") + ": 00:00:00",
                                       font=(UI_FONT, 10),
                                       text_color=COLORS["text_dim"])
        self._s_uptime.pack(anchor="w", padx=12, pady=(1, 8))

    def _build_session_card(self, parent):
        """Build the session totals panel."""
        title = ctk.CTkLabel(parent, text=self._tr("session_title"),
                             font=(UI_FONT, 10, "bold"),
                             text_color=COLORS["text_dim"])
        title.pack(anchor="w", padx=12, pady=(8, 4))

        self._s_req = ctk.CTkLabel(parent, text=self._tr("session_requests") + ": 0",
                                    font=(UI_FONT, 11), text_color=COLORS["text"])
        self._s_req.pack(anchor="w", padx=12, pady=1)

        self._s_tokens = ctk.CTkLabel(parent, text=self._tr("session_tokens") + ": 0",
                                       font=(UI_FONT, 11), text_color=COLORS["text"])
        self._s_tokens.pack(anchor="w", padx=12, pady=1)

        self._s_cache = ctk.CTkLabel(parent, text=self._tr("session_cache") + ": N/A",
                                      font=(UI_FONT, 11), text_color=COLORS["text"])
        self._s_cache.pack(anchor="w", padx=12, pady=1)

        self._s_cost = ctk.CTkLabel(parent, text=self._tr("session_cost") + ": $0.00",
                                     font=(UI_FONT, 11), text_color=COLORS["yellow"])
        self._s_cost.pack(anchor="w", padx=12, pady=(1, 8))

    def _build_last_request_card(self, parent):
        """Build the last request details panel."""
        title = ctk.CTkLabel(parent, text=self._tr("last_request"),
                             font=(UI_FONT, 10, "bold"),
                             text_color=COLORS["text_dim"])
        title.pack(anchor="w", padx=12, pady=(6, 2))

        self._l_prompt = ctk.CTkLabel(parent, text=self._tr("req_prompt") + ": --",
                                       font=(MONO_FONT, 11),
                                       text_color=COLORS["text"])
        self._l_prompt.pack(side="left", padx=(12, 8), pady=(0, 6))

        self._l_completion = ctk.CTkLabel(parent, text=self._tr("req_completion") + ": --",
                                           font=(MONO_FONT, 11),
                                           text_color=COLORS["chart_line2"])
        self._l_completion.pack(side="left", padx=8, pady=(0, 6))

        self._l_total = ctk.CTkLabel(parent, text=self._tr("req_total") + ": --",
                                      font=(MONO_FONT, 11),
                                      text_color=COLORS["text_bright"])
        self._l_total.pack(side="left", padx=8, pady=(0, 6))

        self._l_cache = ctk.CTkLabel(parent, text=self._tr("req_cache") + ": --",
                                      font=(MONO_FONT, 11),
                                      text_color=COLORS["green"])
        self._l_cache.pack(side="left", padx=8, pady=(0, 6))

        self._l_cost = ctk.CTkLabel(parent, text=self._tr("req_cost") + ": --",
                                     font=(MONO_FONT, 11),
                                     text_color=COLORS["yellow"])
        self._l_cost.pack(side="left", padx=8, pady=(0, 6))

    def _build_action_bar(self, parent):
        """Build the bottom action button bar."""
        bar = ctk.CTkFrame(parent, fg_color="transparent")
        bar.pack(fill="x", padx=12, pady=(6, 12))

        btn_style = {
            "fg_color": COLORS["card_bg"],
            "hover_color": COLORS["accent"],
            "border_color": COLORS["card_border"],
            "border_width": 1,
            "text_color": COLORS["text"],
            "font": (UI_FONT, 11),
            "corner_radius": 6,
            "height": 30,
        }

        ctk.CTkButton(bar, text=self._tr("btn_reset"), command=self._on_reset,
                       **btn_style).pack(side="left", padx=(0, 6))
        ctk.CTkButton(bar, text=self._tr("btn_export"), command=self._on_export,
                       **btn_style).pack(side="left", padx=6)
        ctk.CTkButton(bar, text=self._tr("btn_settings"), command=self._on_settings,
                       **btn_style).pack(side="left", padx=6)

        # Proxy info on the right
        proxy_status = "● Running" if self._ds.proxy_running else "● Stopped"
        proxy_color = COLORS["green"] if self._ds.proxy_running else COLORS["red"]
        self._s_proxy_label = ctk.CTkLabel(
            bar, text=self._tr("status_proxy") + f": {proxy_status}",
            font=(UI_FONT, 10), text_color=proxy_color)
        self._s_proxy_label.pack(side="right", padx=(6, 0))

    # ── Callbacks ────────────────────────────────────────────────────────

    def _on_model_change(self, model_key: str):
        self.config["cost_model"] = model_key
        model_name = PRICING_LABELS.get(model_key, model_key)
        self._model_label.configure(text=model_name)
        # Save to config
        try:
            cfg_path = _app_dir() / "config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["cost_model"] = model_key
            cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False),
                                encoding="utf-8")
        except Exception:
            pass

    def _on_reset(self):
        self._ds.reset()
        save_stats(self._ds)
        self._update_dashboard()

    def _on_export(self):
        csv_data = export_csv()
        export_path = Path.home() / "Desktop" / f"deepseek_export_{int(time.time())}.csv"
        try:
            export_path.write_text(csv_data, encoding="utf-8")
            self._show_toast(f"Exported to Desktop/{export_path.name}")
        except Exception as e:
            self._show_toast(f"Export failed: {e}")

    def _is_autostart_enabled(self) -> bool:
        """Check if the program is set to auto-start on Windows login."""
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0, winreg.KEY_READ,
            )
            try:
                val, _ = winreg.QueryValueEx(key, "DeepSeekConsole")
                return Path(val).resolve() == Path(sys.executable).resolve()
            except FileNotFoundError:
                return False
            finally:
                winreg.CloseKey(key)
        except Exception:
            return False

    def _toggle_autostart(self, enable: bool):
        """Add or remove the auto-start registry entry."""
        exe_path = Path(sys.executable).resolve()
        if not exe_path.suffix.lower() == ".exe":
            self._show_toast("Auto-start only works with the EXE build")
            return
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE,
            )
            try:
                if enable:
                    winreg.SetValueEx(key, "DeepSeekConsole", 0,
                                      winreg.REG_SZ, str(exe_path))
                    self._show_toast("Auto-start enabled ✓")
                else:
                    try:
                        winreg.DeleteValue(key, "DeepSeekConsole")
                    except FileNotFoundError:
                        pass
                    self._show_toast("Auto-start disabled ✓")
            finally:
                winreg.CloseKey(key)
        except Exception as e:
            self._show_toast(f"Auto-start failed: {e}")

    def _apply_theme(self, theme_key: str):
        """Apply a theme by updating COLORS in-place."""
        if theme_key not in THEMES:
            theme_key = "codewhale"
        self._theme = theme_key
        COLORS.update(THEMES[theme_key])
        # Also update CustomTkinter appearance mode
        is_dark = theme_key != "light"
        ctk.set_appearance_mode("dark" if is_dark else "light")

    def _on_theme_change(self, theme_key: str, dialog=None):
        """Switch theme and update UI."""
        self._apply_theme(theme_key)
        # Persist
        cfg_path = _app_dir() / "config.json"
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["theme"] = theme_key
            cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False),
                                encoding="utf-8")
        except Exception:
            pass
        self._show_toast(f"Theme: {THEME_NAMES.get(theme_key, theme_key)}")
        if dialog:
            dialog.destroy()
        self.after(500, self._rebuild_ui)

    def _on_font_change(self, ui_font: str, mono_font: str, dialog=None):
        """Update font preferences and rebuild UI."""
        global UI_FONT, MONO_FONT
        UI_FONT = ui_font
        MONO_FONT = mono_font
        # Persist
        cfg_path = _app_dir() / "config.json"
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["ui_font"] = ui_font
            cfg["mono_font"] = mono_font
            cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False),
                                encoding="utf-8")
        except Exception:
            pass
        self._show_toast(f"Font: {ui_font} / {mono_font}")
        if dialog:
            dialog.destroy()
        self.after(500, self._rebuild_ui)

    def _on_language_change(self, selected: str, dialog=None):
        """Switch language and rebuild the UI."""
        new_lang = "en" if selected == self._tr("lang_en") else "zh"
        if new_lang == self._lang:
            return
        self._lang = new_lang

        # Persist to config
        cfg_path = _app_dir() / "config.json"
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["language"] = new_lang
            cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False),
                                encoding="utf-8")
        except Exception:
            pass

        self._show_toast(f"Language: {self._tr('lang_zh') if new_lang == 'zh' else self._tr('lang_en')}")
        if dialog:
            dialog.destroy()
        self.after(500, self._rebuild_ui)

    def _open_user_guide(self):
        """Open USER_GUIDE.pdf (or .md fallback) with the system default app."""
        guide_dir = _app_dir()
        for name in ("USER_GUIDE.pdf", "USER_GUIDE.md"):
            path = guide_dir / name
            if path.exists():
                try:
                    os.startfile(str(path))
                    return
                except Exception as e:
                    self._show_toast(f"Cannot open guide: {e}")
                    return
        self._show_toast("USER_GUIDE.pdf not found")

    def _on_settings(self):
        """Show a settings dialog with port, language, autostart, and guide link."""
        dialog = ctk.CTkToplevel(self)
        dialog.title(self._tr("settings_title"))
        dialog.geometry("420x560")
        dialog.configure(fg_color=COLORS["bg"])
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        ctk.CTkLabel(dialog, text=self._tr("settings_title"),
                     font=(UI_FONT, 14, "bold"),
                     text_color=COLORS["text_bright"]).pack(pady=(12, 8))

        # ── Language selector ──
        frame_lang = ctk.CTkFrame(dialog, fg_color="transparent")
        frame_lang.pack(fill="x", padx=20, pady=4)
        ctk.CTkLabel(frame_lang, text=self._tr("settings_language") + ":",
                     font=(UI_FONT, 11),
                     text_color=COLORS["text"]).pack(side="left")
        lang_var = ctk.StringVar(
            value=self._tr("lang_zh") if self._lang == "zh" else self._tr("lang_en"))
        lang_values = [self._tr("lang_zh"), self._tr("lang_en")]
        lang_menu = ctk.CTkOptionMenu(
            frame_lang,
            values=lang_values,
            variable=lang_var,
            command=lambda v: self._on_language_change(v, dialog),
            fg_color=COLORS["card_bg"],
            button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            dropdown_fg_color=COLORS["card_bg"],
            dropdown_hover_color=COLORS["accent"],
            font=(UI_FONT, 10),
            width=120,
        )
        lang_menu.pack(side="right")

        # ── Listen port ──
        frame1 = ctk.CTkFrame(dialog, fg_color="transparent")
        frame1.pack(fill="x", padx=20, pady=4)
        ctk.CTkLabel(frame1, text=self._tr("settings_port") + ":",
                     font=(UI_FONT, 11),
                     text_color=COLORS["text"]).pack(side="left")
        port_var = ctk.StringVar(value=str(self.config["listen_port"]))
        port_entry = ctk.CTkEntry(frame1, textvariable=port_var, width=80,
                                   font=(UI_FONT, 11))
        port_entry.pack(side="right")

        # ── Auto-start toggle ──
        frame2 = ctk.CTkFrame(dialog, fg_color="transparent")
        frame2.pack(fill="x", padx=20, pady=6)
        auto_enabled = self._is_autostart_enabled()
        auto_var = ctk.BooleanVar(value=auto_enabled)
        auto_switch = ctk.CTkSwitch(
            frame2, text=self._tr("settings_autostart"),
            variable=auto_var,
            font=(UI_FONT, 11),
            text_color=COLORS["text"],
            progress_color=COLORS["green"],
            button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            command=lambda: self._toggle_autostart(auto_var.get()),
        )
        auto_switch.pack(side="left")

        # ── Theme selector ──
        frame_theme = ctk.CTkFrame(dialog, fg_color="transparent")
        frame_theme.pack(fill="x", padx=20, pady=4)
        ctk.CTkLabel(frame_theme, text=self._tr("settings_theme") + ":",
                     font=(UI_FONT, 11),
                     text_color=COLORS["text"]).pack(side="left")
        theme_keys = list(THEMES.keys())
        theme_var = ctk.StringVar(value=self._theme)
        theme_menu = ctk.CTkOptionMenu(
            frame_theme,
            values=[self._tr(f"theme_{k}") for k in theme_keys],
            variable=theme_var,
            command=lambda v: self._on_theme_change(
                theme_keys[[self._tr(f"theme_{k}") for k in theme_keys].index(v)],
                dialog),
            fg_color=COLORS["card_bg"],
            button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            dropdown_fg_color=COLORS["card_bg"],
            dropdown_hover_color=COLORS["accent"],
            font=(UI_FONT, 10),
            width=140,
        )
        theme_menu.pack(side="right")

        # ── Font selectors ──
        frame_font = ctk.CTkFrame(dialog, fg_color="transparent")
        frame_font.pack(fill="x", padx=20, pady=4)
        ctk.CTkLabel(frame_font, text=self._tr("settings_font_ui") + ":",
                     font=(UI_FONT, 11),
                     text_color=COLORS["text"]).pack(side="left")
        font_samples = ["Segoe UI", "Microsoft YaHei", "Arial", "Tahoma",
                        "Cascadia Code", "Consolas", "Courier New"]
        ui_font_var = ctk.StringVar(value=UI_FONT)
        ui_font_menu = ctk.CTkOptionMenu(
            frame_font,
            values=font_samples,
            variable=ui_font_var,
            command=lambda v: self._on_font_change(
                v, MONO_FONT, dialog),
            fg_color=COLORS["card_bg"],
            button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            dropdown_fg_color=COLORS["card_bg"],
            dropdown_hover_color=COLORS["accent"],
            font=(UI_FONT, 10),
            width=130,
        )
        ui_font_menu.pack(side="right")

        frame_font2 = ctk.CTkFrame(dialog, fg_color="transparent")
        frame_font2.pack(fill="x", padx=20, pady=4)
        ctk.CTkLabel(frame_font2, text=self._tr("settings_font_mono") + ":",
                     font=(UI_FONT, 11),
                     text_color=COLORS["text"]).pack(side="left")
        mono_font_var = ctk.StringVar(value=MONO_FONT)
        mono_font_menu = ctk.CTkOptionMenu(
            frame_font2,
            values=font_samples,
            variable=mono_font_var,
            command=lambda v: self._on_font_change(
                UI_FONT, v, dialog),
            fg_color=COLORS["card_bg"],
            button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            dropdown_fg_color=COLORS["card_bg"],
            dropdown_hover_color=COLORS["accent"],
            font=(UI_FONT, 10),
            width=130,
        )
        mono_font_menu.pack(side="right")

        # ── Open User Guide button ──
        frame3 = ctk.CTkFrame(dialog, fg_color="transparent")
        frame3.pack(fill="x", padx=20, pady=(8, 4))
        ctk.CTkButton(
            frame3, text=self._tr("settings_guide"),
            command=self._open_user_guide,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color=COLORS["text_bright"],
            font=(UI_FONT, 11),
            corner_radius=6,
            height=30,
        ).pack(fill="x")

        # Close button
        ctk.CTkButton(dialog, text=self._tr("settings_close"),
                      command=dialog.destroy,
                      fg_color=COLORS["card_bg"], hover_color=COLORS["accent"],
                      font=(UI_FONT, 11), corner_radius=6).pack(pady=(12, 8))

    def _show_toast(self, message: str):
        """Show a temporary notification in the window title."""
        old = self.title()
        self.title(f"✓ {message}")
        self.after(3000, lambda: self.title(old))

    # ── Dashboard Update Loop ────────────────────────────────────────────

    def _update_dashboard(self):
        """Refresh all UI components with latest data."""
        snap = self._ds.snapshot()
        history = list(self._ds.history)

        # ── Server status ──
        running = self._ds.proxy_running
        status_text = "● Running" if running else "● Stopped"
        status_color = COLORS["green"] if running else COLORS["red"]
        self._s_proxy.configure(text=self._tr("status_proxy") + f": {status_text}",
                                text_color=status_color)
        self._s_proxy_label.configure(
            text=self._tr("status_proxy") + f": {status_text}",
            text_color=status_color)

        # Update status label in header
        self._status_label.configure(
            text=f"{status_text}  |  {snap.get('total_requests', 0)} {self._tr('session_requests').lower()}",
            text_color=status_color if running else COLORS["red"])

        # Uptime
        uptime = format_duration(snap.get("uptime", 0))
        self._s_uptime.configure(text=self._tr("status_uptime") + f": {uptime}")

        # ── Session totals ──
        self._s_req.configure(text=self._tr("session_requests") + f": {snap.get('total_requests', 0)}")
        tp = snap.get("total_prompt", 0)
        tc = snap.get("total_completion", 0)
        self._s_tokens.configure(
            text=self._tr("session_tokens") + f": {format_number(tp + tc)}")
        ch = snap.get("total_cache_hit", 0)
        cm = snap.get("total_cache_miss", 0)
        total_cache = ch + cm
        eff = f"{ch / max(total_cache, 1) * 100:.1f}%" if total_cache > 0 else "N/A"
        eff_color = COLORS["green"] if total_cache > 0 and ch / max(total_cache, 1) > 0.5 else COLORS["text"]
        self._s_cache.configure(text=self._tr("session_cache") + f": {eff}",
                                 text_color=eff_color)
        self._s_cost.configure(
            text=self._tr("session_cost") + f": {format_cost(snap.get('total_cost', 0))}")

        # ── Last request ──
        last = self._ds.last_request
        if last:
            self._l_prompt.configure(
                text=self._tr("req_prompt") + f": {format_number(last.prompt_tokens)}")
            self._l_completion.configure(
                text=self._tr("req_completion") + f": {format_number(last.completion_tokens)}")
            self._l_total.configure(
                text=self._tr("req_total") + f": {format_number(last.total_tokens)}")
            cr = f"{last.cache_hit_tokens / max(last.cache_hit_tokens + last.cache_miss_tokens, 1) * 100:.1f}%"
            cc = COLORS["green"] if last.cache_hit_tokens > 0 else COLORS["text"]
            self._l_cache.configure(text=self._tr("req_cache") + f": {cr}", text_color=cc)
            self._l_cost.configure(
                text=self._tr("req_cost") + f": {format_cost(last.cost)}")
        else:
            self._l_prompt.configure(text=self._tr("req_prompt") + ": --")
            self._l_completion.configure(text=self._tr("req_completion") + ": --")
            self._l_total.configure(text=self._tr("req_total") + ": --")
            self._l_cache.configure(text=self._tr("req_cache") + ": --")
            self._l_cost.configure(text=self._tr("req_cost") + ": --")

        # ── Charts ──
        self._draw_charts(history)

        # ── Request log ──
        self._update_log(history)

        # ── Persistence ──
        if int(time.time()) % self.config.get("save_interval", 30) == 0:
            save_stats(self._ds)

        # Schedule next update
        self.after(1000, self._update_dashboard)

    def _draw_charts(self, history: list):
        """Update the trend and pie chart canvases."""
        w_trend = self._trend_canvas.winfo_width() or 400
        h_trend = self._trend_canvas.winfo_height() or 180
        w_pie = self._pie_canvas.winfo_width() or 350
        h_pie = self._pie_canvas.winfo_height() or 180

        # ── Trend chart: prompt tokens over last 30 requests ──
        n = min(len(history), 30)
        slice_hist = history[-n:] if history else []
        prompts = [r.prompt_tokens for r in slice_hist]
        completions = [r.completion_tokens for r in slice_hist]

        # Draw dual line chart (prompt + completion)
        ChartMixin.draw_line_chart(
            self._trend_canvas, prompts,
            max(w_trend, 100), max(h_trend, 100),
            line_color=COLORS["chart_line"],
            fill_color="#58a6ff20",
            title="Token Trend (prompt)",
            y_label="Tokens")

        # ── Cache pie chart ──
        total_hit = sum(r.cache_hit_tokens for r in history)
        total_miss = sum(r.cache_miss_tokens for r in history)
        total_write = sum(r.cache_write_tokens for r in history)

        pie_values = []
        pie_labels = []
        pie_colors = []
        if total_hit > 0:
            pie_values.append(total_hit)
            pie_labels.append("Hit")
            pie_colors.append(COLORS["green"])
        if total_miss > 0:
            pie_values.append(total_miss)
            pie_labels.append("Miss")
            pie_colors.append(COLORS["red"])
        if total_write > 0:
            pie_values.append(total_write)
            pie_labels.append("Write")
            pie_colors.append(COLORS["yellow"])

        ChartMixin.draw_pie_chart(
            self._pie_canvas, pie_values or [1],
            pie_labels or ["No data"],
            pie_colors or [COLORS["text_dim"]],
            max(w_pie, 100), max(h_pie, 100),
            title="Cache Breakdown")

    def _update_log(self, history: list):
        """Update the request log text box."""
        self._log_text.configure(state="normal")
        self._log_text.delete("0.0", "end")

        if not history:
            self._log_text.insert("0.0", self._tr("log_empty"))
            self._log_text.configure(state="disabled")
            return

        # Header
        lines = []
        header = f"{'Time':<10} {'Tokens':<16} {'Cache':<10} {'Cost':<12} {'Model':<14} {'Status':<10}"
        lines.append(header)
        lines.append("-" * 80)

        for rec in reversed(history[-30:]):
            t = format_time(rec.timestamp)
            tokens = f"{format_number(rec.prompt_tokens)}+{format_number(rec.completion_tokens)}"
            total = rec.cache_hit_tokens + rec.cache_miss_tokens
            rate = f"{rec.cache_hit_tokens / max(total, 1) * 100:.0f}%" if total > 0 else "N/A"
            cost = format_cost(rec.cost)
            model = rec.model[:14] if rec.model else "N/A"
            status = rec.status[:8]
            lines.append(f"{t:<10} {tokens:<16} {rate:<10} {cost:<12} {model:<14} {status}")

        self._log_text.insert("0.0", "\n".join(lines))
        self._log_text.configure(state="disabled")

    # ── Cleanup ──────────────────────────────────────────────────────────

    def _on_close(self):
        save_stats(self._ds)
        self.destroy()


# ═══════════════════════════════════════════════════════════════════════════
#  Main Entry Point
# ═══════════════════════════════════════════════════════════════════════════

def main():
    # Enable DPI awareness on Windows
    if platform.system() == "Windows":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    app = DeepSeekGUI()
    try:
        app.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        save_stats(app._ds)


if __name__ == "__main__":
    main()
