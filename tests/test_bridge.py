"""桥接层离线单测：路径匹配、跨页去重合并与 CSV 回写。

这些用例不启动 EDA、不调用 CLI，只验证 bridge 内的纯函数逻辑。
"""
from pathlib import Path

from easybom.bridge import _merge_page_items, _norm_path, _write_bom_csv
from easybom.io import load_bom
from easybom.model import BomItem


def _item(designators, value="10kΩ", footprint="0603", mpn="", quantity=1, comment="", source_file=""):
    return BomItem(
        designators=list(designators),
        comment=comment,
        value=value,
        footprint=footprint,
        manufacturer="",
        mpn=mpn,
        supplier_pn="",
        quantity=quantity,
        category="电阻",
        unit_price=None,
        source_file=source_file,
        row_number=0,
        raw={},
    )


def test_norm_path_unifies_separator_and_case():
    assert _norm_path(r"C:\Users\myy\Desktop\工程.eprj3") == _norm_path(
        "c:/users/myy/desktop/工程.eprj3"
    )


def test_merge_deduplicates_same_designator_set():
    # 两页重复导出同一行 R1，位号集合相同，不应叠加数量或重复计数。
    page_a = ({"name": "主图"}, [_item(["R1"], mpn="C123", quantity=1)])
    page_b = ({"name": "P1"}, [_item(["R1"], mpn="C123", quantity=1)])
    merged = _merge_page_items([page_a, page_b])

    assert len(merged) == 1
    assert merged[0].designators == ["R1"]
    assert merged[0].quantity == 1


def test_merge_combines_same_parts_different_designators():
    # 同料号、不同位号分布在两页，归并位号并集，数量相加。
    page_a = ({"name": "主图"}, [_item(["R1"], mpn="C123", quantity=1, source_file="a.csv")])
    page_b = ({"name": "P1"}, [_item(["R2"], mpn="C123", quantity=1, source_file="b.csv")])
    merged = _merge_page_items([page_a, page_b])

    assert len(merged) == 1
    assert set(merged[0].designators) == {"R1", "R2"}
    assert merged[0].quantity == 2


def test_merge_keeps_separate_rows_within_same_page():
    # 同一页内同封装、无料号的不同阻值行不得被强行归并。
    page_a = ({"name": "主图"}, [
        _item(["R1", "R3"], value="10kΩ", footprint="Res_1/4W", quantity=1, source_file="a.csv"),
        _item(["R2"], value="10kΩ", footprint="Res_1/4W", quantity=1, source_file="a.csv"),
    ])
    merged = _merge_page_items([page_a])

    assert len(merged) == 2
    assert {tuple(sorted(i.designators)) for i in merged} == {("R1", "R3"), ("R2",)}


def test_write_bom_csv_round_trip(tmp_path):
    items = [_item(["R1", "R3"], value="10kΩ", mpn="C123", quantity=2, comment="1K")]
    csv_path = tmp_path / "bridge_bom.csv"
    _write_bom_csv(items, csv_path)

    loaded = load_bom(csv_path)
    assert len(loaded) == 1
    assert set(loaded[0].designators) == {"R1", "R3"}
    assert loaded[0].mpn == "C123"
    assert loaded[0].quantity == 2
