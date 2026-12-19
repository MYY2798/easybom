"""v0.6.7 第四轮评审任务 01/02 回归测试：
- 任务 01：CPL 坐标 ↔ 工程快照 PCB 坐标一致性（X/Y/旋转/层别、基准声明、单位换算、多板歧义、容差边界）。
- 任务 02：生产 CPL 坐标完整性（X/Y 必须同时存在且有限合法；0/负数合法；空值不能当 0；DNP 不误阻断）。
"""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from easybom.consistency import check_consistency
from easybom.cpl import (
    COORD_TOLERANCE_MM,
    ROTATION_TOLERANCE_DEG,
    compare_cpl_to_pcb,
    parse_cpl,
    snapshot_validation_summary,
)
from easybom.delivery import build_delivery_zip, check_delivery_package
from easybom.instances import normalize_snapshot
from easybom.model import BomItem
from easybom.preflight import preflight_bom

BASIS = {
    "system": "cartesian-2d",
    "frame": "board-absolute",
    "origin": "board-origin",
    "yAxis": "up",
    "rotationUnit": "deg",
    "rotationDirection": "ccw",
    "rotationConvention": "mod360",
    "layerConvention": "top-bottom",
    "unit": "mil",
    "unitSource": "lceda-pro-v4.1.128-measured",
}


def _pcb_comp(ref, x, y, rot=0, layer="Top"):
    return {"designator": ref, "x": x, "y": y, "rotation": rot, "layer": layer,
            "docName": "PCB", "docUuid": "u-pcb", "docId": "d1"}


def _raw_snapshot(boards):
    """boards: list of dict(name, comps, unit='mil', basis=True/False/override, pages=[])"""
    out_boards = []
    for i, b in enumerate(boards):
        basis = b.get("basis", True)
        pcb = {
            "docId": f"d{i}", "name": "PCB", "uuid": f"u{i}",
            "components": b["comps"],
        }
        unit = b.get("unit", "mil")
        if unit is not None:
            pcb["unit"] = unit
        if isinstance(basis, dict):
            pcb["coordinate"] = basis
        elif basis:
            pcb["coordinate"] = dict(BASIS, unit=unit or "mil")
        out_boards.append({
            "boardId": b.get("id", f"b{i}"), "name": b.get("name", f"Board{i}"),
            "pages": b.get("pages", []), "pcb": pcb,
        })
    return {"schemaVersion": "1.0", "projectId": "p1", "projectName": "测试工程",
            "variant": "STANDARD", "boards": out_boards}


def _boards(boards):
    return normalize_snapshot(_raw_snapshot(boards))["boards"]


def _cpl(tmp_path, rows, *, xunit="mm", yunit="mm", name="cpl.csv",
         layer=True, rotation=True, board=False, header_units=True):
    cols = ["Designator"]
    if board:
        cols.append("Board")
    if header_units and (xunit or yunit):
        cols += [f"Mid X ({xunit})" if xunit else "Mid X", f"Mid Y ({yunit})" if yunit else "Mid Y"]
    else:
        cols += ["Mid X", "Mid Y"]
    if layer:
        cols.append("Layer")
    if rotation:
        cols.append("Rotation")
    cols.append("Footprint")
    lines = [",".join(cols)]
    for row in rows:
        if isinstance(row, dict):
            vals = [row["ref"]]
            if board:
                vals.append(row.get("board", ""))
            vals += [row.get("x", ""), row.get("y", "")]
            if layer:
                vals.append(row.get("layer", "Top"))
            if rotation:
                vals.append(str(row.get("rot", 0)))
            vals.append(row.get("fp", "0603"))
        else:
            vals = row
        lines.append(",".join(str(v) for v in vals))
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return parse_cpl(path)


def _items():
    return [
        BomItem(designators=["R1"], value="10k", footprint="0603", quantity=1,
                mpn="RC0603FR-0710KL", supplier_pn="C25804"),
        BomItem(designators=["R2"], value="1k", footprint="0603", quantity=1,
                mpn="RC0603FR-071KL", supplier_pn="C21190"),
    ]


# ---------------------------------------------------------------------------
# 任务 01 核心比对：通过 / 失败 / 容差 / 旋转 / 层别 / 单位 / 基准 / 多板
# ---------------------------------------------------------------------------

