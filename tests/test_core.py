from pathlib import Path

import pytest

from easybom.checklist import build_checklist_csv
from easybom.cli import main
from easybom.diff import diff_items
from easybom.io import load_bom
from easybom.model import BomItem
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
    # C1 数量为 0 且未标注 DNP/选装，走零数量未标注状态告警，而非数量非法 Error。
    assert "zero_qty_unmarked" in rules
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


def test_load_utf16_tab_bom(tmp_path):
    # 兼容 EDA 客户端导出的 UTF-16 BOM + Tab 分隔 BOM 文件。
    bom = tmp_path / "eda_export.csv"
    text = (
        "No.\tQuantity\tComment\tDesignator\tFootprint\tValue\t"
        "Manufacturer Part\tManufacturer\tSupplier Part\tSupplier\n"
        "1\t1\t10kΩ\tR1\t0603\t10kΩ\tRC0603-10K\tACME\tC123\tLCSC\n"
    )
    bom.write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))
    items = load_bom(bom)
    assert len(items) == 1
    assert items[0].designators == ["R1"]
    assert items[0].mpn == "RC0603-10K"


def test_real_bom_rules_catch_placeholder_and_mismatch():
    items = [
        BomItem(
            designators=["Q1", "Q2"],
            comment="{Manufacturer Part!}",
            value="",
            footprint="S8550P_TO-92",
            category="三极管",
            quantity=2,
        ),
        BomItem(
            designators=["R1"],
            comment="1K",
            value="10kΩ",
            footprint="Res_1/4W",
            mpn="",
            category="电阻",
            quantity=3,
        ),
    ]
    issues = audit_items(items)
    rules = {issue.rule for issue in issues}
    assert "unresolved_placeholder" in rules
    assert "comment_value_mismatch" in rules
    # 该行既无制造商料号也无供应商编号，归到“没有任何可采购料号”（Warning）。
    assert "purchase_key_missing" in rules


def test_new_rules_catch_part_and_designator_issues():
    items = [
        # 数量 2 与 3 个位号不一致
        BomItem(designators=["R1", "R2", "R3"], comment="10kΩ", footprint="R0402",
                mpn="RES-A", category="电阻", quantity=2),
        # 同料号、同封装族拆成两行，可合并
        BomItem(designators=["C1"], comment="100nF", footprint="C0402",
                mpn="CAP-A", category="电容", quantity=1),
        BomItem(designators=["C2"], comment="100nF", footprint="C0402_2",
                mpn="CAP-A", category="电容", quantity=1),
        # 前缀 U（集成电路）却挂电容参数
        BomItem(designators=["U1"], comment="10nF", footprint="CAP-TH",
                mpn="CAP-B", quantity=1),
        # 同料号出现在不同封装族
        BomItem(designators=["D1"], comment="SS34", footprint="SOD-123",
                mpn="DIO-X", category="二极管", quantity=1),
        BomItem(designators=["D2"], comment="SS34", footprint="DO-214",
                mpn="DIO-X", category="二极管", quantity=1),
        # 非法位号：含连字符
        BomItem(designators=["R-1"], comment="10kΩ", footprint="R0402",
                mpn="RES-B", category="电阻", quantity=1),
    ]
    rules = {issue.rule for issue in audit_items(items)}
    assert "quantity_ref_mismatch" in rules
    assert "duplicate_part_row" in rules
    assert "designator_prefix_mismatch" in rules
    assert "mpn_conflict" in rules
    assert "invalid_designator" in rules


def test_checklist_csv_contains_basic_fields():
    items = [
        BomItem(
            designators=["R1"],
            comment="10k",
            value="10kΩ",
            footprint="0603",
            mpn="RES-0603-10K",
            supplier_pn="C123",
            category="电阻",
            quantity=1,
        )
    ]
    csv_text = build_checklist_csv(items)
    assert "位号" in csv_text
    assert "供应商料号" in csv_text
    assert "R1" in csv_text
    assert "C123" in csv_text


def test_cli_audit_writes_report(tmp_path):
    output = tmp_path / "report.md"
    exit_code = main(["audit", str(CASES / "problem_board.csv"), "-o", str(output)])
    assert exit_code == 0
    text = output.read_text(encoding="utf-8")
    assert "EasyBOM 物料审计报告" in text
    assert "duplicate_designator" in text


def test_quantity_unparseable_flagged_but_blank_not():
    # 数量列填了文字（解析失败）应提示；真正留空不触发该规则。
    bad = BomItem(designators=["R1"], comment="10kΩ", footprint="R0402",
                  quantity=None, quantity_raw="ABC", category="电阻")
    issues = audit_items([bad])
    assert "quantity_unparseable" in {i.rule for i in issues}

    blank = BomItem(designators=["R2"], comment="10kΩ", footprint="R0402",
                    quantity=None, quantity_raw="", category="电阻")
    blank_issues = audit_items([blank])
    assert "quantity_unparseable" not in {i.rule for i in blank_issues}


def test_designator_gap_lists_all_missing_refs():
    # 跳号位号不再截断到前 10 条：R1..R23 只留奇数，缺失的 11 个偶数应全部列出。
    designators = [f"R{n}" for n in range(1, 24, 2)]
    items = [
        BomItem(designators=designators, comment="10kΩ", value="10kΩ",
                footprint="R0402", mpn="RES-A", category="电阻", quantity=len(designators)),
    ]
    gap = next(issue for issue in audit_items(items) if issue.rule == "designator_gap")
    missing = {f"R{n}" for n in range(2, 23, 2)}
    assert set(gap.designators) == missing
    assert "R22" in gap.message  # 旧逻辑截断到 10 条时不会出现 R22


