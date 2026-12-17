"""v0.6.7 第一阶段（评审第七部分 01–08）核心正确性回归测试。

覆盖：CPL 导出与回读、参数解析边界、跨量纲等价判断、批准清单状态、
有效豁免、生产交付脱敏、修复/交付版本统一、工程快照变更后的旧 BOM 失效。
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from easybom import server
from easybom.consistency import parse_cpl_bytes, values_equivalent
from easybom.cpl import CplParseResult, CplRow
from easybom.delivery import build_delivery_zip, check_delivery_package
from easybom.instances import detect_changes
from easybom.io import load_bom
from easybom.model import BomItem
from easybom.parameters import (
    parse_capacitance,
    parse_current,
    parse_resistance,
    parse_tolerance,
    parse_voltage,
)
from easybom.preflight import finding_id_for_issue, normalize_approved, normalize_waivers, preflight_bom
from easybom.rules import audit_items

BOM = (
    "位号,值,封装,制造商,料号,供应商料号,数量,分类\n"
    "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容\n"
)

BOM_WITH_PRICE = (
    "位号,值,封装,制造商,料号,供应商料号,数量,分类,单价,成本合计,采购历史\n"
    "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,0.02,0.02,上次采购价0.02\n"
    "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,0.02,0.02,上次采购价0.02\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容,0.05,0.05,上次采购价0.05\n"
)


def _items(tmp_path: Path, text: str = BOM):
    p = tmp_path / "board.csv"
    p.write_text(text, encoding="utf-8-sig")
    return load_bom(p)


def _snapshot(version: str = "A") -> dict:
    r2_value = "20k" if version == "B" else "10k"
    sch = [
        {"designator": "R1", "componentId": "s-r1", "value": "10k", "footprint": "0603"},
        {"designator": "R2", "componentId": "s-r2", "value": r2_value, "footprint": "0603"},
        {"designator": "C1", "componentId": "s-c1", "value": "100nF", "footprint": "0603"},
    ]
    pcb = [
        {"designator": "R1", "componentId": "p-r1", "footprint": "0603", "layer": "Top", "x": 1, "y": 2, "rotation": 0},
        {"designator": "R2", "componentId": "p-r2", "footprint": "0603", "layer": "Top", "x": 3, "y": 4, "rotation": 0},
        {"designator": "C1", "componentId": "p-c1", "footprint": "0603", "layer": "Top", "x": 5, "y": 6, "rotation": 0},
    ]
    if version == "B":
        sch.append({"designator": "R3", "componentId": "s-r3", "value": "1k", "footprint": "0603"})
        pcb.append({"designator": "R3", "componentId": "p-r3", "footprint": "0603", "layer": "Top", "x": 7, "y": 8, "rotation": 0})
    if version == "PCB_ONLY":
        pcb[0] = {**pcb[0], "x": 9.5, "y": -3.25, "rotation": 90, "layer": "Bottom"}
    return {
        "projectName": "测试工程", "projectId": "PRJ-067", "variant": "STANDARD",
        "boards": [{
            "boardId": "B1", "name": "主板",
            "pages": [{"name": "主图页", "uuid": "p1", "components": sch}],
            "pcb": {"name": "主板PCB", "uuid": "pcb1", "components": pcb},
        }],
    }


def _supply() -> dict:
    return {
        "enabled": True, "source": "立创商城",
        "status": "3 个料号：已核对 3",
        "coverage": {"total": 3, "checked": 3, "unchecked": 0, "failed": 0, "notFound": 0, "quotaLimited": False},
        "quotes": {
            "C25804": {"price": 0.02}, "C14663": {"price": 0.05},
        },
    }


# ---------------------------------------------------------------------------
# 01 CPL 导出与回读校验
# ---------------------------------------------------------------------------

def test_cpl_export_keeps_zero_negative_decimal_and_units():
    cpl = CplParseResult(
        rows=[
            CplRow(designator="R1", x=0, y=-3.25, layer="Top", rotation=0, package="0603"),
            CplRow(designator="R2", x=12.345678, y=0.5, layer="Bottom", rotation=270, package="R0402"),
            CplRow(designator="C1", x=None, y=None, layer="Top", rotation=None, package="0603"),
        ],
        x_unit="mm", y_unit="mm",
    )
    preflight = preflight_bom(
        [BomItem(designators=["R1"], value="10k", footprint="0603", quantity=1),
         BomItem(designators=["R2"], value="10k", footprint="0603", quantity=1),
         BomItem(designators=["C1"], value="100nF", footprint="0603", quantity=1)],
        snapshot=_snapshot(), cpl=cpl, profile="personal",
    )
    data, manifest = build_delivery_zip(
        preflight, [BomItem(designators=["R1"], value="10k", footprint="0603", quantity=1)],
        cpl=cpl,
    )
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        name = next(n for n in zf.namelist() if n.endswith("02_贴片装配/CPL.csv"))
        text = zf.read(name).decode("utf-8")
    assert "Mid X (mm)" in text and "Mid Y (mm)" in text
    assert "R1,0,-3.25,Top,0,0603" in text
    assert "R2,12.345678,0.5,Bottom,270,R0402" in text
    assert "C1,,,Top,,0603" in text
    assert manifest.get("cplValidation", {}).get("ok") is True


def test_cpl_roundtrip_reparse_preserves_units_and_validation_rejects_tamper():
    csv_bytes = b"Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\nR1,1.5,-2,Top,90,0603\n"
    parsed = parse_cpl_bytes(csv_bytes, "cpl.csv")
    assert parsed.x_unit == "mm" and parsed.y_unit == "mm"
    assert parsed.rows[0].x == 1.5 and parsed.rows[0].y == -2 and parsed.rows[0].rotation == 90
    plain = parse_cpl_bytes(b"Designator,Mid X,Mid Y,Layer,Rotation,Footprint\nR1,1,2,Top,0,0603\n", "cpl.csv")
    assert plain.x_unit == "" and plain.y_unit == ""
    # 导出回读校验能发现错值/丢封装
    from easybom.delivery import _validate_cpl_export
    bad = b"Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\nR1,0,-2,Top,90,\n"
    res = _validate_cpl_export(parsed, bad)
    assert res["ok"] is False and any("X 坐标" in e for e in res["errors"])


# ---------------------------------------------------------------------------
# 02 参数解析
# ---------------------------------------------------------------------------

def test_parameter_parsing_respects_explicit_units_and_tolerance():
    assert parse_resistance("100Ω") == 100.0
    assert parse_resistance("103Ω") == 103.0
    assert parse_resistance("103") == 10000.0  # 旧 EIA 三位码兼容
    assert parse_resistance("10kΩ ±1%") == 10000.0
    assert parse_capacitance("104") == pytest.approx(100e-9)
    assert parse_capacitance("104F") == 104.0
    assert parse_capacitance("4u7F") == pytest.approx(4.7e-6)
    assert parse_tolerance("10kΩ") is None
    assert parse_tolerance("±1%") == 0.01
    assert parse_tolerance("1% (F)") == 0.01
    assert parse_voltage("10kΩ") is None
    assert parse_current("10uF") is None
    assert parse_voltage("50VDC") == 50.0
    assert parse_current("500mA") == pytest.approx(0.5)
    assert parse_voltage("100mV") == pytest.approx(0.1)


# ---------------------------------------------------------------------------
# 03 量纲等价判断
# ---------------------------------------------------------------------------

def test_values_equivalent_units_and_dimensions():
    assert values_equivalent("10MΩ", "10mΩ") is False
    assert values_equivalent("4K7", "4700Ω") is True
    assert values_equivalent("100nF", "0.1uF") is True
    assert values_equivalent("4.7uH", "4700nH") is True
    assert values_equivalent("10kΩ ±1%", "10kΩ") is True
    assert values_equivalent("10kΩ", "10uF") is False
    assert values_equivalent("10V", "10A") is False
    assert values_equivalent("10V", "10000mV") is True
    assert values_equivalent("100pF", "101pF") is False
    # 无法解析/无法确认量纲时不得默认等价
    assert values_equivalent("10kΩ", "10") is False
    assert values_equivalent("foo", "foo") is False
    from easybom.consistency import _detect_quantity
    assert _detect_quantity("10kΩ ±1%") == "resistance"


# ---------------------------------------------------------------------------
# 04 批准物料状态
# ---------------------------------------------------------------------------

def test_approved_normalization_rejects_unknown_and_false_statuses():
    ok = normalize_approved({"approved": [
        {"part": "C1", "status": "approved"},
        {"part": "R1", "status": True},
        {"part": "C2", "status": "已批准"},
    ]})
    assert set(ok["parts"]) == {"C1", "R1", "C2"} and ok["rejected"] == []
    bad_status = normalize_approved({"approved": [
        {"part": "C1", "status": "approved"},
        {"part": "R1", "status": False},
        {"part": "C2", "status": "rejected"},
        {"part": "L1", "status": "weird"},
    ]})
    assert set(bad_status["parts"]) == {"C1"}
    assert set(bad_status["rejected"]) == {"R1", "C2"}
    assert "L1" in bad_status["unknown"]
    assert bad_status["unknownDetails"]
    invalid = normalize_approved({"approved": "not-a-list"})
    assert invalid["formatValid"] is False and invalid["formatError"]


def test_approved_check_fails_on_unknown_or_empty_against_bom(tmp_path):
    items = _items(tmp_path)
    res_unknown = preflight_bom(
        items, snapshot=_snapshot(), profile="batch",
        approved={"approved": [{"part": "RC0603-10K", "status": "weird"},
                              {"part": "CC0603-100N", "status": "approved"}]},
    )
    chk = next(c for c in res_unknown["checklist"] if c["key"] == "approved")
    assert chk["status"] == "failed"
    res_empty = preflight_bom(items, snapshot=_snapshot(), profile="batch", approved={"approved": []})
    chk2 = next(c for c in res_empty["checklist"] if c["key"] == "approved")
    assert chk2["status"] == "failed"
    res_bad = preflight_bom(items, snapshot=_snapshot(), profile="batch", approved={"approved": 123})
    chk3 = next(c for c in res_bad["checklist"] if c["key"] == "approved")
    assert chk3["status"] == "failed"


# ---------------------------------------------------------------------------
# 05 有效豁免
# ---------------------------------------------------------------------------

def test_waiver_validity_expiry_revocation_scope():
    w = normalize_waivers({
        "F1": {"note": "x", "approvedBy": "李工"},
        "F2": {"note": "x", "approvedBy": "李工", "expiresAt": "2020-01-01"},
        "F3": {"note": "x", "approvedBy": "李工", "status": "revoked"},
        "F4": {"note": "x", "approvedBy": "李工", "projectId": "OTHER"},
        "F5": {"note": "only note"},
    }, context={"projectId": "PRJ-067"})
    assert w["F1"]["valid"] is True
    assert w["F2"]["valid"] is False and any("过期" in r for r in w["F2"]["invalidReasons"])
    assert w["F3"]["valid"] is False and w["F3"]["invalidReasons"]
    assert w["F4"]["valid"] is False and w["F4"]["invalidReasons"]
    assert w["F5"]["valid"] is False and w["F5"]["invalidReasons"]


def test_invalid_waiver_does_not_suppress_issue_in_preflight_or_delivery(tmp_path):
    # 构造一条必然存在的 BOM 规则问题：数量无法识别
    bad_bom = "位号,值,封装,数量,分类\nR1,10k,0603,2pcs,电阻\n"
    p = tmp_path / "bad.csv"
    p.write_text(bad_bom, encoding="utf-8-sig")
    items = load_bom(p)
    # 数量 2pcs 会被 load_bom 规整为 2；改用缺少采购关键字段的警告作为可豁免问题
    base = preflight_bom(items, snapshot=_snapshot(), profile="personal")
    audit_chk = next(c for c in base["checklist"] if c["key"] == "bom_audit")
    issue = audit_items(items)[0]
    fid = finding_id_for_issue(issue)
    invalid = preflight_bom(items, snapshot=_snapshot(), profile="personal",
                            waivers={fid: {"note": "无批准人"}})
    inv_chk = next(c for c in invalid["checklist"] if c["key"] == "bom_audit")
    assert any(i.get("rule") == issue.rule and i.get("designators") == issue.designators
               for i in inv_chk["details"]["issues"])
    assert any(w["findingId"] == fid and w["waiverValid"] is False
               for w in invalid["waivedAuditIssues"])
    valid = preflight_bom(items, snapshot=_snapshot(), profile="personal",
                          waivers={fid: {"note": "ok", "approvedBy": "李工"}})
    val_chk = next(c for c in valid["checklist"] if c["key"] == "bom_audit")
    assert all(not (i.get("rule") == issue.rule and i.get("designators") == issue.designators)
               for i in val_chk["details"]["issues"])
    # 无效豁免在交付包中不能过滤掉原始审计问题
    bad_pf = preflight_bom(items, snapshot=_snapshot(), profile="personal",
                           waivers={fid: {"note": "无批准人", "approvedBy": ""}})
    data, _ = build_delivery_zip(bad_pf, items)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        status = json.loads(zf.read(next(n for n in zf.namelist() if n.endswith("检查状态.json"))))
    assert (status.get("audit") or {}).get("counts", {}).get("Error", 0) + \
        (status.get("audit") or {}).get("counts", {}).get("Warning", 0) >= 1


# ---------------------------------------------------------------------------
# 06 对外生产交付脱敏
# ---------------------------------------------------------------------------

def test_production_package_strips_internal_price_and_cost_fields(tmp_path):
    items = _items(tmp_path, BOM_WITH_PRICE)
    snap = _snapshot()
    pf = preflight_bom(
        items, snapshot=snap, supply=_supply(), profile="batch",
        approved={"approved": ["RC0603-10K", "CC0603-100N"]},
        change_record={"status": "applied", "changes": [{"change_id": "CH-1", "cost": 0.02}]},
        waivers={},
    )
    data, manifest = build_delivery_zip(
        pf, items, bom_text=BOM_WITH_PRICE, bom_name="board.csv", supply=_supply(),
        verify_result={"verificationId": "V1", "catalog": {"name": "目录", "entries": 3, "price": 9.9},
                       "findings": [], "items": []},
        fix_record={"status": "applied", "changes": [{"change_id": "CH-1", "unitPrice": 0.02}]},
    )
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        assert any(n.endswith("01_BOM/BOM_原始_脱敏说明.txt") for n in names)
        raw_bom = zf.read(next(n for n in names if n.endswith("01_BOM/BOM_原始.csv"))).decode("utf-8")
        status_text = zf.read(next(n for n in names if n.endswith("00_交付说明/检查状态.json"))).decode("utf-8")
        fix_text = zf.read(next(n for n in names if n.endswith("05_工程变更/修复记录.json"))).decode("utf-8")
        evidence_text = zf.read(next(n for n in names if n.endswith("06_证据/evidence.json"))).decode("utf-8")
    assert "单价" not in raw_bom and "成本" not in raw_bom and "采购历史" not in raw_bom
    assert "0.02" not in raw_bom and "0.05" not in raw_bom
    for text in (status_text, fix_text, evidence_text):
        assert "unitPrice" not in text and "referenceTotal" not in text and "unit_price" not in text
    assert "0.02" not in status_text
    assert "单价" not in status_text and "参考单价" not in status_text
    assert json.loads(fix_text)["changes"][0].get("unitPrice") is None
    zip_path = tmp_path / "delivery.zip"
    zip_path.write_bytes(data)
    res = check_delivery_package(zip_path)
    assert res.get("ok") is True, res.get("errors")


# ---------------------------------------------------------------------------
# 07 修复/交付版本统一
# ---------------------------------------------------------------------------

def test_apply_fix_updates_working_version_and_invalidates_old_results():
    server.audit_text(BOM, "fix-test.csv", context={"projectName": "测试工程", "projectId": "PRJ-067"})
    entry = server._active_entry()
    audit_id = entry["auditId"]
    # 构造一个可自动修复的问题（数量无法识别且可规整）
    items = [BomItem(designators=["R1"], comment="10k", footprint="0603",
                     quantity=None, quantity_raw="2pcs", category="电阻")]
    entry["items"] = items
    entry["issues"] = audit_items(items)
    res = server.apply_fix(None)
    assert res["applied"] >= 1
    working = entry.get("workingVersion") or {}
    assert working.get("versionId") == res["versionId"]
    assert working.get("kind") == "fixed"
    assert entry.get("originalVersion", {}).get("versionId") != working.get("versionId")
    assert entry.get("issuesStale") is True
    assert entry.get("consistencyResult") is None and entry.get("preflightResult") is None
    assert entry.get("parameterVerificationStale") is True
    assert entry.get("originalText") == BOM
    assert entry.get("text") == res["csv"]
    # 撤销回到原始内容，工作版本继续更新
    undo = server.fix_undo()
    assert undo.get("versionId") != working.get("versionId")
    assert entry.get("workingVersion", {}).get("kind") == "undo"


# ---------------------------------------------------------------------------
# 08 工程快照变更后旧 BOM 失效
# ---------------------------------------------------------------------------

def test_snapshot_bom_affecting_change_blocks_old_bom_recheck(tmp_path):
    server.audit_text(BOM, "snap-test.csv",
                      context={"projectName": "测试工程", "projectId": "PRJ-067",
                               "boards": _snapshot("A")["boards"]})
    entry = server._active_entry()
    old_digest = (entry.get("auditedSnapshot") or entry.get("projectSnapshot") or {}).get("digest")
    sync = server.sync_project_snapshot({"snapshot": _snapshot("B")})
    assert sync["stale"] is True
    assert sync["changeReport"].get("affectsBom") is True
    res = server.recheck_project({})
    assert res.get("stale") is True
    assert res.get("requiresFreshBom") is True
    assert res.get("recheck", {}).get("mode") == "stale_blocked"
    entry = server._active_entry()
    assert (entry.get("auditedSnapshot") or {}).get("digest") == old_digest
    assert entry.get("stale") is True


def test_snapshot_pcb_only_change_is_not_bom_affecting(tmp_path):
    index_a = server.build_instance_index(_items(tmp_path), server.normalize_snapshot(_snapshot("A")))
    index_c = server.build_instance_index(_items(tmp_path), server.normalize_snapshot(_snapshot("PCB_ONLY")))
    report = detect_changes(index_a, index_c)
    assert report.get("changed") is True
    assert report.get("affectsBom") is False
    assert report.get("bomAffecting") is False


def test_preflight_project_stale_adds_review_not_pass(tmp_path):
    items = _items(tmp_path)
    pf = preflight_bom(items, snapshot=_snapshot(), profile="personal", project_stale=True)
    chk = next(c for c in pf["checklist"] if c["key"] == "project_state")
    assert chk["status"] == "review"
    assert any(r.get("rule") == "project_stale_bom" for r in pf.get("reviewItems", []))
    assert pf.get("conclusion", {}).get("status") != "pass"