"""BOM ↔ 贴片坐标（CPL）一致性检查测试。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from easybom.cpl import (
    CplParseResult,
    CplRow,
    check_bom_cpl,
    classify_bom_item,
    map_cpl_headers,
    parse_cpl,
)
from easybom.model import BomItem


def _item(refs, footprint="R0402", category="电阻", status="", qty=None):
    return BomItem(
        designators=list(refs),
        comment="10kΩ",
        value="10kΩ",
        footprint=footprint,
        category=category,
        quantity=len(refs) if qty is None else qty,
        assembly_status=status,
    )


def _write_csv(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    return path


def test_map_cpl_headers_supports_multiple_vendor_names():
    mapping = map_cpl_headers(["Designator", "Mid X", "Mid Y", "Layer", "Rotation", "Footprint"])
    assert mapping["designator"] == 0
    assert mapping["x"] == 1 and mapping["y"] == 2
    assert mapping["layer"] == 3 and mapping["rotation"] == 4 and mapping["package"] == 5
    cn = map_cpl_headers(["位号", "X坐标(mm)", "Y坐标(mm)", "角度", "封装"])
    assert cn["designator"] == 0 and cn["x"] == 1 and cn["y"] == 2


def test_classify_bom_item_roles():
    assert classify_bom_item(_item(["R1"])) == "smt"
    assert classify_bom_item(_item(["R2"], status="dnp")) == "dnp"
    assert classify_bom_item(_item(["R3"], status="optional")) == "optional"
    assert classify_bom_item(_item(["R4"], qty=0)) == "zero_qty"
    assert classify_bom_item(_item(["C1"], footprint="DIP-8", category="电容")) == "through_hole"
    assert classify_bom_item(_item(["TP1"], category="测试点", footprint="TP")) == "test_or_mechanical"
    assert classify_bom_item(_item(["MH1"], footprint="M3", category="安装孔")) == "test_or_mechanical"


def test_parse_cpl_csv_and_xlsx(tmp_path):
    csv_path = _write_csv(tmp_path / "cpl.csv", [
        "Designator,Mid X,Mid Y,Layer,Rotation,Footprint",
        'R1,10.5,20,Top,90,R0402',
        'C1,"30","40",Bottom,0,C0402',
        ',1,2,Top,0,R0402',
    ])
    parsed = parse_cpl(csv_path)
    assert [r.designator for r in parsed.rows] == ["R1", "C1"]
    assert parsed.rows[0].x == 10.5 and parsed.rows[1].rotation == 0
    assert parsed.skipped_rows == 1
    assert parsed.has_layer and parsed.has_rotation and parsed.has_package

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["嘉立创 EDA 坐标文件"])  # 标题行，应在表头探测中跳过
    ws.append(["位号", "X坐标(mm)", "Y坐标(mm)", "层", "角度", "封装"])
    ws.append(["U1", "12.3mm", "45.6mm", "顶层", "180°", "SOT-23"])
    xlsx_path = tmp_path / "cpl.xlsx"
    wb.save(xlsx_path)
    parsed_xlsx = parse_cpl(xlsx_path)
    assert len(parsed_xlsx.rows) == 1
    assert parsed_xlsx.rows[0].designator == "U1"
    assert parsed_xlsx.rows[0].x == 12.3 and parsed_xlsx.rows[0].y == 45.6
    assert parsed_xlsx.rows[0].rotation == 180
    assert parsed_xlsx.rows[0].layer == "顶层"


def test_parse_cpl_rejects_missing_required_headers(tmp_path):
    bad = _write_csv(tmp_path / "bad.csv", ["位号,封装", "R1,R0402"])
    with pytest.raises(ValueError, match="没有识别到坐标文件表头"):
        parse_cpl(bad)


def test_clean_bom_matches_cpl_and_counts_skipped_reasons():
    items = [
        _item(["R1", "R2"]),
        _item(["C1"], footprint="C0402", category="电容"),
        _item(["R9"], status="dnp"),
        _item(["J1"], footprint="HDR-1X4 直插", category="连接器"),
        _item(["TP1"], footprint="TP", category="测试点"),
    ]
    parsed = CplParseResult(
        rows=[
            CplRow(designator=ref, x=1.0, y=2.0, layer="Top", rotation=0.0,
                   rotation_raw="0", package="", source_row=i, raw={})
            for i, ref in enumerate(["R1", "R2", "C1"], start=2)
        ],
        has_layer=True,
        has_rotation=True,
        has_package=False,
    )
    result = check_bom_cpl(items, parsed)
    assert result["counts"] == {"Error": 0, "Warning": 0, "Info": 0}
    assert result["smtExpected"] == 3
    assert result["matched"] == 3
    assert result["skippedReasons"] == {
        "dnp": 1, "optional": 0, "throughHole": 1, "testOrMechanical": 1, "zeroQty": 0,
        "needsReview": 0,
    }


def test_detects_missing_extra_duplicate_dnp_and_bad_fields(tmp_path):
    items = [
        _item(["R1", "R2"]),
        _item(["R9"], status="dnp"),
        _item(["R10"], status="optional"),
        _item(["C1"], footprint="C0402", category="电容"),
    ]
    cpl_path = _write_csv(tmp_path / "cpl.csv", [
        "Designator,X,Y,Layer,Rotation,Package",
        "R1,1,2,Top,0,R0402",
        "R1,3,4,Top,0,R0402",
        "R9,5,6,Top,0,R0402",
        "R10,7,8,Top,0,R0402",
        "C1,oops,9,Middle,abc,C0805",
        "U99,10,11,Bottom,0,SOT-23",
    ])
    parsed = parse_cpl(cpl_path)
    result = check_bom_cpl(items, parsed)
    rules = {issue.rule for issue in result["issues"]}
    assert "duplicate_cpl_ref" in rules
    assert "bom_missing_in_cpl" in rules        # R2 缺失
    assert "cpl_missing_in_bom" in rules        # U99 多余
    assert "dnp_in_cpl" in rules                # R9 DNP 却进 CPL
    assert "variant_mismatch" in rules          # R10 选装
    assert "invalid_coordinate" in rules        # C1 X 非数字
    assert "invalid_layer" in rules             # Middle
    assert "invalid_rotation" in rules          # abc
    assert "cpl_package_mismatch" in rules      # C0402 vs C0805
    assert "assembly_qty_mismatch" in rules
    assert result["counts"]["Error"] >= 2


def test_cli_cpl_check_markdown_and_json_strict(tmp_path):
    bom = _write_csv(tmp_path / "bom.csv", [
        "位号,备注,值,封装,数量,分类",
        "R1,10kΩ,10kΩ,R0402,1,电阻",
        "R2,10kΩ,10kΩ,R0402,1,电阻",
    ])
    cpl = _write_csv(tmp_path / "cpl.csv", [
        "Designator,Mid X,Mid Y,Layer,Rotation,Footprint",
        "R1,1,2,Top,0,R0402",
    ])
    from easybom.cli import main

    md = tmp_path / "result.md"
    assert main(["cpl-check", str(bom), str(cpl), "-o", str(md)]) == 0
    text = md.read_text(encoding="utf-8")
    assert "BOM ↔ 贴片坐标一致性检查" in text
    assert "bom_missing_in_cpl" in text and "R2" in text

    out_json = tmp_path / "result.json"
    assert main(["cpl", str(bom), str(cpl), "-o", str(out_json), "--strict"]) == 1
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["ok"] is False
    assert data["counts"]["Error"] == 1
    assert data["issues"][0]["rule"] == "bom_missing_in_cpl"