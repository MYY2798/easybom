from pathlib import Path

from easybom.cli import main
from easybom.diff import diff_items
from easybom.io import load_bom
from easybom.rules import audit_items, summarize_issues
from easybom.summary import merge_items

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "cases"


def test_load_clean_bom_headers():
    items = load_bom(CASES / "clean_minimal_board.csv")
    assert len(items) == 5
    assert items[0].designators == ["R1"]
    assert items[0].footprint == "0603"
    assert items[0].quantity == 1


def test_audit_problem_board():
    items = load_bom(CASES / "problem_board.csv")
    issues = audit_items(items)
    rules = {issue.rule for issue in issues}
    assert "duplicate_designator" in rules
    assert "missing_footprint" in rules
    assert "quantity_invalid" in rules
    assert "missing_value" in rules
    counts = summarize_issues(issues)
    assert counts["Error"] >= 2


def test_merge_clean_board():
    items = load_bom(CASES / "clean_minimal_board.csv")
    merged = merge_items(items)
    resistor = next(item for item in merged if item.category == "电阻")
    assert resistor.quantity == 2
    assert set(resistor.designators) == {"R1", "R2"}


def test_diff_board_versions():
    old_items = load_bom(CASES / "board_v1.csv")
    new_items = load_bom(CASES / "board_v2.csv")
    result = diff_items(old_items, new_items)
    assert any("R2" in refs for refs in result.added_designators.values())
    assert any(item.value == "GD32F103CBT6" for item in result.added_items)
    assert any(item.value == "STM32F103C8T6" for item in result.removed_items)
    assert result.changed_items


def test_cli_audit_writes_report(tmp_path):
    output = tmp_path / "report.md"
    exit_code = main(["audit", str(CASES / "problem_board.csv"), "-o", str(output)])
    assert exit_code == 0
    text = output.read_text(encoding="utf-8")
    assert "EasyBOM 物料审计报告" in text
    assert "duplicate_designator" in text
