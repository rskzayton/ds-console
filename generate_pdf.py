#!/usr/bin/env python3
"""
Generate USER_GUIDE.pdf from USER_GUIDE.md
Usage: python generate_pdf.py
"""

import re
import sys
from pathlib import Path
from fpdf import FPDF

# ── Configuration ────────────────────────────────────────────────────────

SRC = Path(__file__).parent / "USER_GUIDE.md"
OUT = Path(__file__).parent / "USER_GUIDE.pdf"

PAGE_W, PAGE_H = 210, 297  # A4 in mm
MARGIN = 20
CONTENT_W = PAGE_W - 2 * MARGIN

# CodeWhale-inspired color palette for PDF
C_PRIMARY = "#8957e5"   # Purple accent
C_BG      = "#1a1a2e"   # Dark background (header footer)
C_TEXT    = "#1a1a2e"   # Body text
C_CODE_BG = "#f0f0f8"  # Code block background
C_TABLE_H = "#8957e520"  # Table header background
C_LINE    = "#8957e5"   # Color lines

# ── Custom PDF class ─────────────────────────────────────────────────────

class GuidePDF(FPDF):
    def __init__(self):
        super().__init__('P', 'mm', 'A4')
        self.section_count = 0
        self._in_code = False
        self._code_lines = []
        self._in_table = False
        self._table_data = None
        self._table_align = None
        self._list_level = 0
        self._page_has_content = False

        # Register fonts
        fp_r = str(Path(__file__).parent / "NotoSansSC-Regular.ttf")
        fp_b = str(Path(__file__).parent / "NotoSansSC-Bold.ttf")
        self.add_font("Noto", "", fp_r)
        self.add_font("Noto", "B", fp_b)
        # Use same CJK-capable font for mono areas (code blocks are mostly ASCII)
        self.add_font("Mono", "", fp_r)
        self.add_font("Mono", "B", fp_b)

        self.set_auto_page_break(True, 25)

    def header(self):
        if self.page_no() == 1:
            return  # Cover page
        self.set_fill_color(13, 17, 23)
        self.rect(0, 0, PAGE_W, 8, 'F')
        self.set_text_color(200, 200, 210)
        self.set_font("Noto", "", 6)
        self.set_y(2.5)
        self.cell(0, 0, "DeepSeek Console  User Guide v1.0", align="L")
        self.cell(0, 0, f"Page {self.page_no() - 1}", align="R", new_x="LMARGIN", new_y="NEXT")

    def footer(self):
        self.set_y(-15)
        self.set_font("Noto", "", 7)
        self.set_text_color(140, 140, 160)
        self.cell(0, 10, "DeepSeek Console  |  Local Proxy + Usage Monitor  |  github.com/your/repo", align="C")

    # ── Write a paragraph (wrapped, justified) ──
    def write_para(self, text, size=10, style=""):
        self.set_font("Noto", style, size)
        self.set_text_color(*hex_to_rgb(C_TEXT))
        self.multi_cell(0, size * 0.45, text)

    # ── Write a heading ──
    def write_heading(self, text, level=1):
        self.ln(3 if level <= 2 else 2)
        if level == 1:
            self.set_font("Noto", "B", 16)
            self.set_text_color(*hex_to_rgb(C_PRIMARY))
            # Underline
            y = self.get_y()
            self.set_draw_color(*hex_to_rgb(C_PRIMARY))
            self.set_line_width(0.5)
            self.line(MARGIN, y + 4, MARGIN + 60, y + 4)
            self.ln(2)
        elif level == 2:
            self.set_font("Noto", "B", 13)
            self.set_text_color(*hex_to_rgb(C_PRIMARY))
        elif level == 3:
            self.set_font("Noto", "B", 11)
            self.set_text_color(50, 50, 70)
        else:
            self.set_font("Noto", "B", 10)
            self.set_text_color(60, 60, 80)

        self.multi_cell(0, 6, text)
        self.ln(1.5)

    # ── Write an inline code span ──
    def _write_inline_code(self, text):
        self.set_font("Mono", "", 9)
        self.set_text_color(*hex_to_rgb(C_PRIMARY))
        self.set_fill_color(*hex_to_rgb(C_CODE_BG))
        self.write(4.5, " ")
        self.cell(self.get_string_width(text) + 2, 4.5, text, fill=True)
        self.write(4.5, " ")
        self.set_font("Noto", "", 10)
        self.set_text_color(*hex_to_rgb(C_TEXT))

    # ── Code block ──
    def write_code_block(self, lines, lang=""):
        self.ln(1)
        self.set_fill_color(*hex_to_rgb(C_CODE_BG))
        self.set_draw_color(200, 200, 220)
        self.set_line_width(0.3)

        # Calculate block dimensions
        line_h = 4.8
        padding = 3
        total_h = len(lines) * line_h + 2 * padding
        y_start = self.get_y()
        x_start = MARGIN + 2

        # Check page break
        if y_start + total_h > PAGE_H - 25:
            self.add_page()
            y_start = self.get_y()

        # Background rect
        self.rect(MARGIN, y_start, CONTENT_W, total_h, 'DF')

        # Draw code lines
        self.set_font("Mono", "", 8.5)
        self.set_text_color(50, 50, 70)
        for i, line in enumerate(lines):
            y = y_start + padding + i * line_h
            display = line if len(line) < 90 else line[:87] + "..."
            self.set_xy(x_start + 1, y)
            self.cell(0, line_h, display)

        self.set_y(y_start + total_h + 1)
        self.ln(1)

    # ── Table ──
    def write_table(self, headers, data, col_widths=None):
        if not data:
            return
        n_cols = len(headers)
        if col_widths is None:
            cw = [CONTENT_W / n_cols] * n_cols
        else:
            cw = col_widths

        # Check page space
        row_h = 6.5
        total_h = row_h * (len(data) + 1) + 2
        if self.get_y() + total_h > PAGE_H - 25:
            self.add_page()

        self.set_line_width(0.2)
        self.set_draw_color(180, 180, 200)

        # Header row
        self.set_font("Noto", "B", 8.5)
        self.set_fill_color(*hex_to_rgb(C_TABLE_H))
        self.set_text_color(60, 60, 80)
        x = MARGIN
        for i, h in enumerate(headers):
            self.set_xy(x, self.get_y())
            self.cell(cw[i], row_h, h, border=1, fill=True, align="C")
            x += cw[i]
        self.ln(row_h)

        # Data rows
        self.set_font("Noto", "", 8)
        for row in data:
            self.set_text_color(*hex_to_rgb(C_TEXT))
            x = MARGIN
            max_h = row_h
            for i, cell in enumerate(row):
                self.set_xy(x, self.get_y())
                self.cell(cw[i], row_h, str(cell), border=1, align="L")
                x += cw[i]
            self.ln(row_h)

        self.ln(2)

    # ── Bullet list ──
    def write_bullet(self, text, indent=0, bold_prefix=""):
        self.set_font("Noto", "", 10)
        self.set_text_color(*hex_to_rgb(C_TEXT))
        prefix = " " * (indent * 2) + "• " if not bold_prefix else " " * (indent * 2) + "• "
        self.set_x(MARGIN + indent * 4)
        self.set_font("Noto", "B", 10) if bold_prefix else None
        self.write(5, prefix + bold_prefix)
        self.set_font("Noto", "", 10)
        self.multi_cell(CONTENT_W - indent * 4, 5, text)

    # ── Checklist item ──
    def write_checklist(self, text):
        self.set_font("Noto", "", 9.5)
        self.set_text_color(*hex_to_rgb(C_TEXT))
        self.set_x(MARGIN + 4)
        self.cell(5, 5, "□")
        self.multi_cell(CONTENT_W - 10, 5, text)

    # ── Horizontal rule ──
    def write_hr(self):
        self.set_draw_color(*hex_to_rgb(C_LINE))
        self.set_line_width(0.3)
        self.set_dash_pattern(1, 2)
        y = self.get_y() + 2
        self.line(MARGIN, y, MARGIN + CONTENT_W, y)
        self.set_y(y + 3)
        self.set_dash_pattern()


