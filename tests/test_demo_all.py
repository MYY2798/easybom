"""全规则演示板回归：v1 命中全部离线规则，v2 修订后清零。"""
from pathlib import Path

from easybom.io import load_bom
from easybom.rules import audit_items

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "cases"

# 演示板 v1 应命中以下规则集（quantity_unparseable、quantity_invalid、dnp_marked、
# alternative_missing_condition、mpn_series_only 由专项单测与注入器覆盖，未纳入演示全集）
ALL_RULES = {
    "missing_purchase_info",
    "duplicate_designator",
    "unresolved_placeholder",
    "missing_manufacturer_pn",
    "missing_footprint",
    "missing_value",
    "comment_value_mismatch",
    "designator_gap",
    "quantity_ref_mismatch",
    "mpn_conflict",
    "footprint_category_mismatch",
    "invalid_designator",
    "missing_supplier_pn",
    "missing_category",
    "designator_prefix_mismatch",
    "duplicate_part_row",
    "zero_qty_unmarked",
    "param_spec_missing",
    "polarity_note_missing",
}


def test_demo_v1_covers_all_rules():
    items = load_bom(CASES / "demo_all_v1.csv")
    rules = {issue.rule for issue in audit_items(items)}
    assert ALL_RULES <= rules


def test_demo_v2_revised_is_clean():
    items = load_bom(CASES / "demo_all_v2.csv")
    issues = audit_items(items)
    assert not issues, f"修订版仍存在问题：{[(i.rule, i.designators) for i in issues]}"
