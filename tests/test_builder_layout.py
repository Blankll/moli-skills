"""金样本回归测试：builder 产出的手册/源代码 PDF 版式指纹必须与 gold_layout.json 一致。

防止修改 builder 时无声破坏已过审版式（封面/页眉/标题字号等历次返工均属此类）。
运行: python3 -m unittest discover tests -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_SCRIPTS = Path(__file__).resolve().parents[1] / "moli-cn-copyright" / "scripts"
sys.path.insert(0, str(SKILL_SCRIPTS))

SONGTI_TTC = "/System/Library/Fonts/Supplemental/Songti.ttc"

FIXTURE_DIR = Path(__file__).resolve().parent
GOLD = json.loads((FIXTURE_DIR.parent / "moli-cn-copyright" / "references" / "gold_layout.json").read_text(encoding="utf-8"))


def build_manual(out_path: Path) -> None:
    from build_docx_from_md import build_manual_docx_python

    build_manual_docx_python(
        FIXTURE_DIR / "fixture_manual.md",
        out_path,
        FIXTURE_DIR,
        "示例软件",
        "V1.0",
        copyright_holder="某某科技有限公司",
        completion_date="2026年1月",
    )


def build_source_pdf(out_path: Path, project: Path) -> None:
    from build_source_pdf import main as build_pdf_main

    sys.argv = [
        "build_source_pdf.py",
        "--project", str(project),
        "--selection", str(project / "selection.json"),
        "--software-name", "示例软件",
        "--version", "V1.0",
        "--out", str(out_path),
    ]
    build_pdf_main()


class ManualLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "示例软件_V1.0_操作手册.docx"
        build_manual(cls.out)
        from check_layout_profile import check_manual

        cls.checks = check_manual(cls.out, GOLD, "示例软件", "V1.0")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_all_profile_items_pass(self):
        failed = [c for c in self.checks if not c.passed]
        self.assertEqual(failed, [], "版式指纹未通过: " + "; ".join(f"{c.name}: {c.detail}" for c in failed))

    def test_cover_sequence(self):
        names = {c.name for c in self.checks}
        self.assertIn("封面居中段序列（22/18/12pt 宋体）", names)

    def test_header_is_paragraph_based(self):
        names = {c.name for c in self.checks}
        self.assertIn("页眉段落式（名称+PAGE域+底边框，无表格）", names)


@unittest.skipUnless(sys.platform == "darwin" and Path(SONGTI_TTC).exists(), "源代码 PDF 版式依赖 macOS Songti.ttc")
class SourcePdfLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import fpdf  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("fpdf2 未安装")
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        project = tmp / "proj"
        (project / "src").mkdir(parents=True)
        code = "\n".join(f"export const item{i} = {{ id: {i}, name: 'row{i}' }}" for i in range(60))
        (project / "src" / "data.ts").write_text(code + "\n", encoding="utf-8")
        (project / "selection.json").write_text(
            json.dumps({"selection_required": True, "user_confirmed": True, "files": [{"path": "src/data.ts", "selected": True}]}),
            encoding="utf-8",
        )
        cls.out = tmp / "示例软件_V1.0_源代码.pdf"
        build_source_pdf(cls.out, project)
        from check_layout_profile import check_source_pdf

        cls.checks = check_source_pdf(cls.out, GOLD, None)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_leading_and_first_row_match_gold(self):
        failed = [c for c in self.checks if not c.passed and "info" not in c.detail]
        self.assertEqual(failed, [], "源代码 PDF 版式指纹未通过: " + "; ".join(f"{c.name}: {c.detail}" for c in failed))


if __name__ == "__main__":
    unittest.main()
