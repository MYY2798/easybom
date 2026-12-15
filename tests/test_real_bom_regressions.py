"""回归：46 块真实开源样板里暴露出来的解析与误报问题。

每条用例都对应一个“真实 BOM 上确实出现过”的写法，改规则时先跑这里，
避免为了压误报把真问题也一起放过。
"""
from __future__ import annotations

from pathlib import Path

from easybom.io import load_bom
from easybom.rules import audit_items, group_issues

HEADER = "位号,数量,备注,封装,值,制造商料号,供应商料号\n"


def _load(tmp_path: Path, rows: list[str], name: str = "bom.csv"):
    path = tmp_path / name
    path.write_text(HEADER + "\n".join(rows) + "\n", encoding="utf-8")
    return load_bom(path)


def _rules(items) -> set[str]:
    return {issue.rule for issue in audit_items(items)}


def test_nc_marker_in_designator_is_status_not_ref(tmp_path):
    # U4(NC) 是“U4 不贴”，不是位号格式非法；NC1 是未连接占位，不能算进位号数。
    items = _load(tmp_path, [
        "U4(NC),1,10uF,0603,10uF,CL10A106,C1",
        '"R1,R1,NC1",1,10kΩ,0603,10kΩ,RC0603,C2',
    ])
    by_ref = {it.designators[0]: it for it in items}
    assert by_ref["U4"].assembly_status == "dnp"
    assert by_ref["R1"].designators == ["R1"]        # 同行重复位号去重
    assert by_ref["R1"].assembly_status == ""        # 整行不因 NC1 被判成不贴
    rules = _rules(items)
    assert "invalid_designator" not in rules
    assert "duplicate_designator" not in rules
    assert "quantity_ref_mismatch" not in rules


def test_nc_value_or_mpn_is_dnp_not_part_number(tmp_path):
    # 料号列/参数列写 NC 表示不装：不能当“料号疑似系列名”，也不能参与料号冲突。
    items = _load(tmp_path, [
        "R1,1,10kΩ,0603,10kΩ,NC,C1",
        "C2,1,SY8089AAAC,SOT-23-5,NC,SY8089AAAC,C2",
    ])
    rules = _rules(items)
    assert "mpn_series_only" not in rules
    assert "mpn_conflict" not in rules
    assert "comment_value_mismatch" not in rules   # 型号 vs NC 不是“备注写错”
    assert "dnp_marked" in rules
    assert all(it.assembly_status == "dnp" for it in items)


def test_status_suffix_inside_value_is_stripped(tmp_path):
    # 15kΩ(NC)：值要保留成 15kΩ，状态记成 DNP，否则同料号会被判成参数冲突。
    items = _load(tmp_path, [
        "R34,1,15kΩ(NC),R0402,15kΩ(NC),0402WGF1502TCE,C1",
        "R69,1,15kΩ,R0402,15kΩ,0402WGF1502TCE,C2",
    ])
    assert items[0].value == "15kΩ"
    assert items[0].assembly_status == "dnp"
    rules = _rules(items)
    assert "mpn_conflict" not in rules


def test_capacitor_value_wins_over_resistor_footprint(tmp_path):
    # 嘉立创生态里电容沿用 R0402 命名很常见：680pF 必须判成电容，
    # 不能再刷“位号前缀与类别不符”，也不能报“封装与类别矛盾”。
    items = _load(tmp_path, [
        '"C59,C60",2,680pF,R0402,680pF,0402B681K500NT,C1',
    ])
    assert items[0].category == "电容"
    rules = _rules(items)
    assert "designator_prefix_mismatch" not in rules
    assert "footprint_category_mismatch" not in rules


def test_sodimm_socket_is_not_diode(tmp_path):
    # SODIMM 是内存插槽，早期 ^sod 正则会把它判成二极管并误报极性未注明。
    items = _load(tmp_path, [
        "U8,1,SODIMM260-DDR4,SODIMMDDR4_260_0.5MM,,,",
    ])
    assert items[0].category != "二极管"
    assert "polarity_note_missing" not in _rules(items)


