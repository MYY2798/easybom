"""文档缺口规则的离线回归：装配状态/替代料/参数缺失/极性备注/系列名料号。

这些用例只构造 BOM 文本内存对象或临时 CSV，不依赖 EDA 工程、坐标文件或在线接口。
"""
from pathlib import Path

from easybom.io import load_bom
from easybom.model import BomItem
from easybom.rules import audit_items

ROOT = Path(__file__).resolve().parent.parent


def _item(designators, **kwargs):
    base = dict(
        designators=list(designators),
        comment="",
        value="",
        footprint="",
        manufacturer="",
        mpn="",
        supplier_pn="",
        quantity=1,
        category="",
    )
    base.update(kwargs)
    return BomItem(**base)


def _rules(items):
    return {issue.rule for issue in audit_items(items)}


# ---------- 装配状态 ----------

def test_dnp_row_is_exempt_from_quantity_checks():
    # DNP 行数量为 0：只记 dnp_marked 提示，不再误报数量非法或数量与位号不符。
    item = _item(["C1"], comment="10uF", value="10uF", footprint="C0805",
                 category="电容", quantity=0, assembly_status="dnp")
    rules = _rules([item])
    assert "dnp_marked" in rules
    assert "quantity_invalid" not in rules
    assert "zero_qty_unmarked" not in rules
    assert "quantity_ref_mismatch" not in rules


def test_optional_row_is_exempt_from_quantity_match():
    # 选装行数量与位号数不一致也不告警，由装配变体决定是否贴装。
    item = _item(["R1", "R2"], comment="10kΩ", value="10kΩ", footprint="R0402",
                 category="电阻", quantity=0, assembly_status="optional")
    rules = _rules([item])
    assert "dnp_marked" in rules
    assert "quantity_ref_mismatch" not in rules


def test_zero_qty_without_status_flagged():
    # 数量 0 但没标 DNP/选装：提示人工确认是漏贴还是禁贴。
    item = _item(["C1"], comment="10uF", value="10uF", footprint="C0805",
                 category="电容", quantity=0)
    rules = _rules([item])
    assert "zero_qty_unmarked" in rules
    assert "dnp_marked" not in rules


def test_negative_quantity_still_invalid():
    # 负数数量仍属非法 Error；DNP 应标注状态而不是填负数。
    item = _item(["R1"], comment="10kΩ", value="10kΩ", footprint="R0402",
                 category="电阻", quantity=-1)
    rules = _rules([item])
    assert "quantity_invalid" in rules


# ---------- 替代料 ----------

def test_alternative_without_condition_flagged():
    item = _item(["U1"], value="STM32F103C8T6", footprint="LQFP48",
                 category="集成电路/模块", mpn="STM32F103C8T6",
                 alternative="GD32F103CBT6")
    assert "alternative_missing_condition" in _rules([item])


def test_alternative_with_approval_note_not_flagged():
    item = _item(["U1"], value="STM32F103C8T6", footprint="LQFP48",
                 category="集成电路/模块", mpn="STM32F103C8T6",
                 comment="替代料 GD32 已工程批准，参数等效",
                 alternative="GD32F103CBT6")
    assert "alternative_missing_condition" not in _rules([item])


# ---------- 关键参数缺失（仅无料号、靠描述采购的行）----------

def test_resistor_without_mpn_and_spec_flagged():
    item = _item(["R1"], comment="10kΩ", value="10kΩ", footprint="R0402",
                 category="电阻")
    assert "param_spec_missing" in _rules([item])


def test_resistor_with_tolerance_not_flagged():
    item = _item(["R1"], comment="10kΩ 1%", value="10kΩ", footprint="R0402",
                 category="电阻")
    assert "param_spec_missing" not in _rules([item])


def test_capacitor_without_voltage_flagged():
    item = _item(["C1"], comment="10uF", value="10uF", footprint="C0805",
                 category="电容")
    assert "param_spec_missing" in _rules([item])