def test_snapshot_cpl_passes_for_matching_mil_snapshot_and_mm_cpl(tmp_path):
    boards = _boards([{"name": "主板", "comps": [_pcb_comp("R1", 2374, -1965, 180)]}])
    cpl = _cpl(tmp_path, [{"ref": "R1", "x": "60.3000", "y": "-49.911", "rot": 180, "layer": "T"}])
    check = compare_cpl_to_pcb(boards, cpl)
    assert check["status"] == "PASSED"
    assert check["checked"] is True
    assert check["matched"] == 1 and check["mismatched"] == 0
    assert check["issues"] == []
    assert check["unit"] == {"snapshot": ["mil"], "cpl": {"x": "mm", "y": "mm"}}
    assert check["tolerance"]["positionMm"] == COORD_TOLERANCE_MM
    assert "F1 真实 EDA" in check["tolerance"]["source"]
    summary = snapshot_validation_summary(check)
    for key in ("status", "checked", "matched", "mismatched", "issues", "unit", "tolerance", "reason"):
        assert key in summary


def test_snapshot_cpl_detects_moved_component_and_blocks(tmp_path):
    # 真实 F2 场景：工程把 R1 从 2295 mil 移到 2374 mil（+79 mil ≈ 2.0066 mm），CPL 仍是旧坐标 58.293mm
    boards = _boards([{"name": "浇花", "comps": [_pcb_comp("R1", 2374, -1965, 180)]}])
    cpl = _cpl(tmp_path, [{"ref": "R1", "x": "58.293", "y": "-49.911", "rot": 180, "layer": "T"}])
    check = compare_cpl_to_pcb(boards, cpl)
    assert check["status"] == "FAILED"
    assert check["checked"] is True
    assert check["matched"] == 0 and check["mismatched"] == 1
    errs = [i for i in check["issues"] if i["code"] == "position_mismatch"]
    assert len(errs) == 1
    ev = errs[0]["evidence"]
    assert errs[0]["designator"] == "R1"
    assert ev["dxMm"] == pytest.approx(2.0066, abs=1e-3)
    assert ev["dyMm"] == pytest.approx(0.0, abs=1e-4)
    assert ev["toleranceMm"] == COORD_TOLERANCE_MM
    assert "R1" in check["reason"] and "容差" in check["reason"]


@pytest.mark.parametrize("offset,expect_status", [(0.05, "PASSED"), (0.051, "FAILED")])
def test_tolerance_boundary_005mm(tmp_path, offset, expect_status):
    mm_basis = dict(BASIS, unit="mm")
    boards = _boards([{"name": "B", "unit": "mm", "basis": mm_basis,
                       "comps": [_pcb_comp("R1", 10.0, -20.0, 0)]}])
    cpl = _cpl(tmp_path, [{"ref": "R1", "x": f"{10.0 + offset:.3f}", "y": "-20.000", "rot": 0}])
    check = compare_cpl_to_pcb(boards, cpl)
    assert check["status"] == expect_status


def test_rotation_compare_mod360_and_mismatch(tmp_path):
    # 0° 与 360° 等价；-90.00000000000001 与 270° 等价
    boards = _boards([{"name": "B", "comps": [
        _pcb_comp("R1", 2374, -1965, 0),
        _pcb_comp("R2", 2295, -1965, -90.00000000000001),
    ]}])
    cpl = _cpl(tmp_path, [
        {"ref": "R1", "x": "60.2996", "y": "-49.911", "rot": 360, "layer": "T"},
        {"ref": "R2", "x": "58.293", "y": "-49.911", "rot": 270, "layer": "T"},
    ])
    check = compare_cpl_to_pcb(boards, cpl)
    assert check["status"] == "PASSED", check["issues"]

    bad = _cpl(tmp_path, [{"ref": "R1", "x": "60.2996", "y": "-49.911", "rot": 180, "layer": "T"},
                          {"ref": "R2", "x": "58.293", "y": "-49.911", "rot": 270, "layer": "T"}],
               name="bad.csv")
    check_bad = compare_cpl_to_pcb(boards, bad)
    assert check_bad["status"] == "FAILED"
    rot = [i for i in check_bad["issues"] if i["code"] == "rotation_mismatch"]
    assert len(rot) == 1 and rot[0]["designator"] == "R1"
    assert rot[0]["evidence"]["diffDeg"] == pytest.approx(180.0)
    assert check_bad["tolerance"]["rotationDeg"] == ROTATION_TOLERANCE_DEG


