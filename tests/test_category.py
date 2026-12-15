"""分类推断回归：板号前缀、封装关键词与新增器件类别识别。"""
from easybom.model import infer_category, base_category


def test_resistor_with_board_prefix():
    # YR82 是带板号前缀的电阻，末尾核心字母 R 应归电阻；封装 R0402 也可佐证。
    assert infer_category(["YR82"], "4.7kΩ", "", "R0402") == "电阻"


def test_resistor_ohm_symbol_lowercase_compatible():
    # 文本进入分类前会被 lower()，大写 Ω(U+03A9) 会转成小写 ω；两种字形都必须识别为电阻。
    assert infer_category(["R1"], "510kΩ", "", "C0603") == "电阻"
    assert infer_category(["R1"], "10kω", "", "C0603") == "电阻"


def test_capacitor_with_board_prefix():
    assert infer_category(["YC13"], "1uF", "", "C0402") == "电容"


def test_ferrite_bead():
    assert infer_category(["FB23"], "FERRITE BEAD", "", "FB0603") == "磁珠"


def test_crystal():
    assert infer_category(["YY1"], "32.768kHz", "", "XTAL_CYLINDER_DH") == "晶振"


def test_connector_via_footprint_and_prefix():
    assert infer_category(["CN1"], "A1257WR-S-2P", "", "CONN-SMD_A1257").startswith("连接器")
    assert infer_category(["FPC1"], "FPC-05F-6PH20", "", "FPC-SMD_6P").startswith("连接器")
    assert infer_category(["USB1"], "TYPE-C 16PIN", "", "USB-C-SMD").startswith("连接器")
    # J 开头带后缀的位号（JCOM1、JFP1）按连接器处理；文本命中排针时归并为连接器/排针。
    assert infer_category(["JCOM1"], "210-92-05GB02", "", "PIN2X5").startswith("连接器")


def test_test_point():
    assert infer_category(["TP2"], "USB5V_IN+", "", "Test-Point-0.5mm") == "测试点"


def test_battery():
    assert infer_category(["BAT1"], "BH-123A-A1CJ002", "", "BAT-TH_BH-123A") == "电池"


def test_microphone():
    assert infer_category(["MIC1"], "GMI6050P-36db", "", "MIC-TH_BD6.0") == "麦克风"


def test_mechanical_part():
    assert infer_category(["SCREW1"], "M3螺丝", "", "M3螺丝") == "结构件"


def test_antenna():
    assert infer_category(["ANT1"], "CA-C03", "", "ANT-SMD_CA-C03") == "天线"


def test_unknown_returns_empty():
    # 冷僻前缀 + 中性文本，推断不出时返回空串，交由 missing_category 规则提示。
    assert infer_category(["Z9"], "MISC-01", "MISC-01", "MISC-01") == ""


def test_buzzer_not_misjudged_as_crystal():
    # 蜂鸣器用 kHz 标称频率，封装 buz- 前缀应判蜂鸣器，不能被频率正则误判为晶振。
    assert infer_category(["BUZZER1"], "4kHz", "", "BUZ-SMD_3P-L5.2-W5.2-P3.50-BR") == "蜂鸣器"


def test_pcie_and_m2_connector():
    # PCIe 插槽（3GIO）与 M.2/NGFF 插槽归连接器，末尾字母不能兜底成晶振/二极管。
    assert infer_category(["PCIEX1_1"], "3183-10200P1T", "", "3GIO_X1-20060619").startswith("连接器")
    assert infer_category(["PEX16_1"], "2EG78227-D2DL-4F", "", "3GIO_X16_AIR_KORTAK_AKL").startswith("连接器")
    assert infer_category(["SSD2"], "91302-67-067R2M", "", "SMD-NGFF-75P-M2-H3-LOTES").startswith("连接器")


def test_oled_is_module_not_led():
    # 真实工程（550W）暴露：封装名 OLED-TH 里含 "led" 子串，曾被误判成发光二极管。
    # OLED/LCD 属显示模组，应按集成电路/模块归类。
    assert infer_category(["U1"], "HS96L03W2C03", "", "OLED-TH_L27.8-W27.2-P2.54") == "集成电路/模块"


def test_real_led_still_led():
    # 排除 https:// 只针对 o+led，普通 LED 器件仍须判为发光二极管。
    assert infer_category(["LED1"], "WS2812B-4020", "", "LED-SMD_WS2812B-4020") == "发光二极管"
    assert infer_category(["D1"], "发光二极管 红", "", "LED0805") == "发光二极管"


# ---- 四类器件细分：电容 / 二极管 / 三极管 / 保险丝 ----

def test_capacitor_family_subtypes():
    # 钽电容、铝电解有极性；薄膜(CBB)与普通陶瓷 MLCC 无极性，文本介质关键词必须拆开识别。
    assert infer_category(["C1"], "10uF 钽电容 tantalum 10V", "", "") == "钽电容"
    assert infer_category(["C2"], "100uF 铝电解 electrolytic 16V", "", "") == "铝电解电容"
    assert infer_category(["C3"], "100nF CBB 薄膜", "", "") == "薄膜电容"
    # 只给容值/陶瓷封装，回退普通电容（父类）。
    assert infer_category(["C4"], "100nF", "", "C0603") == "电容"


def test_diode_family_subtypes():
    # TVS/ESD 是保护二极管，压敏是无极性保护件；普通整流/肖特基二极管回退父类。
    assert infer_category(["D2"], "ESD TVS 5V 保护", "", "") == "TVS/ESD 保护管"
    assert infer_category(["D3"], "压敏电阻 varistor", "", "") == "压敏电阻"
    assert infer_category(["D4"], "肖特基二极管 SS34", "", "SOD-123") == "二极管"


def test_transistor_family_subtypes():
    # 先判功率器件/场效应，最后回退普通双极型 BJT。
    assert infer_category(["Q2"], "MOSFET 场效应管 AO3400", "", "") == "MOSFET 场效应管"
    assert infer_category(["Q3"], "可控硅 晶闸管 SCR", "", "") == "IGBT/可控硅"
    assert infer_category(["Q4"], "NPN 三极管 S8050", "", "") == "三极管"


def test_fuse_family_subtypes():
    assert infer_category(["F2"], "自恢复保险丝 PPTC 0.5A", "", "") == "自恢复保险丝"
    assert infer_category(["F3"], "一次性保险丝 FUSE", "", "") == "保险丝"


def test_subtype_normalizes_to_base():
    # 子类归一到父类：规则做家族级比对（封装族/前缀矛盾）时靠它，不能被子类名误报。
    assert base_category("钽电容") == "电容"
    assert base_category("铝电解电容") == "电容"
    assert base_category("薄膜电容") == "电容"
    assert base_category("TVS/ESD 保护管") == "二极管"
    assert base_category("压敏电阻") == "二极管"
    assert base_category("MOSFET 场效应管") == "三极管"
    assert base_category("IGBT/可控硅") == "三极管"
    assert base_category("自恢复保险丝") == "保险丝"
    # 已是父类或空串时原样返回。
    assert base_category("电容") == "电容"
    assert base_category("") == ""