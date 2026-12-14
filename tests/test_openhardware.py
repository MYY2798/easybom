"""嘉立创开源平台导出的 XLSX BOM 兼容测试。

平台 BOM 表头为 Name / Designator / Footprint / Quantity /
Manufacturer Part / Manufacturer / Supplier / Supplier Part；
Name 列承载器件名称/型号，需映射到内部 comment 字段。
"""
from pathlib import Path

from easybom.io import load_bom

ROOT = Path(__file__).resolve().parent.parent
OPENHW = ROOT / "cases" / "openhardware"

# 归档文件名 -> 期望物料种类数（平台 BOM 数据行，不含表头）
EXPECTED = {
    "board1_16_bluetooth_ai_robot.xlsx": 16,
    "board2_76_taishan1f_core.xlsx": 76,
    "board3_132_lushan_k230.xlsx": 132,
    "board4_193_taishan3m_rk3576.xlsx": 193,
    "board5_317_x86_mainboard.xlsx": 317,
}


def test_openhardware_xlsx_row_counts():
    for name, expected in EXPECTED.items():
        items = load_bom(OPENHW / name)
        assert len(items) == expected, f"{name} 解析行数不符"


def test_platform_name_header_maps_to_comment():
    items = load_bom(OPENHW / "board1_16_bluetooth_ai_robot.xlsx")
    first = items[0]
    # 平台 Name 列应进入 comment，位号来自 Designator 列
    assert first.designators == ["SW1"]
    assert first.comment == "SK12D07VG5"
    assert first.footprint  # 封装列已识别


def test_all_openhardware_items_have_designator():
    for name in EXPECTED:
        items = load_bom(OPENHW / name)
        assert all(item.designators for item in items), f"{name} 存在无位号行"