def test_layer_mismatch_detected_and_top_t_equivalent(tmp_path):
    boards = _boards([{"name": "B", "comps": [_pcb_comp("R1", 2374, -1965, 0, "Top"),
                                              _pcb_comp("R2", 2295, -1965, 0, "Top")]}])
    ok_cpl = _cpl(tmp_path, [
        {"ref": "R1", "x": "60.2996", "y": "-49.911", "rot": 0, "layer": "T"},
        {"ref": "R2", "x": "58.293", "y": "-49.911", "rot": 0, "layer": "Top"},
    ])
    assert compare_cpl_to_pcb(boards, ok_cpl)["status"] == "PASSED"

    bad_cpl = _cpl(tmp_path, [
        {"ref": "R1", "x": "60.2996", "y": "-49.911", "rot": 0, "layer": "B"},
        {"ref": "R2", "x": "58.293", "y": "-49.911", "rot": 0, "layer": "T"},
    ], name="bad.csv")
    check = compare_cpl_to_pcb(boards, bad_cpl)
    assert check["status"] == "FAILED"
    layer = [i for i in check["issues"] if i["code"] == "layer_mismatch"]
    assert len(layer) == 1 and layer[0]["designator"] == "R1"
    assert layer[0]["evidence"]["pcbLayer"] == "Top"
    assert layer[0]["evidence"]["cplLayer"] == "Bottom"


def test_unit_conversion_mil_cpl_and_mm_snapshot(tmp_path):
    # 快照声明 mm，CPL 用 mil：同一物理位置换算后仍 PASS
    mm_basis = dict(BASIS, unit="mm")
    boards = _boards([{"name": "B", "unit": "mm", "basis": mm_basis,
                       "comps": [_pcb_comp("R1", 60.2996, -49.911, 90)]}])
    cpl_mil = _cpl(tmp_path, [{"ref": "R1", "x": "2374", "y": "-1965", "rot": 90}],
                   xunit="mil", yunit="mil")
    assert compare_cpl_to_pcb(boards, cpl_mil)["status"] == "PASSED"

    # 同一快照遇到 mm CPL 也 PASS
    cpl_mm = _cpl(tmp_path, [{"ref": "R1", "x": "60.2996", "y": "-49.911", "rot": 90}], name="mm.csv")
    assert compare_cpl_to_pcb(boards, cpl_mm)["status"] == "PASSED"


def test_inline_cell_units_are_not_guessed_by_magnitude(tmp_path):
    # 真实 EDA 导出形态：TSV，表头无单位、单元格带 mm（带引号）
    path = tmp_path / "real.tsv"
    path.write_text(
        'Designator\tMid X\tMid Y\tLayer\tRotation\tFootprint\n'
        '"R1"\t"60.2996mm"\t"-49.911mm"\t"T"\t"180"\t"0603"\n',
        encoding="utf-8",
    )
    cpl = parse_cpl(path)
    boards = _boards([{"name": "B", "comps": [_pcb_comp("R1", 2374, -1965, 180)]}])
    assert cpl.x_unit == "mm" and cpl.y_unit == "mm"
    assert compare_cpl_to_pcb(boards, cpl)["status"] == "PASSED"