def test_capacitor_with_voltage_not_flagged():
    item = _item(["C1"], comment="10uF 25V", value="10uF", footprint="C0805",
                 category="电容")
    assert "param_spec_missing" not in _rules([item])


def test_capacitor_subtype_without_voltage_flagged():
    # 电容族子类（钽/电解/薄膜）同样按电容检查耐压，子类不能绕过参数完整性提示。
    item = _item(["C1"], comment="10uF 钽电容", value="10uF", footprint="CASE-A",
                 category="钽电容")
    assert "param_spec_missing" in _rules([item])


def test_passive_with_full_mpn_not_flagged_for_spec():
    # 有完整制造商料号时参数由料号承载，不再强制描述补精度/耐压，避免刷屏。
    item = _item(["R1"], comment="10kΩ", value="10kΩ", footprint="R0402",
                 category="电阻", mpn="RC0603-10K")
    assert "param_spec_missing" not in _rules([item])


# ---------- 极性备注 ----------

def test_diode_without_polarity_note_flagged():
    item = _item(["D1"], comment="SS34", value="SS34", footprint="SOD-123",
                 category="二极管")
    assert "polarity_note_missing" in _rules([item])


def test_diode_with_polarity_note_not_flagged():
    item = _item(["D1"], comment="SS34 注意负极对齐丝印", value="SS34",
                 footprint="SOD-123", category="二极管")
    assert "polarity_note_missing" not in _rules([item])


def test_electrolytic_capacitor_flagged_but_mlcc_not():
    electrolytic = _item(["C1"], comment="100uF 电解电容", value="100uF",
                         footprint="C0805", category="电容")
    assert "polarity_note_missing" in _rules([electrolytic])

    ceramic = _item(["C2"], comment="100nF", value="100nF", footprint="C0402",
                    category="电容")
    assert "polarity_note_missing" not in _rules([ceramic])


def test_subtype_polarity_split():
    # TVS/ESD 保护管与钽电容有极性，缺极性备注应提示；压敏、薄膜电容、MOSFET 无极性，不提示。
    tvs = _item(["D2"], comment="ESD TVS 5V", value="5V", footprint="SOD-323",
                category="TVS/ESD 保护管")
    assert "polarity_note_missing" in _rules([tvs])

    tantalum = _item(["C3"], comment="10uF 钽电容", value="10uF", footprint="CASE-A",
                     category="钽电容")
    assert "polarity_note_missing" in _rules([tantalum])

    varistor = _item(["RV1"], comment="压敏电阻 5D471K", value="471K", footprint="RAD-5",
                     category="压敏电阻")
    assert "polarity_note_missing" not in _rules([varistor])

    film = _item(["C4"], comment="100nF CBB 薄膜", value="100nF", footprint="RAD-5",
                 category="薄膜电容")
    assert "polarity_note_missing" not in _rules([film])

    mosfet = _item(["Q1"], comment="MOSFET AO3400", value="AO3400", footprint="SOT-23",
                   category="MOSFET 场效应管")
    assert "polarity_note_missing" not in _rules([mosfet])


# ---------- 料号疑似系列名 ----------

def test_series_only_mpn_flagged():
    item = _item(["R1"], comment="10kΩ", value="10kΩ", footprint="R0402",
                 category="电阻", mpn="RES")
    assert "mpn_series_only" in _rules([item])


def test_full_order_code_not_flagged():
    item = _item(["R1"], comment="10kΩ", value="10kΩ", footprint="R0402",
                 category="电阻", mpn="RC0603-10K")
    assert "mpn_series_only" not in _rules([item])


# ---------- 表头读取：装配状态列与替代料列 ----------

