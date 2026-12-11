#!/usr/bin/env python3
"""build_source_pdf.py — 软著源代码 PDF 唯一标准排版脚本。

版式按已通过版权中心审核的金标准材料固化，禁止即兴修改：
  - A4，页边距 2.5cm，正文宋体 10.5pt（Songti.ttc 默认 face，嵌入 SongtiSCBlack）
  - 每页固定 50 行，行高固定 (297 − 25 − 12.5) / 50 ≈ 5.19mm（14.71pt），全文档一致
  - 页眉 9pt：左「软件全称 版本号」，右「第 N 页」，正文紧贴页眉（body_top 12.5mm）
  - 零注释、零空行、零标记行（版权中心口径是纯代码流，文件边界不加 // File: 分隔符）
  - 前 30 页 + 后 30 页 = 60 页；不足 60 页提交全部

注释剔除：// 行注释、/* */ 块注释、<!-- --> HTML 注释、-- SQL/Lua 行注释、# 行注释。
Rust 属性宏 #[...] 是代码，保留。

用法:
  python3 build_source_pdf.py \
      --project /path/to/project \
      --selection docs/moli/copyright-v1/草稿/代码文件选择.json \
      --software-name "xxx软件" --version V1.0 \
      --out docs/moli/copyright-v1/正式资料/xxx软件_V1.0_源代码.pdf
"""
import argparse
import json
import math
from pathlib import Path

try:
    from fpdf import FPDF
except ImportError:
    raise SystemExit("需要 fpdf2: pip install fpdf2")

# ── 物理参数（与已过审材料一致，禁止修改）──
PAGE_W, PAGE_H = 210, 297          # A4 mm
MARGIN = 25                         # 2.5cm
FONT_SIZE = 10.5                    # 五号
LINES_PER_PAGE = 50
CHARS_PER_LINE = 86                 # 10.5pt 宋体每行可容纳的 ASCII 字符数
BODY_TOP = 12.5                     # 正文起始高度（紧贴页眉）mm
SONGTI_TTC = '/System/Library/Fonts/Supplemental/Songti.ttc'
FALLBACK_TTC = '/System/Library/Fonts/Menlo.ttc'  # Songti SC 缺 ⌘ • 等字形时的补字来源

HTML_END = '-->'
BLOCK_END = '*/'


def clean_file_lines(path: Path) -> list[str]:
    """剔除注释与空行。状态机处理跨行块注释；Rust #[attr] 与 --> 是代码/结构，保留。"""
    out: list[str] = []
    in_html_comment = False
    in_block_comment = False
    for raw in path.read_text(encoding='utf-8', errors='replace').splitlines():
        s = raw.strip()
        if not s:
            continue
        if in_html_comment:
            if HTML_END in s:
                in_html_comment = False
            continue
        if in_block_comment:
            if BLOCK_END in s:
                in_block_comment = False
            continue
        if s.startswith('<!--'):
            if HTML_END not in s[4:]:
                in_html_comment = True
            continue
        if s.startswith('/*'):
            if BLOCK_END not in s[2:]:
                in_block_comment = True
            continue
        if s.startswith('//'):
            continue
        if s.startswith('--') and not s.startswith('-->'):
            continue
        if s.startswith('#') and not s.startswith('#['):
            continue
        out.append(raw.rstrip().replace('\t', '  ').replace('═', '=').replace('━', '-'))
    return out