def test_missing_or_incomplete_basis_is_unverified_not_passed(tmp_path):
    cpl = _cpl(tmp_path, [{"ref": "R1", "x": "60.2996", "y": "-49.911", "rot": 0}])
    # 1) 快照没有 unit/coordinate（旧快照）
    boards_plain = _boards([{"name": "B", "unit": None, "basis": False,
                             "comps": [_pcb_comp("R1", 2374, -1965, 0)]}])
    r1 = compare_cpl_to_pcb(boards_plain, cpl)
    assert r1["status"] == "UNVERIFIED" and r1["checked"] is False
    assert "UNVERIFIED" in r1["reason"]
    # 2) 只声明 unit 但没有坐标基准语义
    boards_unit_only = _boards([{"name": "B", "unit": "mil", "basis": False,
                                 "comps": [_pcb_comp("R1", 2374, -1965, 0)]}])
    r2 = compare_cpl_to_pcb(boards_unit_only, cpl)
    assert r2["status"] == "UNVERIFIED"
    assert "坐标基准" in r2["reason"]
    # 3) CPL 无单位：不能按数值大小猜单位
    boards_ok = _boards([{"name": "B", "comps": [_pcb_comp("R1", 2374, -1965, 0)]}])
    no_unit_cpl = _cpl(tmp_path, [{"ref": "R1", "x": "60.2996", "y": "-49.911", "rot": 0}],
                       xunit="", yunit="", header_units=False, name="nounit.csv")
    r3 = compare_cpl_to_pcb(boards_ok, no_unit_cpl)
    assert r3["status"] == "UNVERIFIED"
    assert "单位未确认" in r3["reason"]
    # 4) CPL X/Y 轴单位冲突
    conflict = tmp_path / "conflict.csv"
    conflict.write_text(
        "Designator,Mid X (mm),Mid Y (mil),Layer,Rotation\nR1,60.2996,-1965,Top,0\n",
        encoding="utf-8",
    )
    r4 = compare_cpl_to_pcb(boards_ok, parse_cpl(conflict))
    assert r4["status"] == "UNVERIFIED"
    # 5) 没有快照 or 没有 CPL → NOT_APPLICABLE（不得当作 PASSED）
    r5 = compare_cpl_to_pcb([], cpl)
    assert r5["status"] == "NOT_APPLICABLE"
    r6 = compare_cpl_to_pcb(boards_ok, None)
    assert r6["status"] == "NOT_APPLICABLE"


def test_multi_board_same_designator_not_silently_overridden(tmp_path):
    boards = _boards([
        {"name": "BoardA", "id": "bA", "comps": [_pcb_comp("R1", 100, 100, 0)]},
        {"name": "BoardB", "id": "bB", "comps": [_pcb_comp("R1", 500, 500, 0)]},
    ])
    # 不带板卡列：无法判断 R1 属于哪块板 → FAILED，不静默用某一块覆盖
    cpl_no_board = _cpl(tmp_path, [{"ref": "R1", "x": "2.54", "y": "2.54", "rot": 0}])
    check = compare_cpl_to_pcb(boards, cpl_no_board)
    assert check["status"] == "FAILED"
    errs = [i for i in check["issues"] if i["code"] == "ambiguous_designator"]
    assert len(errs) == 1 and errs[0]["designator"] == "R1"
    assert check["mismatched"] == 1 and check["matched"] == 0
    assert "BoardA" in check["reason"] and "BoardB" in check["reason"]

    # 带 Board 列指定 BoardB：BoardB 的 R1 在 500mil=12.7mm，应匹配并 PASS
    cpl_with_board = _cpl(tmp_path, [{"ref": "R1", "board": "BoardB", "x": "12.7", "y": "12.7", "rot": 0}],
                          board=True, name="withboard.csv")
    ok = compare_cpl_to_pcb(boards, cpl_with_board)
    assert ok["status"] == "PASSED", ok["issues"]
    assert ok["matched"] == 1


def test_missing_coordinate_or_rotation_is_not_silently_passed(tmp_path):
    boards = _boards([{"name": "B", "comps": [_pcb_comp("R1", 2374, -1965, 0)]}])
    # CPL Y 为空 / 非法文本 → FAILED，不允许空值当 0
    bad_coord = _cpl(tmp_path, [{"ref": "R1", "x": "60.2996", "y": "", "rot": 0}], name="empty.csv")
    r = compare_cpl_to_pcb(boards, bad_coord)
    assert r["status"] == "FAILED"
    assert any(i["code"] == "invalid_cpl_coordinate" for i in r["issues"])
    # 快照缺旋转 → UNVERIFIED（不是 PASSED）
    comp_no_rot = _pcb_comp("R1", 2374, -1965, 0)
    comp_no_rot.pop("rotation")
    boards_no_rot = _boards([{"name": "B", "comps": [comp_no_rot]}])
    cpl = _cpl(tmp_path, [{"ref": "R1", "x": "60.2996", "y": "-49.911", "rot": 0}])
    r2 = compare_cpl_to_pcb(boards_no_rot, cpl)
    assert r2["status"] == "UNVERIFIED"
    assert any(i["code"] == "missing_rotation" for i in r2["issues"])