def test_missing_mpn_splits_info_and_warning(tmp_path):
    # 有立创编号=能下单，缺 MPN 只提示；两个编号都没有才是 Warning。
    items = _load(tmp_path, [
        "R1,1,10kΩ,0603,10kΩ,,C123",
        "R2,1,10kΩ,0603,10kΩ,,",
    ])
    issues = audit_items(items)
    rules = {issue.rule for issue in issues}
    assert "missing_manufacturer_pn" in rules      # R1
    assert "purchase_key_missing" in rules         # R2
    # 两档互斥：同一行不能既报“缺 MPN”又报“没有任何采购编号”
    assert [i.designators for i in issues if i.rule == "missing_manufacturer_pn"] == [["R1"]]
    assert [i.designators for i in issues if i.rule == "purchase_key_missing"] == [["R2"]]


def test_polarity_notes_are_grouped_per_board(tmp_path):
    # 每颗二极管各报一条会把 100+ 行提示淹掉；按板汇总成一条并列出位号。
    items = _load(tmp_path, [
        "D1,1,SS34,SOD-123,SS34,DIO-SS34,C1",
        "D2,1,SS34,SOD-123,SS34,DIO-SS34,C2",
        "D3,1,SS34 注意负极,SOD-123,SS34,DIO-SS34,C3",
    ])
    groups = {g.rule: g for g in group_issues(audit_items(items))}
    assert groups["polarity_note_missing"].count == 1
    assert groups["polarity_note_missing"].designators == ["D1", "D2"]


def test_same_mpn_across_library_naming_is_mergeable_not_conflict(tmp_path):
    # C0603 与 R0603 尺寸相同、焊盘相同，只是库命名不同：算可合并，不算封装冲突。
    items = _load(tmp_path, [
        "C113,1,10uF,C0603,10uF,CL10A106KP8NNNC,C1",
        "C169,1,10uF,R0603,10uF,CL10A106KP8NNNC,C2",
    ])
    rules = _rules(items)
    assert "duplicate_part_row" in rules
    assert "mpn_conflict" not in rules


def test_real_size_difference_still_conflicts(tmp_path):
    # 0402 与 0603 是真实尺寸差异，同料号必须报冲突。
    items = _load(tmp_path, [
        "C1,1,10uF,C0402,10uF,CL10A106KP8NNNC,C1",
        "C2,1,10uF,C0603,10uF,CL10A106KP8NNNC,C2",
    ])
    assert "mpn_conflict" in _rules(items)


def test_connector_variants_and_switch_words_do_not_nag(tmp_path):
    # 1) USB1 挂排针：连接器三个细分名同属一族，不该报前缀不符；
    # 2) 配电开关芯片、模拟开关是 IC，不是按键；
    # 3) X 前缀在国产图纸里常用来标 FPC 座，不该判成“晶振当连接器”。
    items = _load(tmp_path, [
        "USB1,1,2x10P 排针,HEADER-2X10,,,",
        "U2,1,USB 限流配电开关芯片,SOT-23-6,,,",
        "U135,1,模拟开关 RS2227XN,MSOP-10,,,",
        "X1,1,间距:0.5mm P数:18P 抽屉式上接,FPC-SMD_18P,,,",
    ])
    flagged = {i.designators[0] for i in audit_items(items) if i.rule == "designator_prefix_mismatch"}
    assert flagged == set()


def test_relay_and_buzzer_ask_for_drive_voltage(tmp_path):
    # 继电器/蜂鸣器最关键的可替换参数是线圈/额定电压，缺了要提示补。
    items = _load(tmp_path, [
        "K1,1,继电器 SRD-05VDC-SL-C,DIP-5,,",
        "BZ1,1,蜂鸣器 12mm,DIP-2,,",
    ])
    flagged = {i.designators[0] for i in audit_items(items) if i.rule == "param_spec_missing"}
    assert {"K1", "BZ1"} <= flagged