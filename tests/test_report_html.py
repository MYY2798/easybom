"""HTML（.html）报告导出回归测试。"""
from pathlib import Path

from easybom.cli import main

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "cases"


def test_cli_audit_exports_html(tmp_path):
    """audit 输出 .html 时应生成自包含页面，保留标题、明细表与问题规则。"""
    output = tmp_path / "report.html"
    exit_code = main(["audit", str(CASES / "problem_board.csv"), "-o", str(output)])
    assert exit_code == 0
    assert output.exists()

    text = output.read_text(encoding="utf-8")
    assert "<meta charset=\"utf-8\">" in text
    assert "EasyBOM 物料审计报告" in text
    assert "duplicate_designator" in text
    # 明细表表头与位号落进 HTML 表格
    assert "<th>位号</th>" in text
    assert "R1" in text
    # 问题级别以徽章类输出
    assert "badge-Error" in text or "badge-Warning" in text or "badge-Info" in text


def test_cli_merge_exports_html(tmp_path):
    """merge 输出 .html 时应生成归并清单页面并带来源工程。"""
    output = tmp_path / "merged.html"
    exit_code = main(
        [
            "merge",
            str(CASES / "clean_minimal_board.csv"),
            str(CASES / "problem_board.csv"),
            "-o",
            str(output),
        ]
    )
    assert exit_code == 0
    assert output.exists()

    text = output.read_text(encoding="utf-8")
    assert "EasyBOM 多板汇总报告" in text
    assert "归并清单" in text
    assert "clean_minimal_board.csv" in text


def test_cli_diff_exports_html(tmp_path):
    """diff 输出 .html 时应生成对比页面。"""
    output = tmp_path / "diff.html"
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

    text = output.read_text(encoding="utf-8")
    assert "EasyBOM 改版对比报告" in text
    assert "新增物料" in text