# ---------------------------------------------------------------------------
# 任务 01 集成：一致性 / 预检 / 交付包 / 采购核对不被误清
# ---------------------------------------------------------------------------

def _snapshot_with_both(bad=False):
    comps = [_pcb_comp("R1", 2374, -1965, 180), _pcb_comp("R2", 2295, -1965, 0)]
    pages = [{"sheetId": "s1", "name": "原理图1", "uuid": "u-sch", "components": [
        {"designator": "R1", "value": "10k", "footprint": "0603"},
        {"designator": "R2", "value": "1k", "footprint": "0603"},
    ]}]
    return _raw_snapshot([{"name": "主板", "comps": comps, "pages": pages}])


def _cpl_matching(tmp_path, stale=False, name="cpl.csv"):
    rows = [
        {"ref": "R1", "x": "58.293" if stale else "60.2996", "y": "-49.911", "rot": 180, "layer": "T"},
        {"ref": "R2", "x": "58.293", "y": "-49.911", "rot": 0, "layer": "T"},
    ]
    return _cpl(tmp_path, rows, name=name)


def test_consistency_rule_passes_then_blocks_on_stale_cpl(tmp_path):
    items = _items()
    snap = _snapshot_with_both()
    cpl_ok = _cpl_matching(tmp_path)
    res_ok = check_consistency(items, snap, cpl_ok, None, profile="personal")
    assert res_ok["cplSnapshotValidation"]["status"] == "PASSED"
    assert "pcb_cpl_coordinate_mismatch" in res_ok["rulesEvaluated"]
    assert res_ok["conclusion"]["status"] != "BLOCKED"

    cpl_stale = _cpl_matching(tmp_path, stale=True, name="stale.csv")
    res_bad = check_consistency(items, snap, cpl_stale, None, profile="personal")
    assert res_bad["cplSnapshotValidation"]["status"] == "FAILED"
    assert res_bad["cplSnapshotValidation"]["mismatched"] == 1
    assert res_bad["conclusion"]["status"] == "BLOCKED"
    failed = {r["rule"] for r in res_bad["failedRules"]}
    assert "pcb_cpl_coordinate_mismatch" in failed
    issue = next(i for i in res_bad["issues"] if i["rule"] == "pcb_cpl_coordinate_mismatch")
    assert issue["designators"] == ["R1"]
    assert issue["level"] == "Error"
    assert issue["evidence"]["dxMm"] == pytest.approx(2.0066, abs=1e-3)


def test_preflight_blocks_stale_cpl_but_keeps_procurement_verification(tmp_path):
    items = _items()
    snap = _snapshot_with_both()
    cpl_stale = _cpl_matching(tmp_path, stale=True)
    verify = {"verificationId": "VF-KEEP-01", "summary": {"metrics": {}}, "parameters": [], "parameterChecks": []}
    pre_bad = preflight_bom(items, snapshot=snap, cpl=cpl_stale, verify_result=verify, profile="personal")
    assert pre_bad["cplSnapshotValidation"]["status"] == "FAILED"
    assert pre_bad["status"] == "BLOCKED"
    rules_block = {b.get("rule") for b in pre_bad["blockingItems"] if b.get("source") == "consistency"}
    assert "pcb_cpl_coordinate_mismatch" in rules_block
    # 要求：坐标不一致不能顺带清空仍然有效的采购核对结果
    assert pre_bad["procurement"]["available"] is True
    assert pre_bad["procurement"]["verificationId"] == "VF-KEEP-01"

    cpl_ok = _cpl_matching(tmp_path, name="ok.csv")
    pre_ok = preflight_bom(items, snapshot=snap, cpl=cpl_ok, verify_result=verify, profile="personal")
    assert pre_ok["cplSnapshotValidation"]["status"] == "PASSED"
    block_rules_ok = {b.get("rule") for b in pre_ok["blockingItems"] if b.get("source") == "consistency"}
    assert "pcb_cpl_coordinate_mismatch" not in block_rules_ok