def test_io_reads_assembly_status_and_alternative(tmp_path):
    bom = tmp_path / "gap.csv"
    bom.write_text(
        "位号,备注,值,封装,制造商,料号,替代料,装配状态,数量,分类\n"
        "R1,10kΩ,10kΩ,0603,,RC-1,RES-ALT,DNP,0,电阻\n"
        "C1,选装,100nF,0603,,,CAP-ALT,,1,电容\n",
        encoding="utf-8-sig",
    )
    items = load_bom(bom)
    by_ref = {item.designators[0]: item for item in items}

    assert by_ref["R1"].assembly_status == "dnp"
    assert by_ref["R1"].alternative == "RES-ALT"
    # 备注列写“选装”也应识别为 optional。
    assert by_ref["C1"].assembly_status == "optional"
    assert by_ref["C1"].alternative == "CAP-ALT"


# ---------- 收窄边界：避免把连接器/测试点/跳线误判为极性或缺参数 ----------

def test_nc_exact_marked_as_dnp_and_exempt():
    # 备注精确为 NC：识别为 dnp，数量 1 也记变体提示，不再报参数缺失或极性。
    item = _item(["R99"], comment="NC", value="", footprint="R0402",
                 category="电阻", quantity=1, assembly_status="dnp")
    rules = _rules([item])
    assert "dnp_marked" in rules
    assert "param_spec_missing" not in rules
    assert "polarity_note_missing" not in rules


def test_test_point_with_led_network_name_not_polarity():
    # 测试点网络名里带 LED 字样，封装为 test-point，不应按极性器件提示。
    item = _item(["TP25"], comment="LED_DET", footprint="TEST-POINT-1.0",
                 category="测试点")
    assert "polarity_note_missing" not in _rules([item])


def test_rj45_connector_not_polarity():
    # RJ45 网口/连接器：即便描述里出现 LED，也不按二极管极性提示。
    item = _item(["LAN1"], comment="RJ45 with LED", footprint="RJ45-SMD",
                 category="连接器")
    assert "polarity_note_missing" not in _rules([item])


def test_zero_ohm_jumper_not_flagged_missing_param():
    # 0Ω 跳线/短接片：不报电阻阻值参数缺失。
    item = _item(["PR26"], comment="0Ω", value="0Ω", footprint="SHORT-0603",
                 category="电阻", mpn="")
    assert "param_spec_missing" not in _rules([item])


def test_dnp_row_with_quantity_one_still_recorded():
    # 放宽后：只要标注 DNP/选装，数量为 1 同样记一条变体 Info。
    item = _item(["C9"], comment="10uF", value="10uF", footprint="C0805",
                 category="电容", quantity=1, assembly_status="dnp")
    assert "dnp_marked" in _rules([item])



# ---------- 电感/电阻参数标准化（R/C/L 交叉核对基础） ----------

def test_inductor_comment_value_units_are_normalized():
    same = _item(["L1"], comment="10uH", value="10000nH", footprint="IND-0603",
                 category="电感", mpn="IND-10U")
    assert "comment_value_mismatch" not in _rules([same])
    # 4R7 这种 R 位小数写法在电感里表示 4.7uH，等价于 4700nH
    r_notation = _item(["L2"], comment="4R7", value="4.7uH", footprint="IND-0603",
                       category="电感", mpn="IND-4U7")
    assert "comment_value_mismatch" not in _rules([r_notation])


def test_inductor_comment_value_reports_real_mismatch():
    mismatch = _item(["L3"], comment="10uH", value="4.7uH", footprint="IND-0603",
                     category="电感", mpn="IND-10U")
    assert "comment_value_mismatch" in _rules([mismatch])


def test_resistor_r_notation_is_equivalent_to_decimal_ohm():
    same = _item(["R1"], comment="4R7", value="4.7Ω", footprint="R0603",
                 category="电阻", mpn="RES-4R7")
    assert "comment_value_mismatch" not in _rules([same])
    mismatch = _item(["R2"], comment="4R7", value="47Ω", footprint="R0603",
                     category="电阻", mpn="RES-4R7")
    assert "comment_value_mismatch" in _rules([mismatch])