def test_group_issues_aggregates_by_rule():
    from easybom.rules import AuditIssue, group_issues

    issues = [
        AuditIssue(level="Warning", rule="missing_footprint", designators=["R1"],
                   message="缺少封装信息。", suggestion="补封装", row_number=2),
        AuditIssue(level="Warning", rule="missing_footprint", designators=["C2"],
                   message="缺少封装信息。", suggestion="补封装", row_number=5),
        AuditIssue(level="Error", rule="duplicate_designator", designators=["R1"],
                   message="位号 R1 重复出现。", suggestion="合并", row_number=3),
    ]
    groups = {g.rule: g for g in group_issues(issues)}
    assert groups["missing_footprint"].count == 2
    assert groups["missing_footprint"].designators == ["C2", "R1"]  # 自然序，前缀 C 先于 R
    assert groups["missing_footprint"].row_numbers == [2, 5]
    assert groups["duplicate_designator"].count == 1


def test_passive_value_equivalence():
    from easybom.rules import (
        _parse_capacitor,
        _parse_resistor,
        _passive_canonical,
        _passive_equivalent,
    )

    # 电阻：k/Ω/三位数码法/纯欧姆 写法应归一到同一欧姆值
    assert _parse_resistor("10k") == 10_000
    assert _parse_resistor("10kΩ") == 10_000
    assert _parse_resistor("103") == 10_000
    assert _parse_resistor("10000Ω") == 10_000
    # 电容：nF/uF/pF/三位数码法 应归一到同一法拉值（浮点尾差用近似比较）
    assert _parse_capacitor("100nF") == pytest.approx(100e-9)
    assert _parse_capacitor("0.1uF") == pytest.approx(100e-9)
    assert _parse_capacitor("104") == pytest.approx(100e-9)

    # 写法不同但数值等价 -> 等价；1K(1000Ω) 与 10kΩ(10000Ω) 不等价
    assert _passive_equivalent("10k", "10kΩ", "电阻")
    assert _passive_equivalent("100nF", "0.1uF", "电容")
    assert not _passive_equivalent("1K", "10kΩ", "电阻")
    # 类别不明时不猜，返回 None
    assert _passive_canonical("10k", "") is None


def test_mismatch_ignores_unit_equivalent_passive():
    # 10k 与 10kΩ、100nF 与 0.1uF 仅单位/写法不同，不应报 comment/value 不一致。
    items = [
        BomItem(designators=["R1"], comment="10k", value="10kΩ", footprint="R0402",
                mpn="RES-A", category="电阻", quantity=1),
        BomItem(designators=["C1"], comment="100nF", value="0.1uF", footprint="C0402",
                mpn="CAP-A", category="电容", quantity=1),
    ]
    rules = {issue.rule for issue in audit_items(items)}
    assert "comment_value_mismatch" not in rules


def test_footprint_category_mismatch_flags_swap_only():
    items = [
        # 电阻挂在电感封装族 IND-* 上 -> 报封装类别矛盾（强信号封装族）
        BomItem(designators=["R1"], comment="10kΩ", footprint="IND-4X4",
                mpn="RES-A", category="电阻", quantity=1),
        # 电感挂在电容封装族 CAP-* 上 -> 报
        BomItem(designators=["L1"], comment="10uH", footprint="CAP-1206",
                mpn="IND-A", category="电感", quantity=1),
        # 封装与类别一致 -> 不报
        BomItem(designators=["R2"], comment="10kΩ", footprint="R0603",
                mpn="RES-B", category="电阻", quantity=1),
        # SOT 封装被三极管/二极管/逻辑 IC 共用，IC 挂 SOT 不判矛盾
        BomItem(designators=["U1"], comment="SN74LVC1G14", footprint="SOT-23-5",
                mpn="IC-A", category="集成电路/模块", quantity=1),
        # 钽电容（电容族子类）挂电容码封装 C0805：归一到电容族，不判矛盾
        BomItem(designators=["C3"], comment="10uF 钽电容", footprint="C0805",
                mpn="CAP-T", category="钽电容", quantity=1),
        # 嘉立创工程常见写法：电容沿用 R0402 命名。尺寸一致、焊盘一致，
        # 不能按“封装与类别矛盾”报，否则真实样板会刷出上千条误报。
        BomItem(designators=["C9"], comment="680pF", footprint="R0402",
                mpn="CAP-B", category="电容", quantity=1),
    ]
    flagged = {
        issue.designators[0]: issue.rule
        for issue in audit_items(items)
        if issue.rule == "footprint_category_mismatch"
    }
    assert set(flagged) == {"R1", "L1"}


def test_xlsx_reads_all_sheets(tmp_path):
    # 多工作表 BOM：各 sheet 独立识别表头后合并，中英文表头都能映射。
    from openpyxl import Workbook

    wb = Workbook()
    ws1 = wb.active
    ws1.title = "power"
    ws1.append(["Designator", "Comment", "Footprint", "Quantity"])
    ws1.append(["R1", "10k", "R0402", 1])
    ws2 = wb.create_sheet("io")
    ws2.append(["位号", "备注", "封装", "数量"])
    ws2.append(["C1", "100nF", "C0402", 2])
    path = tmp_path / "multi.xlsx"
    wb.save(path)

    items = load_bom(path)
    assert len(items) == 2
    assert {item.designators[0] for item in items} == {"R1", "C1"}
