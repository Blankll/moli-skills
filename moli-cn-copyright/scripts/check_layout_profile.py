#!/usr/bin/env python3
"""check_layout_profile.py — 版式指纹校验：把「最终视觉效果」变成可校验的数据。

validator 校验合规元数据（字号/边距/域存在），但不校视觉版式——封面左对齐、
表格页眉框线、行距单倍这类问题靠人眼 WPS 并排才能发现。本脚本从生成件提取
结构化版式指纹，与 references/gold_layout.json（过审件实测基线）逐项比对。

校验范围：
  手册 DOCX：封面段序列/页眉结构/Normal 行距/标题规格/正文缩进/表格字号/TOC 点线页码
  源代码 PDF：行距一致性/首行位置/字体字号（需要 PyMuPDF，缺失则跳过并提示）

用法:
  python3 check_layout_profile.py \
      --workdir docs/moli/copyright-v1/正式资料 \
      --software-name "示例软件" --version V1.0 [--expected-pages 60] \
      [--gold references/gold_layout.json] [--format text|json]

全部通过退出码 0，否则 1。
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any

try:
    import docx
    from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
    from docx.oxml.ns import qn

    DOCX_OK = True
except ImportError:
    DOCX_OK = False

try:
    import fitz

    FITZ_OK = True
except ImportError:
    FITZ_OK = False

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class Check:
    def __init__(self, name: str, passed: bool, detail: str):
        self.name = name
        self.passed = passed
        self.detail = detail


def load_gold(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_font_info(p: Any) -> tuple[list[float], set[str], set[bool]]:
    sizes, fonts, bolds = [], set(), set()
    for r in p.runs:
        if r.font.size:
            sizes.append(r.font.size.pt)
        if r.font.name:
            fonts.add(r.font.name)
        rpr = r.font.element.rPr
        if rpr is not None and rpr.rFonts is not None:
            ea = rpr.rFonts.get(f"{W_NS}eastAsia")
            if ea:
                fonts.add(ea)
        bolds.add(bool(r.font.bold))
    return sizes, fonts, bolds


def check_manual(path: Path, gold: dict, software_name: str, version: str) -> list[Check]:
    checks: list[Check] = []
    d = docx.Document(str(path))
    g = gold["manual"]

    # 1) 封面：前导空行数 + 居中段序列
    paras = d.paragraphs
    lead = 0
    while lead < len(paras) and not paras[lead].text.strip():
        lead += 1
    expect_lead = g["cover_empty_leading"]
    checks.append(Check("封面留白空行", lead == expect_lead, f"{lead} 个（应为 {expect_lead}）"))

    seq = g["cover_sequence"]
    cover_paras = []
    idx = lead
    for _ in seq:
        if idx < len(paras):
            cover_paras.append(paras[idx])
        idx += 1
    ok, detail = True, []
    for i, spec in enumerate(seq):
        p = cover_paras[i] if i < len(cover_paras) else None
        if p is None:
            ok, _ = False, detail.append(f"第{i + 1}段缺失")
            continue
        sizes, fonts, bolds = run_font_info(p)
        centered = p.alignment is not None and "CENTER" in str(p.alignment)
        size_ok = bool(sizes) and abs(max(sizes) - spec["size"]) < 0.01
        font_ok = any(g["cover_font_contains"].lower() in f.lower() for f in fonts)
        if not (centered and size_ok and font_ok and (True in bolds) == spec["bold"]):
            ok = False
            detail.append(f"封面第{i + 1}段 {p.text.strip()[:12]!r} jc={p.alignment} sz={sizes} font={fonts}")
    checks.append(Check("封面居中段序列（22/18/12pt 宋体）", ok, "; ".join(detail) or "5 段序列符合过审件"))

    # 2) 页眉：段落式（无表格）、底边框、PAGE 域、名称前缀
    sec = d.sections[0]
    h = sec.header
    h_ok, h_detail = True, []
    if len(h.tables) != g["header"]["tables"]:
        h_ok, h_detail = False, [f"页眉含 {len(h.tables)} 个表格（应为 0，表格页眉在 WPS 显示框线）"]
    first_hdr = h.paragraphs[0]
    has_border = first_hdr._p.find(f"{W_NS}pPr") is not None and first_hdr._p.find(f"{W_NS}pPr").find(f"{W_NS}pBdr") is not None
    if g["header"]["has_bottom_border"] and not has_border:
        h_ok, _ = False, h_detail.append("页眉缺段落底边框")
    hdr_xml = first_hdr._p.xml if hasattr(first_hdr._p, "xml") else ""
    instr = "".join(x.text or "" for x in first_hdr._p.iter(f"{W_NS}instrText"))
    if g["header"]["has_page_field"] and "PAGE" not in instr:
        h_ok, _ = False, h_detail.append("页眉缺 PAGE 域")
    if g["header"]["name_prefix"] and software_name and not first_hdr.text.strip().startswith(software_name):
        h_ok, _ = False, h_detail.append(f"页眉未以「{software_name}」开头: {first_hdr.text.strip()[:20]!r}")
    checks.append(Check("页眉段落式（名称+PAGE域+底边框，无表格）", h_ok, "; ".join(h_detail) or "符合过审件"))

    # 3) Normal 样式：行距 1.5、正文 12pt
    normal = d.styles["Normal"]
    ls = normal.paragraph_format.line_spacing
    checks.append(Check(
        "Normal 行距 1.5 / 正文 12pt",
        abs((ls or 1.0) - g["normal_line_spacing"]) < 0.01 and normal.font.size and abs(normal.font.size.pt - g["normal_body_size"]) < 0.01,
        f"line_spacing={ls} size={normal.font.size and normal.font.size.pt}pt",
    ))

    # 4) 标题规格：14pt 黑体粗 + 段前12/段后6
    headings = [p for p in paras if p.style.name.startswith("Heading") and p.text.strip()]
    hg = g["heading"]
    bad = []
    for p in headings:
        sizes, fonts, bolds = run_font_info(p)
        pf = p.paragraph_format
        if not (sizes and abs(max(sizes) - hg["size"]) < 0.01):
            bad.append(f"{p.text.strip()[:10]!r} sz={sizes}")
        if not (True in bolds and False not in bolds):
            bad.append(f"{p.text.strip()[:10]!r} 非全粗")
        if hg["east_asia"] not in fonts:
            bad.append(f"{p.text.strip()[:10]!r} 字体={fonts}")
        if pf.space_before is None or abs(pf.space_before.pt - hg["space_before"]) > 0.01 or pf.space_after is None or abs(pf.space_after.pt - hg["space_after"]) > 0.01:
            bad.append(f"{p.text.strip()[:10]!r} 段距={pf.space_before}/{pf.space_after}")
    checks.append(Check("章节标题 14pt 黑体粗 + 段距 12/6", not bad, f"{len(headings)} 个标题全部符合" if not bad else "; ".join(bad[:4])))

    # 5) 正文普通段首行缩进（步骤/截图占位/标题/目录区除外）
    indent_total, indent_ok = 0, 0
    body_start = None
    for p in paras:
        if p.style.name.startswith("Heading") and p.text.strip() and p.text.strip() != "目录":
            body_start = p  # 正文从第一个章节标题起，跳过封面与目录区
            break
    in_body = False
    for p in paras:
        if body_start is not None and p._p is body_start._p:
            in_body = True
        t = p.text.strip()
        if not in_body or not t or p.style.name.startswith("Heading"):
            continue
        if re.match(r"^\d+\.\s", t) or t.startswith("【截图"):
            continue
        indent_total += 1
        fi = p.paragraph_format.first_line_indent
        if fi and abs(fi.pt - g["body_first_line_indent_pt"]) < 2:
            indent_ok += 1
    ratio = indent_ok / indent_total if indent_total else 1.0
    checks.append(Check(
        "正文段首行缩进 2 字符",
        ratio >= g["body_indent_ratio_min"],
        f"{indent_ok}/{indent_total} 段有缩进（{ratio:.0%}）",
    ))

    # 6) 表格：Table Grid / 单元格 10.5pt / 表头加粗
    tg = g["table"]
    t_bad = []
    for tbl in d.tables:
        style_name = tbl.style.name if tbl.style else ""
        if style_name != tg["style"]:
            t_bad.append(f"样式={style_name!r}")
        for ri, row in enumerate(tbl.rows):
            for cell in row.cells:
                for cp in cell.paragraphs:
                    for r in cp.runs:
                        if r.font.size and abs(r.font.size.pt - tg["cell_size"]) > 0.01:
                            t_bad.append(f"单元格 {r.font.size.pt}pt")
                if ri == 0 and tg["header_bold"]:
                    for r in cp.runs:
                        if not r.font.bold and r.text.strip():
                            t_bad.append("表头未加粗")
    checks.append(Check(f"表格 {tg['style']} + 单元格 10.5pt + 表头粗", not t_bad, f"{len(d.tables)} 个表格" + ("" if not t_bad else "; " + "; ".join(t_bad[:4]))))

    # 7) TOC：域代码 + 点线右制表位 + 预填页码
    toc_xml = ""
    for p in paras:
        toc_xml += p._p.xml
    has_toc_field = "TOC" in toc_xml and "instrText" in toc_xml
    entry_paras = []
    for p in paras:
        if not p.text.strip() or p.style.name.startswith("Heading"):
            continue
        tabs = p.paragraph_format.tab_stops
        for tb in tabs:
            if tb.alignment == WD_TAB_ALIGNMENT.RIGHT and tb.leader == WD_TAB_LEADER.DOTS:
                entry_paras.append(p)
    numbered = sum(1 for p in entry_paras if re.search(r"\t\d+\s*$", p.text.replace("\t ", "\t")))
    toc_g = g["toc"]
    toc_ok = (
        has_toc_field
        and (not toc_g["prefilled_page_numbers"] or (entry_paras and numbered >= max(1, len(entry_paras) // 2)))
        and (not entry_paras or any(abs(tb.position.cm - toc_g["right_tab_cm"]) < 0.2 for p in entry_paras for tb in p.paragraph_format.tab_stops if tb.leader == WD_TAB_LEADER.DOTS))
    )
    detail = f"TOC域={has_toc_field} 点线条目={len(entry_paras)} 预填页码={numbered}"
    checks.append(Check("TOC 域 + 点线右制表位 + 预填页码", toc_ok, detail))

    # 8) updateFields
    settings = d.settings.element
    uf = settings.find(f"{W_NS}updateFields") is not None
    checks.append(Check("updateFields 自动更新域", uf == g["update_fields"], f"{uf}"))
    return checks


def check_source_pdf(path: Path, gold: dict, expected_pages: int | None) -> list[Check]:
    checks: list[Check] = []
    if not FITZ_OK:
        return [Check("源代码 PDF 版式指纹", True, "info: PyMuPDF 未安装，跳过几何校验（pip install PyMuPDF）")]
    doc = fitz.open(str(path))
    g = gold["source_pdf"]
    if expected_pages:
        checks.append(Check("源代码 PDF 页数", len(doc) == expected_pages, f"{len(doc)} 页（应 {expected_pages}）"))
    leads, sizes, fonts = [], set(), set()
    first_row = None
    comment_lines = 0
    for pno in range(len(doc)):
        lines = []
        for b in doc[pno].get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                yy = l["bbox"][1]
                lines.append(yy)
                for s in l["spans"]:
                    sizes.add(round(s["size"], 1))
                    fonts.add(s["font"])
                    t = s["text"].strip()
                    if ("File:" not in t) and t.startswith(("//", "/*", "<!--")):
                        comment_lines += 1
        body = sorted(set(round(y, 1) for y in lines))[1:]  # 去掉页眉行
        if len(body) > 2:
            gaps = [body[i + 1] - body[i] for i in range(len(body) - 1)]
            leads.append(round(statistics.median(gaps), 2))
            if pno == 0:
                first_row = body[0]
    drift = (max(leads) - min(leads)) if leads else 0
    lead_center = statistics.median(leads) if leads else 0
    checks.append(Check(
        "源代码 PDF 行距一致（金标准 14.71pt）",
        abs(lead_center - g["leading_pt"]) <= g["leading_tolerance"] and drift <= g["leading_drift_max"],
        f"中位 {lead_center}pt，漂移 {drift}pt，范围 {min(leads)}-{max(leads)}" if leads else "无法测量",
    ))
    if first_row is not None:
        checks.append(Check(
            "正文紧贴页眉（首行位置）",
            abs(first_row - g["first_body_row_y"]) <= g["first_row_tolerance"],
            f"首行 y={first_row}pt（过审件 {g['first_body_row_y']}pt）",
        ))
    body_sizes = [s for s in sizes if s not in (g["header_size"],)]
    font_ok = any(g["font_contains"] in f for f in fonts)
    checks.append(Check(
        "源代码 PDF 字体字号（宋体 10.5/9pt）",
        font_ok and (not body_sizes or abs(max(body_sizes) - g["body_size"]) < 0.01) and bool(sizes & {g["header_size"]}),
        f"字体={sorted(fonts)} 字号={sorted(sizes)}",
    ))
    checks.append(Check("源代码 PDF 无注释残留（版式指纹复检）", comment_lines == 0, f"{comment_lines} 行"))
    doc.close()
    return checks


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


def extract_toc_prefill(docx_path: Path) -> dict[str, int]:
    """从手册 DOCX 的 TOC 结果区提取「标题 → 预填页码」。"""
    out: dict[str, int] = {}
    if not DOCX_OK:
        return out
    d = docx.Document(str(docx_path))
    for p in d.paragraphs:
        tabs = p.paragraph_format.tab_stops
        has_dots_right = any(tb.leader == WD_TAB_LEADER.DOTS for tb in tabs)
        if not has_dots_right:
            continue
        m = re.match(r"^(.+?)\t(\d+)\s*$", p.text)
        if m:
            out[_norm(m.group(1))] = int(m.group(2))
    return out


def check_final_pdf(
    pdf_path: Path,
    docx_path: Path | None,
    software_name: str,
    version: str,
    png_dir: Path | None,
    min_pages: int = 15,
) -> list[Check]:
    """最终提交 PDF 终检：审核看到的就是这份文件，视觉与内容都以它为准。"""
    if not FITZ_OK:
        return [Check("最终提交 PDF 终检", True, "info: PyMuPDF 未安装，跳过（pip install PyMuPDF）")]
    doc = fitz.open(str(pdf_path))
    checks: list[Check] = []
    page_texts = [_norm(doc[i].get_text()) for i in range(len(doc))]

    # 1) 截图占位残留（R-MA-03 的 PDF 版）
    leftover = [(i + 1, s) for i, txt in enumerate(page_texts) for s in re.findall(r"【截图[^】]*】|截图预留[：:]", txt)]
    checks.append(Check(
        "无截图占位残留",
        not leftover,
        "0 处 ✅" if not leftover else "; ".join(f"第{pg}页残留 {s[:16]}" for pg, s in leftover[:4]),
    ))

    # 2) 空白页（无文本且无图）
    blanks = [i + 1 for i in range(len(doc)) if not page_texts[i] and not doc[i].get_images()]
    checks.append(Check("无空白页", not blanks, "无 ✅" if not blanks else f"第 {blanks} 页为空白页"))

    # 3) 页数下限
    checks.append(Check("页数 ≥ 15（提交版真实页数）", len(doc) >= min_pages, f"{len(doc)} 页"))

    # 4) 正文页页眉齐全（第 2 页起应含统一名称；第 1 页为封面无页眉）
    missing_hdr = []
    for i in range(1, len(doc)):
        if software_name and software_name not in doc[i].get_text()[:120]:
            missing_hdr.append(i + 1)
    checks.append(Check("正文页页眉齐全", not missing_hdr, "齐全 ✅" if not missing_hdr else f"第 {missing_hdr[:6]} 页页眉缺「{software_name}」"))

    # 5) 目录页码与实际章节位置一致（WPS 导出前未更新域会在此现形）
    mismatches, unverifiable = [], []
    if docx_path and DOCX_OK:
        prefill = extract_toc_prefill(docx_path)
        if prefill:
            for text, prefilled in prefill.items():
                if len(text) < 4:
                    continue
                pages = [i + 1 for i, txt in enumerate(page_texts) if text in txt]
                real = max(pages) if pages else None  # 正文出现晚于目录，取最后一次出现
                if real is None:
                    unverifiable.append(text)
                elif real != prefilled:
                    mismatches.append(f"{text[:14]}: 目录页码 {prefilled}，实际第 {real} 页")
    checks.append(Check(
        "目录页码与实际章节位置一致",
        bool(prefill if docx_path and DOCX_OK else True) and not mismatches,
        f"比对 {len(prefill)} 条目录" + ("，全部一致 ✅" if not mismatches else "；" + "; ".join(mismatches[:4])),
    ))

    # 6) 逐页 PNG（供人工最后一眼）
    if png_dir:
        png_dir.mkdir(parents=True, exist_ok=True)
        for i in range(len(doc)):
            doc[i].get_pixmap(dpi=110).save(str(png_dir / f"page-{i + 1:02d}.png"))
        checks.append(Check("逐页 PNG 已输出", True, f"{png_dir}（{len(doc)} 张，110dpi）"))
    doc.close()
    return checks


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--software-name", default="")
    ap.add_argument("--version", default="")
    ap.add_argument("--expected-pages", type=int, default=None)
    ap.add_argument("--gold", default=None, help="版式基线 JSON（默认 references/gold_layout.json）")
    ap.add_argument("--format", default="text", choices=["text", "json"])
    ap.add_argument(
        "--final-pdf",
        nargs="?",
        const="auto",
        default=None,
        metavar="PDF路径",
        help="最终提交的操作手册 PDF（省略路径则在 workdir 自动检测 *操作手册*.pdf）；提供后执行提交版终检并逐页出图",
    )
    args = ap.parse_args()

    workdir = Path(args.workdir)
    gold_path = Path(args.gold) if args.gold else Path(__file__).resolve().parents[1] / "references" / "gold_layout.json"
    gold = load_gold(gold_path)

    checks: list[Check] = []
    manual = next(iter(p for p in sorted(workdir.glob("*操作手册*.docx")) if not p.name.startswith((".", "~", ".~"))), None)
    if manual and DOCX_OK:
        checks.extend(check_manual(manual, gold, args.software_name, args.version))
    elif not DOCX_OK:
        checks.append(Check("手册 DOCX 版式指纹", True, "info: python-docx 未安装，跳过"))
    else:
        checks.append(Check("手册 DOCX 版式指纹", False, "未找到 操作手册 DOCX"))

    source_pdf = next(iter(p for p in sorted(workdir.glob("*源代码*.pdf")) if not p.name.startswith((".", "~", ".~"))), None)
    if source_pdf:
        checks.extend(check_source_pdf(source_pdf, gold, args.expected_pages))

    # 最终提交 PDF 终检（用户在 WPS 截图并导出 PDF 后执行）
    if args.final_pdf:
        final_pdf = (
            next(iter(p for p in sorted(workdir.glob("*操作手册*.pdf")) if not p.name.startswith((".", "~", ".~"))), None)
            if args.final_pdf == "auto"
            else Path(args.final_pdf)
        )
        if final_pdf and final_pdf.exists():
            base = final_pdf.parent.parent if final_pdf.parent.name == "正式资料" else final_pdf.parent
            png_dir = base / "终检页图"
            try:
                png_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                import tempfile as _tf

                png_dir = Path(_tf.gettempdir()) / "终检页图"
            checks.extend(check_final_pdf(final_pdf, manual, args.software_name, args.version, png_dir))
        else:
            checks.append(Check("最终提交 PDF 终检", False, "未找到操作手册 PDF——请在 WPS 补图后导出 PDF 到 正式资料/"))

    failed = [c for c in checks if not c.passed]
    if args.format == "json":
        print(json.dumps([{"name": c.name, "passed": c.passed, "detail": c.detail} for c in checks], ensure_ascii=False, indent=2))
    else:
        print("=" * 60)
        print("  版式指纹校验报告（基线：过审件实测 references/gold_layout.json）")
        print("=" * 60)
        for c in checks:
            mark = "✅" if c.passed else "❌"
            print(f"  [{mark}] {c.name}")
            if c.detail:
                print(f"         {c.detail}")
        print("-" * 60)
        print(f"  通过 {len(checks) - len(failed)}/{len(checks)} | " + ("✅ 版式与过审件一致" if not failed else f"❌ {len(failed)} 项不符"))
    sys.exit(0 if not failed else 1)


if __name__ == "__main__":
    main()
