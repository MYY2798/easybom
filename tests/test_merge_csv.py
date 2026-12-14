"""多板归并清单 CSV 导出回归。"""
from pathlib import Path

from easybom.cli import main
from easybom.io import load_bom
from easybom.summary import build_merge_csv, merge_items

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "cases"


def test_merge_csv_contains_merged_rows_and_sources():
    items = load_bom(CASES / "clean_minimal_board.csv")
    merged = merge_items(items)
    text = build_merge_csv(merged)

    for header in ["分类", "参数值", "封装", "制造商料号", "位号", "数量", "估算金额", "来源工程"]:
        assert header in text
    # 同料号 R1/R2 归并为一行，数量为 2，位号合并到同一单元格。
    assert "R1" in text and "R2" in text
    assert "2" in text


def test_cli_merge_writes_csv(tmp_path):
    output = tmp_path / "merged.csv"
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
    # utf-8-sig 读取可去掉 BOM，Excel 打开中文不乱码。
    text = output.read_text(encoding="utf-8-sig")
    assert "来源工程" in text
    assert "clean_minimal_board.csv" in text
    assert "problem_board.csv" in text