# ── Helpers ──────────────────────────────────────────────────────────────

def hex_to_rgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))


def parse_markdown(text: str):
    """Yield (type, content) tokens from markdown text."""
    lines = text.split('\n')
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]

        # Heading
        m = re.match(r'^(#{1,4})\s+(.+)$', line)
        if m:
            yield ('heading', (len(m.group(1)), m.group(2)))
            i += 1
            continue

        # HR
        if re.match(r'^---+\s*$', line):
            yield ('hr', None)
            i += 1
            continue

        # Code block
        if line.startswith('```'):
            lang = line[3:].strip()
            i += 1
            code_lines = []
            while i < n and not lines[i].startswith('```'):
                code_lines.append(lines[i])
                i += 1
            i += 1  # skip closing ```
            yield ('code', (lang, code_lines))
            continue

        # Table
        if '|' in line and '---' not in line:
            # Check if next line is separator
            table_lines = [line]
            i += 1
            if i < n and re.match(r'^[\s|:\-]+$', lines[i]):
                sep = lines[i]
                # Parse column count
                cols = sep.count('|') - 1
                i += 1
                while i < n and '|' in lines[i] and '---' not in lines[i]:
                    table_lines.append(lines[i])
                    i += 1
            yield ('table', table_lines)
            continue

        # Empty line
        if not line.strip():
            yield ('blank', None)
            i += 1
            continue

        # List item (bullet)
        if line.strip().startswith('- ') or line.strip().startswith('* '):
            items = []
            indent = len(line) - len(line.lstrip())
            while i < n and (lines[i].strip().startswith('- ') or lines[i].strip().startswith('* ') or not lines[i].strip()):
                if lines[i].strip().startswith('- ') or lines[i].strip().startswith('* '):
                    items.append((lines[i].strip()[2:], indent))
                i += 1
                if i < n and not lines[i].strip():
                    i += 1
                    break
            yield ('list', items)
            continue

        # Checkbox item
        if '[ ]' in line or '[x]' in line:
            yield ('checklist', line.strip())
            i += 1
            continue

        # Blockquote
        if line.strip().startswith('> '):
            quote_lines = []
            while i < n and (lines[i].strip().startswith('> ') or not lines[i].strip()):
                if lines[i].strip().startswith('> '):
                    quote_lines.append(lines[i].strip()[2:])
                i += 1
                if i < n and not lines[i].strip():
                    break
            yield ('quote', "\n".join(quote_lines))
            continue

        # Numbered list
        if re.match(r'^\s*\d+[.)]\s', line):
            items = []
            while i < n and re.match(r'^\s*\d+[.)]\s', lines[i]):
                items.append(lines[i])
                i += 1
            yield ('numbered', items)
            continue

        # Regular paragraph (collect consecutive lines)
        para_lines = [line]
        i += 1
        while i < n and line.strip():
            line = lines[i]
            if not line.strip() or line.startswith('```') or re.match(r'^#{1,4}\s', line) or '---' in line:
                break
            para_lines.append(line)
            i += 1

        yield ('para', para_lines)


