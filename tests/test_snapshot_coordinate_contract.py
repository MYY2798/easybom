"""第五轮 P0-01/P1-04：快照坐标基准权威定义、格式版本与负向兼容合同测试。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from easybom import eda_basis, server
from easybom.consistency import parse_cpl_bytes
from easybom.cpl import compare_cpl_to_pcb
from easybom.instances import INSTANCE_SCHEMA_VERSION, normalize_snapshot

ROOT = Path(__file__).resolve().parents[1]
BASIS = dict(eda_basis.EDA_PCB_COORDINATE_BASIS)


def _comp(ref: str, x: float, y: float, rot: float = 0, layer: str = "Top") -> dict:
    return {"designator": ref, "x": x, "y": y, "rotation": rot, "layer": layer,
            "docName": "PCB", "docUuid": "pcb1", "docId": "d1"}


def _snap(boards: list[dict], schema: str = "2.0", source: str = "eda_page",
          eda_version: str = "4.1.128") -> dict:
    return {"schemaVersion": schema, "source": source, "edaVersion": eda_version,
            "projectId": "P1", "projectName": "合同测试", "variant": "STANDARD",
            "boards": boards}


def _pcb_board(name: str, comps: list[dict], *, unit="mil", basis=True,
               uuid="pcb1") -> dict:
    pcb = {"docId": "d1", "name": "PCB", "uuid": uuid, "components": comps}
    if unit is not None:
        pcb["unit"] = unit
    if isinstance(basis, dict):
        pcb["coordinate"] = basis
    elif basis:
        pcb["coordinate"] = dict(BASIS)
    return {"boardId": name, "name": name, "pages": [], "pcb": pcb}


def _cpl(text: str):
    return parse_cpl_bytes(text.encode("utf-8"), "cpl.csv")


def test_authoritative_basis_json_is_single_source_of_truth():
    raw = json.loads((ROOT / "easybom" / "eda_snapshot_basis.json").read_text(encoding="utf-8"))
    assert raw == eda_basis.EDA_SNAPSHOT_BASIS
    assert raw["snapshotSchemaVersion"] == "2.0"
    assert INSTANCE_SCHEMA_VERSION == "2.0"
    assert raw["source"] == "eda_page"
    assert raw["unit"] == "mil"
    required = {"system", "frame", "origin", "yAxis", "rotationUnit", "rotationDirection",
                "rotationConvention", "layerConvention", "unit", "unitSource"}
    assert required <= set(raw["pcbCoordinateBasis"])
    assert raw["pcbCoordinateBasis"]["unit"] == "mil"
    assert "lceda-pro" in raw["pcbCoordinateBasis"]["unitSource"]

    # CLI JS 常量块必须由权威 JSON 生成且当前同步
    proc = subprocess.run([sys.executable, str(ROOT / "tools" / "sync_snapshot_basis.py"), "--check"],
                          cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    cli = (ROOT / "tools" / "export_project_snapshot.js").read_text(encoding="utf-8")
    assert json.dumps(raw["snapshotSchemaVersion"], ensure_ascii=False) in cli
    assert json.dumps(raw["pcbCoordinateBasis"]["unitSource"], ensure_ascii=False) in cli


def test_render_page_injects_authoritative_basis_without_placeholder():
    html = server.render_page()
    assert "__EDA_SNAPSHOT_BASIS__" not in html
    assert '"snapshotSchemaVersion": "2.0"' in html
    assert '"unitSource": "lceda-pro-v4.1.128-measured"' in html
    assert "collectProjectSnapshot" in html


def test_normalize_preserves_schema_source_and_rejects_missing_basis_as_unverified():
    cpl = _cpl("Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\nR1,60.2996,-49.911,Top,180,0603\n")
    modern = normalize_snapshot(_snap([_pcb_board("B1", [_comp("R1", 2374, -1965, 180)])]))
    assert modern["schemaVersion"] == "2.0"
    assert modern["inputSchemaVersion"] == "2.0"
    assert modern["source"] == "eda_page" and modern["edaVersion"] == "4.1.128"
    ok = compare_cpl_to_pcb(modern["boards"], cpl)
    assert ok["status"] == "PASSED", ok["issues"]

    # 历史/缺基准快照：仍可读取，但坐标验证必须 UNVERIFIED，绝不能默认补 mil
    legacy = normalize_snapshot(_snap(
        [_pcb_board("B1", [_comp("R1", 2374, -1965, 180)], unit=None, basis=False)],
        schema="1.0", source="legacy", eda_version=""))
    # 标准化后的文档 schema 升级为 2.0，但 inputSchemaVersion 保留历史输入版本
    assert legacy["schemaVersion"] == "2.0"
    assert legacy["inputSchemaVersion"] == "1.0"
    legacy_pcb = legacy["boards"][0]["pcb"]
    # 不把缺失单位默认补成 mil；标准化后基准字段为空字符串（未声明）
    assert legacy_pcb.get("unit", "") in ("", None)
    assert all(not v for v in (legacy_pcb.get("coordinate") or {}).values())
    assert legacy_pcb.get("coordinate", {}).get("unit", "") != "mil"
    unverified = compare_cpl_to_pcb(legacy["boards"], cpl)
    assert unverified["status"] == "UNVERIFIED"
    assert unverified["checked"] is False


def test_normalize_snapshot_is_idempotent_for_gui_and_cli_schema_fields():
    """真机回归：原始快照只带 snapshotSchemaVersion 时，重复归一化不得改变 digest。

    曾出现：首次 normalize 记录 inputSchemaVersion=""，而把归一化结果再 normalize 时
    又把它当成 schemaVersion=2.0，digest 由 cdad… 变成 7282…。CPL 校验绑定二次 digest，
    后续预检附带新鲜原始快照只归一化一次，被误判工程变化并清掉已通过的坐标验证。
    """
    raw = {"snapshotSchemaVersion": "2.0", "source": "eda_page", "projectId": "P1",
           "projectName": "幂等测试", "variant": "STANDARD", "edaVersion": "4.1.128",
           "boards": [_pcb_board("B1", [_comp("R1", 2374, -1965, 180)])]}
    first = normalize_snapshot(raw)
    second = normalize_snapshot(first)
    third = normalize_snapshot(second)
    assert first["inputSchemaVersion"] == "2.0"
    assert second["inputSchemaVersion"] == "2.0"
    assert first["digest"] == second["digest"] == third["digest"]
    assert first == second == third

    # 缺少任何版本字段的历史输入，归一化后也保持""且不再漂变
    bare = normalize_snapshot({"source": "legacy", "boards": []})
    assert bare["inputSchemaVersion"] == ""
    assert normalize_snapshot(bare)["digest"] == bare["digest"]


def test_missing_origin_or_conflicting_axis_basis_is_never_passed():
    cpl = _cpl("Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\nR1,60.2996,-49.911,Top,180,0603\n")

    no_origin = dict(BASIS)
    no_origin.pop("origin")
    s1 = normalize_snapshot(_snap([_pcb_board("B1", [_comp("R1", 2374, -1965, 180)], basis=no_origin)]))
    r1 = compare_cpl_to_pcb(s1["boards"], cpl)
    assert r1["status"] == "UNVERIFIED" and r1["checked"] is False

    flipped_y = dict(BASIS, yAxis="down")
    s2 = normalize_snapshot(_snap([_pcb_board("B1", [_comp("R1", 2374, -1965, 180)], basis=flipped_y)]))
    r2 = compare_cpl_to_pcb(s2["boards"], cpl)
    assert r2["status"] in ("FAILED", "UNVERIFIED") and r2["status"] != "PASSED"

    bad_unit = dict(BASIS, unit="mm")
    # 报头/对象声明单位冲突时拒绝静默换算
    s3 = normalize_snapshot(_snap([_pcb_board("B1", [_comp("R1", 2374, -1965, 180)],
                                              unit="mm", basis=bad_unit)]))
    r3 = compare_cpl_to_pcb(s3["boards"], cpl)
    assert r3["status"] != "PASSED"


def test_empty_or_unrelated_empty_board_does_not_block_main_pcb_validation():
    cpl = _cpl("Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\nR1,60.2996,-49.911,Top,180,0603\n")
    snap = normalize_snapshot(_snap([
        _pcb_board("主PCB", [_comp("R1", 2374, -1965, 180)], uuid="PCB-MAIN"),
        _pcb_board("空板", [], uuid="PCB-EMPTY"),
    ]))
    result = compare_cpl_to_pcb(snap["boards"], cpl)
    assert result["status"] == "PASSED", result["issues"]
    assert result["matched"] == 1 and result["mismatched"] == 0
    # 空板保留自己的身份与空组件列表，不被主板的坐标覆盖
    assert snap["boards"][1]["pcb"]["uuid"] == "PCB-EMPTY"
    assert snap["boards"][1]["pcb"]["components"] == []


def test_modern_schema_preserved_for_cli_source_too():
    cli = normalize_snapshot(_snap(
        [_pcb_board("B1", [_comp("R1", 2374, -1965, 180)], uuid="PCB-1")],
        source="lceda-pro-cli"))
    assert cli["schemaVersion"] == "2.0"
    assert cli["source"] == "lceda-pro-cli"
    assert cli["boards"][0]["pcb"]["unit"] == "mil"