def load_selection(selection_path: Path) -> list[str]:
    data = json.loads(selection_path.read_text(encoding='utf-8'))
    if isinstance(data, dict) and data.get('selection_required') and not data.get('user_confirmed'):
        raise SystemExit(
            "STOP_FOR_USER\n"
            "NEXT_ACTION: 代码文件选择尚未确认。请先确认 草稿/代码文件选择.json，"
            "再运行 confirm_stage.py --stage code-selection 记录门禁。"
        )
    items = data.get('files', []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise SystemExit(f"Invalid selection file: {selection_path}")
    return [item['path'] for item in items if isinstance(item, dict) and item.get('selected') and item.get('path')]


def build_stream(project: Path, selection_path: Path) -> list[str]:
    root = project.resolve()
    stream: list[str] = []
    for rel in load_selection(selection_path):
        src = (project / rel).resolve()
        try:
            src.relative_to(root)
        except ValueError:
            raise SystemExit(f"Selected file is outside project: {src}")
        if not src.exists():
            raise SystemExit(f"Selected file not found: {rel}")
        stream.extend(clean_file_lines(src))
    return stream


def wrap_lines(lines: list[str], max_chars: int) -> list[str]:
    """超长行按 max_chars 折行，返回最终渲染行列表。"""
    out: list[str] = []
    for ln in lines:
        if len(ln) <= max_chars:
            out.append(ln)
        else:
            out.extend(ln[i:i + max_chars] for i in range(0, len(ln), max_chars))
    return out


class SourcePDF(FPDF):
    def __init__(self, software_name: str, version: str):
        super().__init__(format='A4')
        self.software_name = software_name
        self.version = version
        self.add_font('Songti', '', SONGTI_TTC)
        try:
            self.add_font('Menlo', '', FALLBACK_TTC)
            self.set_fallback_fonts(['menlo'])
        except Exception:
            pass  # 非 macOS 或无 Menlo 时降级为静默替换缺字形
        self.set_margins(MARGIN, MARGIN, MARGIN)
        self.set_auto_page_break(False)

    def draw_header(self, page_no: int) -> None:
        self.set_font('Songti', '', 9)
        self.set_text_color(0, 0, 0)
        self.set_xy(MARGIN, 5)
        self.cell(0, 5, f'{self.software_name} {self.version}', align='L')
        self.cell(0, 5, f'第 {page_no} 页', align='R')
        y = 10.5
        self.set_draw_color(0, 0, 0)
        self.set_line_width(0.3)
        self.line(MARGIN, y, PAGE_W - MARGIN, y)

    def render(self, rows: list[str]) -> None:
        body_height = PAGE_H - MARGIN - BODY_TOP
        line_h = body_height / LINES_PER_PAGE
        page_no = 1
        for start in range(0, len(rows), LINES_PER_PAGE):
            self.add_page()
            self.draw_header(page_no)
            y = BODY_TOP
            for row in rows[start:start + LINES_PER_PAGE]:
                self.set_xy(MARGIN, y)
                self.set_font('Songti', '', FONT_SIZE)
                self.cell(PAGE_W - 2 * MARGIN, line_h, row, align='L')
                y += line_h
            page_no += 1


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--project', required=True)
    ap.add_argument('--selection', required=True)
    ap.add_argument('--software-name', required=True)
    ap.add_argument('--version', default='V1.0')
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    stream = build_stream(Path(args.project), Path(args.selection))
    rows = wrap_lines(stream, CHARS_PER_LINE)
    total_pages = math.ceil(len(rows) / LINES_PER_PAGE)
    print(f'Stream: {len(stream)} lines, {len(rows)} rows, {total_pages} pages')

    if total_pages >= 60:
        front = rows[:30 * LINES_PER_PAGE]
        back = rows[-30 * LINES_PER_PAGE:]
        pdf_rows = front + back
        print(f'Mode: front30_back30 (front {len(front)} rows + back {len(back)} rows)')
    else:
        pdf_rows = rows
        print(f'Mode: all ({len(rows)} rows, under 60 pages)')

    if pdf_rows:
        print(f'Last line: {pdf_rows[-1].strip()[:80]}')

    pdf = SourcePDF(args.software_name, args.version)
    pdf.render(pdf_rows)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(out))
    print(f'✅ 源代码 PDF: {out} ({math.ceil(len(pdf_rows) / LINES_PER_PAGE)} pages)')


if __name__ == '__main__':
    main()