def render_paragraph_text(pdf, para_lines):
    """Render a paragraph, handling inline bold/backtick."""
    text = "\n".join(para_lines)
    # Split by inline code, bold, links
    parts = re.split(r'(\*\*(.+?)\*\*|`(.+?)`)', text)
    pdf.set_font("Noto", "", 10)
    pdf.set_text_color(*hex_to_rgb(C_TEXT))
    x_start = pdf.get_x()

    for part in parts:
        if part is None:
            continue
        if part.startswith('**') and part.endswith('**'):
            inner = part[2:-2]
            pdf.set_font("Noto", "B", 10)
            pdf.write(5, inner)
            pdf.set_font("Noto", "", 10)
        elif part.startswith('`') and part.endswith('`'):
            inner = part[1:-1]
            pdf.set_font("Mono", "", 9)
            pdf.set_text_color(*hex_to_rgb(C_PRIMARY))
            pdf.set_fill_color(*hex_to_rgb(C_CODE_BG))
            pdf.cell(pdf.get_string_width(inner) + 1.5, 5, inner, fill=True)
            pdf.set_font("Noto", "", 10)
            pdf.set_text_color(*hex_to_rgb(C_TEXT))
        else:
            pdf.write(5, part)

    pdf.ln(6)


# ── Main ─────────────────────────────────────────────────────────────────

