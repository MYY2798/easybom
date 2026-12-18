"""P1-01：BOM 显式空 Value 不得把 Comment 当参数值误报；非空 Value 与无 Value 列保持规则判定。"""
from __future__ import annotations

import json
from pathlib import Path

from easybom.consistency import check_consistency_files
from easybom.eda_basis import EDA_PCB_COORDINATE_BASIS
from easybom.instances import build_instance_index
from easybom.io import load_bom


def _snapshot() -> dict:
    return {
        "schemaVersion": "2.0", "source": "eda_page", "edaVersion": "4.1.128",
        "projectId": "P1-01", "projectName": "P1-01", "variant": "STANDARD",
        "boards": [{
            "boardId": "B1", "name": "主 board",
            "pages": [{
                "sheetId": "S1", "uuid": "S1", "name": "主图",
                "components": [{
                    "designator": "R1", "value": "10kΩ", "footprint": "0603",
                    "mpn": "RC0603-10K", "supplier_pn": "C25804",
                }],
            }],
            "pcb": {
                "docId": "D1", "name": "PCB", "uuid": "PCB-1", "unit": "mil",
                "coordinate": dict(EDA_PCB_COORDINATE_BASIS),
                "components": [{
                    "designator": "R1", "x": 100, "y": 100, "rotation": 0,
                    "layer": "Top", "footprint": "0603", "docUuid": "PCB-1", "docId": "D1",
                }],
            },
        }],
    }


def _write(tmp_path: Path, bom_text: str) -> Path:
    bom = tmp_path / "bom.csv"
    bom.write_text(bom_text, encoding="utf-8")
    snap = tmp_path / "snapshot.json"
    snap.write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
    return bom, snap


def _mismatches(result: dict) -> list:
    return [x for x in (result.get("issues") or [])
            if isinstance(x, dict) and x.get("rule") == "schematic_bom_value_mismatch"]


def test_explicit_blank_value_uses_comment_but_is_not_compared_as_parameter(tmp_path):
    bom, snap = _write(tmp_path, "Designator,Comment,Value,Footprint\nR1,RC0603-10K,,0603\n")
    items = load_bom(bom)
    idx = build_instance_index(items, json.loads(snap.read_text(encoding="utf-8")))
    inst = next(x for x in idx["instances"] if x.get("designator") == "R1")
    b = inst["bom"]
    assert b["valueRaw"] == ""
    assert b["valueSource"] == "comment"
    assert b["valueExplicitBlank"] is True

    result = check_consistency_files(bom, snapshot_path=snap)
    assert _mismatches(result) == []
    assert "R1" in result.get("bomValueBlankDesignators", [])
    # 不是静默丢弃：结果仍暴露空 Value 位号；必需的原理图↔BOM规则仍被评估
    assert "schematic_bom_value_mismatch" in result.get("rulesEvaluated", [])


def test_non_blank_value_mismatch_still_errors(tmp_path):
    bom, snap = _write(tmp_path, "Designator,Comment,Value,Footprint\nR1,RC0603-10K,4.7kΩ,0603\n")
    result = check_consistency_files(bom, snapshot_path=snap)
    mism = _mismatches(result)
    assert len(mism) == 1
    assert mism[0]["designators"] == ["R1"]
    assert "R1" not in result.get("bomValueBlankDesignators", [])


def test_legacy_bom_without_value_column_still_compares_comment(tmp_path):
    bom, snap = _write(tmp_path, "Designator,Comment,Footprint\nR1,4.7kΩ,0603\n")
    items = load_bom(bom)
    idx = build_instance_index(items, json.loads(snap.read_text(encoding="utf-8")))
    inst = next(x for x in idx["instances"] if x.get("designator") == "R1")
    assert inst["bom"]["valueSource"] == "comment"
    assert inst["bom"]["valueExplicitBlank"] is False
    result = check_consistency_files(bom, snapshot_path=snap)
    assert len(_mismatches(result)) == 1


def test_real_eda_base_bom_has_no_false_schematic_value_mismatch_and_is_transparent():
    root = Path(__file__).resolve().parents[1]
    bom = root / "output" / "v067_production" / "manual_gui" / "test_files" / "base_bom.csv"
    snap = root / "output" / "v067_production" / "manual_gui" / "test_files" / "base_snapshot.json"
    if not bom.exists() or not snap.exists():
        import pytest
        pytest.skip("真实 EDA 夹具不在本机")
    result = check_consistency_files(bom, snapshot_path=snap)
    assert _mismatches(result) == []
    blank = set(result.get("bomValueBlankDesignators", []))
    assert {"C1", "C2", "H1", "H2", "P", "Q1", "Q2", "SW1"} <= blank
    assert len(blank) == 16
    # 规则未被删除，只是针对显式空 Value 不做伪参数比较
    assert "schematic_bom_value_mismatch" in result.get("rulesEvaluated", [])