def test_delivery_zip_blocks_stale_cpl_and_accepts_new_cpl(tmp_path):
    items = _items()
    snap = _snapshot_with_both()
    cpl_stale = _cpl_matching(tmp_path, stale=True)
    pre_bad = preflight_bom(items, snapshot=snap, cpl=cpl_stale, profile="personal")
    with pytest.raises(ValueError) as excinfo:
        build_delivery_zip(pre_bad, items, snapshot=snap, cpl=cpl_stale, mode="production")
    msg = str(excinfo.value)
    assert "cplSnapshotValidation=FAILED" in msg
    assert "R1" in msg and "2.0066" in msg

    cpl_ok = _cpl_matching(tmp_path, name="ok.csv")
    pre_ok = preflight_bom(items, snapshot=snap, cpl=cpl_ok, profile="personal")
    data, manifest = build_delivery_zip(pre_ok, items, snapshot=snap, cpl=cpl_ok, mode="production")
    assert manifest["cplValidation"]["ok"] is True
    snap_val = manifest["cplSnapshotValidation"]
    assert snap_val["status"] == "PASSED" and snap_val["checked"] is True
    assert snap_val["matched"] == 2 and snap_val["mismatched"] == 0
    assert snap_val["tolerance"]["positionMm"] == COORD_TOLERANCE_MM
    out_zip = tmp_path / "pkg.zip"
    out_zip.write_bytes(data)
    checked = check_delivery_package(out_zip)
    assert checked["ok"] is True, checked["errors"]
    assert checked["cplSnapshotValidation"]["status"] == "PASSED"


# ---------------------------------------------------------------------------
# 任务 02 生产坐标完整性
# ---------------------------------------------------------------------------

def _single_snapshot():
    return _raw_snapshot([{"name": "主板", "comps": [_pcb_comp("R1", 0, 0, 0)]}])


def _single_items():
    return [BomItem(designators=["R1"], value="10k", footprint="0603", quantity=1,
                    mpn="RC0603FR-0710KL", supplier_pn="C25804")]


@pytest.mark.parametrize("row,needle", [
    ({"ref": "R1", "x": "1.0", "y": "", "rot": 0}, "Y 轴为空"),
    ({"ref": "R1", "x": "", "y": "2.0", "rot": 0}, "X 轴为空"),
    ({"ref": "R1", "x": "", "y": "", "rot": 0}, "X 和 Y 都为空"),
    ({"ref": "R1", "x": "abc", "y": "2.0", "rot": 0}, "坐标"),
])
def test_production_cpl_coordinate_completeness_blocks_build(tmp_path, row, needle):
    items = _single_items()
    snap = _single_snapshot()
    cpl = _cpl(tmp_path, [row])
    pre = preflight_bom(items, snapshot=snap, cpl=cpl, profile="personal")
    with pytest.raises(ValueError) as excinfo:
        build_delivery_zip(pre, items, snapshot=snap, cpl=cpl, mode="production")
    assert "坐标不完整" in str(excinfo.value)
    assert needle in str(excinfo.value)


def test_legal_zero_negative_decimal_coordinates_build_and_pass_package_check(tmp_path):
    # 快照单位 mm、R1 在 (0, -1.25)；CPL 坐标 (0, -1.25) 合法：0 不被当作缺失、负数小数原样保留
    mm_basis = dict(BASIS, unit="mm")
    snap = _raw_snapshot([{"name": "主板", "unit": "mm", "basis": mm_basis,
                           "comps": [_pcb_comp("R1", 0, -1.25, 0)]}])
    items = _single_items()
    cpl = _cpl(tmp_path, [{"ref": "R1", "x": "0", "y": "-1.25", "rot": 0}])
    pre = preflight_bom(items, snapshot=snap, cpl=cpl, profile="personal")
    data, manifest = build_delivery_zip(pre, items, snapshot=snap, cpl=cpl, mode="production")
    assert manifest["cplValidation"]["ok"] is True
    assert manifest["cplSnapshotValidation"]["status"] == "PASSED"
    out = tmp_path / "zero.zip"
    out.write_bytes(data)
    assert check_delivery_package(out)["ok"] is True


