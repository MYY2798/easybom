"""Word（.docx）报告导出回归测试。"""
from pathlib import Path

from docx import Document

from easybom.cli import main

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "cases"


def test_cli_audit_exports_docx(tmp_path):
    """audit 输出 .docx 时应生成可打开的 Word 文档并保留问题与明细。"""
    output = tmp_path / "report.docx"
    exit_code = main(["audit", str(CASES / "problem_board.csv"), "-o", str(output)])
    assert exit_code == 0
    assert output.exists()

    doc = Document(str(output))
    text = "\n".join(paragraph.text for paragraph in doc.paragraphs)
    assert "EasyBOM 物料审计报告" in text
    assert "duplicate_designator" in text

    # 明细表：表头一行 + 五行物料；按表头定位，避免依赖表格总数
    detail = [t for t in doc.tables if [c.text.strip() for c in t.rows[0].cells][:2] == ["位号", "分类"]]
    assert detail, "未生成物料明细表"
    table = detail[0]
    assert len(table.rows) == 6
    cell_text = "\n".join(
        cell.text for row in table.rows for cell in row.cells
    )
    assert "R1" in cell_text


def test_cli_diff_exports_docx(tmp_path):
    """diff 输出 .docx 时应生成对比 Word 文档。"""
    output = tmp_path / "diff.docx"
    exit_code = main(
        [
            "diff",
            str(CASES / "board_v1.csv"),
            str(CASES / "board_v2.csv"),
            "-o",
            str(output),
        ]
    )
    assert exit_code == 0
    assert output.exists()

    doc = Document(str(output))
    text = "\n".join(paragraph.text for paragraph in doc.paragraphs)
    assert "EasyBOM 改版对比报告" in text
    assert "新增物料" in text
