"""桥接层离线单测：路径匹配、跨页去重合并与 CSV 回写。

这些用例不启动 EDA、不调用 CLI，只验证 bridge 内的纯函数逻辑。
"""
from pathlib import Path

from easybom.bridge import (
    _merge_page_items,
    _norm_path,
    _write_bom_csv,
    load_projects_bom,
)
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


def test_load_projects_serial_isolates_failed_project(tmp_path):
    """多工程串行：第二个工程失败应被隔离，不影响第一、第三个工程。"""
    projects = ["board_a.eprj3", "board_b.eprj3", "board_c.eprj3"]
    received_paths: List[str] = []

    def fake_loader(path, out_csv):
        received_paths.append(str(out_csv))
        if Path(path).stem == "board_b":
            raise RuntimeError("工程打开失败")
        return [_item(["R1"], mpn=f"P-{Path(path).stem}", quantity=1)], {"itemCount": 1}

    results, evidences = load_projects_bom(projects, output_dir=tmp_path, loader=fake_loader)

    # 成功工程进 results，失败工程不进；evidences 保持原始顺序。
    assert set(results) == {"board_a.eprj3", "board_c.eprj3"}
    assert [record["projectPath"] for record in evidences] == projects
    assert [record["ok"] for record in evidences] == [True, False, True]
    assert evidences[1]["error"].startswith("RuntimeError")
    assert evidences[1]["itemCount"] == 0
    # 每个工程都拿到了按工程名隔离的独立输出路径。
    assert len(received_paths) == 3
    assert "board_a" in received_paths[0]
    assert "board_c" in received_paths[2]


def test_load_projects_default_loader_is_load_project_bom():
    """未注入回调时，默认 loader 应指向真实的单工程加载函数。"""
    import easybom.bridge as bridge

    results, evidences = load_projects_bom([], loader=bridge.load_project_bom)
    assert results == {}
    assert evidences == []