def test_dnp_non_placed_row_without_coordinates_does_not_block(tmp_path):
    items = [
        BomItem(designators=["R1"], value="10k", footprint="0603", quantity=1,
                mpn="RC0603FR-0710KL", supplier_pn="C25804"),
        BomItem(designators=["R9"], value="10k", footprint="0603", quantity=1, assembly_status="dnp",
                mpn="RC0603FR-0710KL", supplier_pn="C25804"),
    ]
    snap = _raw_snapshot([{"name": "主板", "comps": [_pcb_comp("R1", 0, 0, 0), _pcb_comp("R9", 100, 0, 0)]}])
    cpl = _cpl(tmp_path, [
        {"ref": "R1", "x": "0", "y": "0", "rot": 0},
        {"ref": "R9", "x": "", "y": "", "rot": 0},
    ])
    # DNP 行会形成待确认装配提示（REVIEW）；按第六轮保守政策仅允许内部审计包，
    # 但 DNP 行的空坐标不应产生坐标 Error，坐标校验本身仍应为 PASSED。
    pre = preflight_bom(items, snapshot=snap, cpl=cpl, profile="personal", manual_review_approved=True)
    assert pre["cplSnapshotValidation"]["status"] == "PASSED", pre["cplSnapshotValidation"]
    assert pre["status"] == "REVIEW" and pre["productionEligible"] is False
    data, manifest = build_delivery_zip(pre, items, snapshot=snap, cpl=cpl, mode="internal")
    assert manifest["cplValidation"]["ok"] is True
    assert manifest["productionEligible"] is False and manifest["packageMode"] == "internal"
    out = tmp_path / "dnp.zip"
    out.write_bytes(data)
    checked = check_delivery_package(out)
    assert checked["ok"] is True, checked["errors"]
    assert checked["productionEligible"] is False


def _tamper_package_cpl(src_zip: Path, dst_zip: Path, new_cpl_text: str) -> None:
    """替换包内 CPL.csv 并同步 manifest.files 与 SHA256SUMS，使只有坐标完整性校验会失败。"""
    def _sha(b: bytes) -> str:
        return hashlib.sha256(b).hexdigest()

    with zipfile.ZipFile(src_zip, "r") as zf:
        entries = {i.filename: zf.read(i.filename) for i in zf.infolist() if not i.is_dir()}
    root = next((n.split("/", 1)[0] for n in entries if n.endswith("/manifest.json")), "")
    prefix = root + "/" if root else ""
    cpl_name = prefix + "02_贴片装配/CPL.csv"
    manifest_name = prefix + "manifest.json"
    sums_name = prefix + "SHA256SUMS.txt"
    entries[cpl_name] = new_cpl_text.encode("utf-8")
    manifest = json.loads(entries[manifest_name].decode("utf-8"))
    for item in manifest.get("files") or []:
        if item.get("path") == "02_贴片装配/CPL.csv":
            item["size"] = len(entries[cpl_name])
            item["sha256"] = _sha(entries[cpl_name])
    entries[manifest_name] = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    sum_lines = []
    for name in sorted(entries):
        if name == sums_name:
            continue
        rel = name[len(prefix):] if prefix else name
        sum_lines.append(f"{_sha(entries[name])}  {rel}")
    entries[sums_name] = ("\n".join(sum_lines) + "\n").encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(entries):
            zf.writestr(name, entries[name])
    dst_zip.write_bytes(buf.getvalue())


@pytest.mark.parametrize("new_row", [
    "R1,1.0,,Top,0,0603",      # 单轴被改空
    "R1,,,Top,0,0603",         # 两轴都被改空
    "R1,abc,2.0,Top,0,0603",   # 被改成非法文本
])
def test_package_check_reparses_cpl_and_catches_tampered_coordinates(tmp_path, new_row):
    items = _single_items()
    snap = _single_snapshot()
    cpl = _cpl(tmp_path, [{"ref": "R1", "x": "0", "y": "0", "rot": 0}])
    pre = preflight_bom(items, snapshot=snap, cpl=cpl, profile="personal")
    data, _ = build_delivery_zip(pre, items, snapshot=snap, cpl=cpl, mode="production")
    good = tmp_path / "good.zip"
    good.write_bytes(data)
    bad = tmp_path / "tampered.zip"
    _tamper_package_cpl(good, bad, "Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\n" + new_row + "\n")
    checked = check_delivery_package(bad)
    assert checked["ok"] is False
    assert any("交付包 CPL 第 2 行 R1 坐标不完整或非法" in e for e in checked["errors"]), checked["errors"]