def generate_pdf():
    if not SRC.exists():
        print(f"[!] {SRC} not found")
        sys.exit(1)

    pdf = GuidePDF()
    text = SRC.read_text(encoding="utf-8")

    # ── Cover page ──
    pdf.add_page()
    pdf.set_fill_color(13, 17, 23)
    pdf.rect(0, 0, PAGE_W, PAGE_H, 'F')

    # Vertical accent bar
    pdf.set_fill_color(*hex_to_rgb(C_PRIMARY))
    pdf.rect(MARGIN, 60, 3, 40, 'F')

    # Title
    pdf.set_y(62)
    pdf.set_font("Noto", "B", 28)
    pdf.set_text_color(230, 237, 243)
    pdf.cell(0, 12, "DeepSeek Console", align="L")

    pdf.set_y(80)
    pdf.set_font("Noto", "", 14)
    pdf.set_text_color(140, 140, 180)
    pdf.cell(0, 8, "Real-time API Usage Monitor", align="L")

    # Subtitle line
    pdf.set_y(100)
    pdf.set_font("Noto", "", 10)
    pdf.set_text_color(100, 100, 140)
    pdf.cell(0, 7, "User Guide  ·  Version 1.0  ·  2026-06-06", align="L")

    # Description
    boxes = [
        ("Local Proxy", "Forwards API calls to DeepSeek transparently"),
        ("Token Tracking", "Real-time prompt/completion/cache counters"),
        ("Cost Estimates", "Built-in V4 Pro / V4 Flash / V3 pricing"),
        ("Charts & Logs", "Trend charts, cache pie chart, request history"),
        ("Data Export", "CSV export for spreadsheet analysis"),
    ]
    pdf.set_y(130)
    for title, desc in boxes:
        pdf.set_x(MARGIN + 6)
        pdf.set_font("Noto", "B", 10)
        pdf.set_text_color(*hex_to_rgb(C_PRIMARY))
        pdf.cell(30, 7, title)
        pdf.set_font("Noto", "", 9)
        pdf.set_text_color(180, 180, 200)
        pdf.cell(0, 7, desc, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

    # Footer on cover
    pdf.set_y(PAGE_H - 30)
    pdf.set_font("Noto", "", 8)
    pdf.set_text_color(80, 80, 120)
    pdf.cell(0, 5, "Windows x64  |  Standalone EXE  |  No Python required", align="C")

    # ── Content pages ──
    pdf.add_page()
    pdf.write_heading("Table of Contents", 1)
    pdf.set_font("Noto", "", 10)
    pdf.set_text_color(*hex_to_rgb(C_TEXT))
    toc_items = [
        "1.  What is This?",
        "2.  How It Works",
        "3.  System Requirements",
        "4.  Launching the Program",
        "5.  Configuring Your Application",
        "6.  GUI Interface Guide",
        "7.  TUI Interface Guide",
        "8.  Operations",
        "9.  Files & Data Persistence",
        "10. Pricing Reference",
        "11. Troubleshooting",
        "12. Advanced: Command-line Arguments",
    ]
    for item in toc_items:
        pdf.set_x(MARGIN + 8)
        pdf.cell(0, 6, item)
        pdf.ln(6)

    # ── Parse and render ──
    pdf.add_page()
    for token_type, content in parse_markdown(text):
        if token_type == 'heading':
            level, heading = content
            # Skip TOC heading
            if "目录" in heading or heading == "Table of Contents":
                continue
            pdf.write_heading(heading, level)

        elif token_type == 'para':
            render_paragraph_text(pdf, content)

        elif token_type == 'code':
            lang, code_lines = content
            pdf.write_code_block(code_lines, lang)

        elif token_type == 'table':
            if len(content) >= 2:
                # Parse table
                header_cells = [c.strip() for c in content[0].split('|') if c.strip()]
                data_rows = []
                for row_line in content[1:]:
                    cells = [c.strip() for c in row_line.split('|') if c.strip()]
                    if cells and not all(c.startswith('-') for c in cells):
                        data_rows.append(cells)

                if header_cells and data_rows:
                    # Calculate column widths
                    n = len(header_cells)
                    cw = [CONTENT_W / n] * n
                    # Adjust: first col wider, last col wider
                    if n >= 3:
                        cw[0] = min(CONTENT_W * 0.25, 45)
                        cw[-1] = min(CONTENT_W * 0.22, 40)
                        remaining = CONTENT_W - cw[0] - cw[-1]
                        for i in range(1, n - 1):
                            cw[i] = remaining / (n - 2)
                    pdf.write_table(header_cells, data_rows, cw)

        elif token_type == 'list':
            for item_text, indent in content:
                pdf.write_bullet(item_text, indent // 2)

        elif token_type == 'numbered':
            for item_line in content:
                # Strip number
                text = re.sub(r'^\s*\d+[.)]\s*', '', item_line)
                pdf.write_bullet(text)

        elif token_type == 'checklist':
            pdf.write_checklist(content)

        elif token_type == 'quote':
            pdf.set_font("Noto", "", 9)
            pdf.set_text_color(100, 100, 140)
            pdf.set_draw_color(200, 200, 220)
            pdf.set_fill_color(245, 245, 250)
            pdf.set_x(MARGIN + 4)
            pdf.multi_cell(CONTENT_W - 8, 5, content)
            pdf.ln(2)

        elif token_type == 'hr':
            pdf.write_hr()

        elif token_type == 'blank':
            pdf.ln(2)

    # ── Save ──
    pdf.output(str(OUT))
    print(f"[OK] PDF generated: {OUT}")
    print(f"    Pages: {pdf.page_no()}")
    print(f"    Size:  {OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    generate_pdf()
