"""缺陷注入器回归测试。

验证：注入只作用于副本；副本可被正常解析；方案中声明的规则在副本上命中，
而原始板不命中这些人为注入的强规则；原始文件不被回写。
"""
import importlib.util
from pathlib import Path

from easybom.io import load_bom
from easybom.rules import audit_items

ROOT = Path(__file__).resolve().parent.parent
OPENHW = ROOT / "cases" / "openhardware"
BOARD1 = OPENHW / "board1_16_bluetooth_ai_robot.xlsx"

_spec = importlib.util.spec_from_file_location(
    "inject_defects", ROOT / "tools" / "inject_defects.py"
)
inject_defects = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inject_defects)

# 方案中声明、应由副本新增命中的强规则（不含原始板本身已可能命中的缺料号类）
STRONG_RULES = {
    "duplicate_designator",
    "quantity_invalid",
    "missing_purchase_info",
    "unresolved_placeholder",
    "missing_footprint",
    "comment_value_mismatch",
    "missing_supplier_pn",
    "designator_gap",
    "missing_value",
}


def test_inject_writes_copy_and_manifest(tmp_path):
    manifest = inject_defects.inject(BOARD1, tmp_path)
    assert len(manifest["items"]) == 16
    assert manifest["output_xlsx"].endswith(".xlsx")

    copy = tmp_path / manifest["output_xlsx"]
    assert copy.exists()
    copied = load_bom(copy)
    original = load_bom(BOARD1)
    # 注入不增删行数，只改动字段
    assert len(copied) == len(original) == 16

    for item in manifest["items"]:
        assert item["level"] in {"Error", "Warning", "Info"}
        assert item["rule"] and item["target"] and item["reason"]


def test_copy_hits_declared_rules_original_does_not(tmp_path):
    manifest = inject_defects.inject(BOARD1, tmp_path)
    copy = tmp_path / manifest["output_xlsx"]

    copy_rules = {i.rule for i in audit_items(load_bom(copy))}
    original_rules = {i.rule for i in audit_items(load_bom(BOARD1))}

    # 方案声明的每条规则都应在副本上命中
    declared = {item["rule"] for item in manifest["items"]}
    assert declared <= copy_rules

    # 人为注入的强规则不应出现在原始板上
    assert STRONG_RULES.isdisjoint(original_rules)
    assert STRONG_RULES <= copy_rules


def test_all_five_boards_plans_hit_declared_rules(tmp_path):
    for board in sorted(OPENHW.glob("board*.xlsx")):
        manifest = inject_defects.inject(board, tmp_path)
        copy = tmp_path / manifest["output_xlsx"]
        copy_rules = {i.rule for i in audit_items(load_bom(copy))}
        declared = {item["rule"] for item in manifest["items"]}
        assert declared <= copy_rules, f"{board.name} 有声明规则未命中"


def test_original_file_unchanged_after_inject(tmp_path):
    before = load_bom(BOARD1)
    inject_defects.inject(BOARD1, tmp_path)
    after = load_bom(BOARD1)
    assert [(i.designators, i.mpn, i.footprint) for i in before] == [
        (i.designators, i.mpn, i.footprint) for i in after
    ]


def test_plans_cover_all_offline_rules_and_levels_match():
    """五板方案声明规则并集应覆盖全部离线规则，且分级以规则表为准。"""
    from easybom.rules import RULESET_LEVELS, SUPPLY_RULE_LEVEL

    declared = {item["rule"] for plan in inject_defects.PLANS.values() for item in plan}
    assert set(RULESET_LEVELS) <= declared
    assert declared.isdisjoint(SUPPLY_RULE_LEVEL)

    actual = {**RULESET_LEVELS, **SUPPLY_RULE_LEVEL}
    for rule, level in actual.items():
        assert inject_defects.RULE_LEVEL.get(rule) == level, rule


def test_extra_columns_added_only_when_plan_uses_them(tmp_path):
    """替代料/装配状态列按需补列，且副本能被 EasyBOM 正常解析。"""
    from openpyxl import load_workbook

    board3 = OPENHW / "board3_132_lushan_k230.xlsx"
    m3 = inject_defects.inject(board3, tmp_path)
    ws3 = load_workbook(tmp_path / m3["output_xlsx"], data_only=True).active
    headers3 = [c.value for c in ws3[1]]
    assert "装配状态" in headers3

    board5 = OPENHW / "board5_317_x86_mainboard.xlsx"
    m5 = inject_defects.inject(board5, tmp_path)
    ws5 = load_workbook(tmp_path / m5["output_xlsx"], data_only=True).active
    headers5 = [c.value for c in ws5[1]]
    assert "替代料" in headers5

    b5 = load_bom(tmp_path / m5["output_xlsx"])
    r790 = [i for i in b5 if "R790" in i.designators][0]
    assert r790.alternative == "RC0402FR-0727KL"
