"""v0.6.7 第一阶段（评审第七部分 01–08）核心正确性回归测试。

覆盖：CPL 导出与回读、参数解析边界、跨量纲等价判断、批准清单状态、
有效豁免、生产交付脱敏、修复/交付版本统一、工程快照变更后的旧 BOM 失效。
"""
from __future__ import annotations

import copy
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
    "位号,值,封装,制造商,料号,供应商料号,数量,分类,单价,成本合计,采购历史,参考价\n"
    "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,0.02,0.02,上次采购价0.02,0.03\n"
    "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,0.02,0.02,上次采购价0.02,0.03\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容,0.05,0.05,上次采购价0.05,0.06\n"
)


def _items(tmp_path: Path, text: str = BOM):
    p = tmp_path / "board.csv"
    p.write_text(text, encoding="utf-8-sig")
    return load_bom(p)


MM_BASIS = {
    "system": "cartesian-2d", "frame": "board-absolute", "origin": "board-origin",
    "yAxis": "up", "rotationUnit": "deg", "rotationDirection": "ccw",
    "rotationConvention": "mod360", "layerConvention": "top-bottom",
    "unit": "mm", "unitSource": "test-fixture-mm",
}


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
            "pcb": {"name": "主板PCB", "uuid": "pcb1", "unit": "mm", "coordinate": dict(MM_BASIS), "components": pcb},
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
    # 第四轮任务 02 后：生产 CPL 中未排除的位号缺坐标必须阻断；C1 以 DNP 非贴装行保留空坐标，
    # 用于继续验证零坐标/负数/小数/单位与空行导出格式不被破坏。
    c1_dnp = BomItem(designators=["C1"], value="100nF", footprint="0603", quantity=0, assembly_status="dnp")
    # 第五轮坐标验证启用后，用于导出格式回归的快照需与 CPL 几何一致（C1 为 DNP 不参与）
    snap = copy.deepcopy(_snapshot())
    snap["boards"][0]["pcb"]["components"][0].update({"x": 0, "y": -3.25, "layer": "Top", "rotation": 0})
    snap["boards"][0]["pcb"]["components"][1].update({"x": 12.345678, "y": 0.5, "layer": "Bottom", "rotation": 270})
    preflight = preflight_bom(
        [BomItem(designators=["R1"], value="10k", footprint="0603", quantity=1),
         BomItem(designators=["R2"], value="10k", footprint="0603", quantity=1),
         c1_dnp],
        snapshot=snap, cpl=cpl, profile="personal",
    )
    # 本用例只测 CPL 导出格式与数值；构造的 CplParseResult 未携带快照基准，按内部审计包导出
    data, manifest = build_delivery_zip(
        preflight, [BomItem(designators=["R1"], value="10k", footprint="0603", quantity=1), c1_dnp],
        cpl=cpl, mode="internal",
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
    # v0.6.7 复核修复：英制 in 单位不能被丢成无单位表头，回读也必须能发现单位缺失
    from easybom.delivery import _cpl_bytes
    parsed_in = parse_cpl_bytes(
        b"Designator,Mid X (in),Mid Y (in),Layer,Rotation,Footprint\nR1,1.5,-2,Top,90,0603\n",
        "cpl_in.csv",
    )
    assert parsed_in.x_unit == "in" and parsed_in.y_unit == "in"
    exported_in = _cpl_bytes(parsed_in)
    assert exported_in is not None
    assert b"Mid X (in)" in exported_in and b"Mid Y (in)" in exported_in
    assert _validate_cpl_export(parsed_in, exported_in)["ok"] is True
    tampered_in = exported_in.replace(b"Mid X (in)", b"Mid X")
    assert _validate_cpl_export(parsed_in, tampered_in)["ok"] is False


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
    # v0.6.7 复核修复：完全相同的文本（非数值器件标识）应直接视为等价
    assert values_equivalent("foo", "foo") is True
    assert values_equivalent("STM32G431", "STM32G431") is True
    assert values_equivalent("STM32G431", "STM32G441") is False
    # 无类别上下文时，4u7 可借用另一端明确量纲（4700nF）核对
    assert values_equivalent("4u7", "4700nF") is True
    assert values_equivalent("4u7", "4.7uF") is True
    from easybom.consistency import _detect_quantity
    assert _detect_quantity("10kΩ ±1%") == "resistance"
    assert _detect_quantity("4u7") == "capacitance"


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
        # v0.6.7 复核修复：未批准/拒绝/待审批/字符串布尔不得生效
        "F6": {"note": "x", "approvedBy": "李工", "status": "rejected"},
        "F7": {"note": "x", "approvedBy": "李工", "status": "pending"},
        "F8": {"note": "x", "approvedBy": "李工", "approved": "false"},
        "F9": {"note": "x", "approvedBy": "李工", "status": "approved"},
        "F10": {"note": "x", "approvedBy": "李工", "status": "weird"},
        "F11": {"note": "x", "approvedBy": "李工", "approved": "true"},
    }, context={"projectId": "PRJ-067"})
    assert w["F1"]["valid"] is True
    assert w["F2"]["valid"] is False and any("过期" in r for r in w["F2"]["invalidReasons"])
    assert w["F3"]["valid"] is False and w["F3"]["invalidReasons"]
    assert w["F4"]["valid"] is False and w["F4"]["invalidReasons"]
    assert w["F5"]["valid"] is False and w["F5"]["invalidReasons"]
    assert w["F6"]["valid"] is False
    assert w["F7"]["valid"] is False
    assert w["F8"]["valid"] is False
    assert w["F9"]["valid"] is True and w["F11"]["valid"] is True
    assert w["F10"]["valid"] is False
    # 工程/批次专属豁免缺少当前上下文时必须判无效；显式全局记录才可跨范围
    no_ctx = normalize_waivers({
        "G1": {"note": "x", "approvedBy": "李工", "projectId": "PRJ-067"},
        "G2": {"note": "x", "approvedBy": "李工", "projectId": "*"},
        "G3": {"note": "x", "approvedBy": "李工", "auditId": "AUD-1"},
        "G4": {"note": "x", "approvedBy": "李工", "scope": "SCOPE-1"},
    })
    assert no_ctx["G1"]["valid"] is False and any("工程上下文" in r for r in no_ctx["G1"]["invalidReasons"])
    assert no_ctx["G2"]["valid"] is True
    assert no_ctx["G3"]["valid"] is False and no_ctx["G4"]["valid"] is False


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
    # 预检为 BLOCKED/REVIEW 时正式生产包被拒，用内部审计包验证原始审计问题未被无效豁免过滤
    data, _ = build_delivery_zip(bad_pf, items, mode="internal")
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
        items, snapshot=snap, supply=_supply(), profile="personal",
        manual_review_approved=True,
    )
    if pf["status"] == "REVIEW":
        assert pf.get("manualReviewApproved") is True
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
    assert "参考价" not in raw_bom
    assert "0.02" not in raw_bom and "0.05" not in raw_bom and "0.03" not in raw_bom and "0.06" not in raw_bom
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
    # v0.6.7 复核修复：撤销后的当前版本变更记录不得再显示已应用
    effective = entry.get("effectiveChangeRecord") or {}
    assert effective.get("status") == "undone"
    assert effective.get("undo", {}).get("restored", 0) >= 1
    assert all(ch.get("apply_status") != "applied" for ch in (effective.get("changes") or []))
    # 实际交付包里的修复记录与撤销后的 BOM 版本保持一致
    # 撤销后预检仍含待确认警告，正式包需审批；此处仅验证修复记录内容，内部审计包足够
    data, _manifest, _filename = server.run_package_request({"mode": "internal"})
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        fix_text = zf.read(next(n for n in zf.namelist() if n.endswith("05_工程变更/修复记录.json"))).decode("utf-8")
    fix_obj = json.loads(fix_text)
    assert fix_obj.get("status") == "undone"
    assert all(ch.get("apply_status") != "applied" for ch in (fix_obj.get("changes") or []))


# ---------------------------------------------------------------------------
# 08 工程快照变更后旧 BOM 失效
# ---------------------------------------------------------------------------

NEW_BOM_B = (
    "位号,值,封装,制造商,料号,供应商料号,数量,分类\n"
    "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "R2,20k,0603,YAGEO,RC0603-20K,C25804,1,电阻\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容\n"
    "R3,1k,0603,YAGEO,RC0603-1K,C25804,1,电阻\n"
)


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


def test_snapshot_recheck_rejects_old_bom_text_and_accepts_matching_new_bom():
    server.audit_text(BOM, "snap-bomtext.csv",
                      context={"projectName": "测试工程", "projectId": "PRJ-067",
                               "boards": _snapshot("A")["boards"]})
    entry = server._active_entry()
    old_digest = (entry.get("auditedSnapshot") or entry.get("projectSnapshot") or {}).get("digest")
    server.sync_project_snapshot({"snapshot": _snapshot("B")})
    # v0.6.7 复核修复：附带旧 BOM 文本也不能解除 stale
    old_res = server.recheck_project({"bomText": BOM, "bomName": "board.csv"})
    assert old_res.get("stale") is True
    assert old_res.get("requiresFreshBom") is True
    assert old_res.get("recheck", {}).get("mode") == "stale_blocked"
    assert old_res.get("recheck", {}).get("bomMismatches")
    assert (server._active_entry().get("auditedSnapshot") or {}).get("digest") == old_digest
    assert server._active_entry().get("stale") is True
    # 与最新快照一致的新 BOM（R2=20k 且新增 R3=1k）才可清除 stale
    new_res = server.recheck_project({"bomText": NEW_BOM_B, "bomName": "board.csv"})
    assert new_res.get("recheck", {}).get("mode") != "stale_blocked"
    assert new_res.get("recheck", {}).get("stale") is False
    assert server._active_entry().get("stale") is False
    assert (server._active_entry().get("auditedSnapshot") or {}).get("digest") != old_digest


def test_snapshot_component_part_number_changes_affect_bom(tmp_path):
    items = _items(tmp_path)
    base = _snapshot("A")

    def with_field(version: str, field: str, value: str) -> dict:
        snap = _snapshot(version)
        for board in snap["boards"]:
            for page in board.get("pages") or []:
                for comp in page.get("components") or []:
                    if comp.get("designator") == "R2":
                        comp[field] = value
        return server.normalize_snapshot(snap)

    idx0 = server.build_instance_index(items, server.normalize_snapshot(base))
    # 原理图/快照侧料号、供应商料号、制造商变化都会进入签名并影响 BOM 失效判定
    for field, old_val, new_val in (
        ("mpn", "PN-A", "PN-B"),
        ("supplier_pn", "SPN-A", "SPN-B"),
        ("manufacturer", "YAGEO", "MURATA"),
    ):
        snap_a = with_field("A", field, old_val)
        snap_b = with_field("A", field, new_val)
        idx_a = server.build_instance_index(items, snap_a)
        idx_b = server.build_instance_index(items, snap_b)
        report = detect_changes(idx_a, idx_b)
        assert report.get("affectsBom") is True, (field, report)
        changed = next(ch for ch in report.get("changes") or [] if ch.get("designator") == "R2")
        assert f"schematic.{field}" in (changed.get("fields") or {})
    # 从基线到改动快照同样敏感
    snap_b = with_field("A", "mpn", "PN-B")
    idx_b = server.build_instance_index(items, snap_b)
    assert detect_changes(idx0, idx_b).get("affectsBom") is True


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


# ---------------------------------------------------------------------------
# 第二轮外审复核补充：预检/打包 stale、快照匹配漏检、备注自由文本泄漏、P2
# ---------------------------------------------------------------------------

def test_preflight_and_package_reject_old_bom_and_accept_matching_new_bom():
    server.audit_text(BOM, "board.csv",
                      context={"projectName": "测试工程", "projectId": "PRJ-067",
                               "boards": _snapshot("A")["boards"]})
    server.sync_project_snapshot({"snapshot": _snapshot("B")})
    pf_old = server.run_preflight_check({"bomText": BOM, "bomName": "board.csv", "profile": "personal"})
    assert pf_old.get("projectStale") is True
    assert pf_old.get("projectStaleReasons")
    chk = next(c for c in pf_old["checklist"] if c["key"] == "project_state")
    assert chk["status"] == "review"
    assert chk["details"].get("bomMismatches")
    with pytest.raises(ValueError):
        server.run_package_request({"bomText": BOM, "bomName": "board.csv", "mode": "production"})
    with pytest.raises(ValueError):
        server.run_package_request({"bomText": BOM, "bomName": "board.csv", "mode": "internal"})
    # 提交与最新快照一致的新 BOM 才允许通过预检并进入打包
    pf_new = server.run_preflight_check({"bomText": NEW_BOM_B, "bomName": "board.csv", "profile": "personal"})
    assert not pf_new.get("projectStale")
    data, manifest, _ = server.run_package_request(
        {"bomText": NEW_BOM_B, "bomName": "board.csv", "mode": "production"}
    )
    assert data[:2] == b"PK"
    assert manifest.get("packageMode") == "production"


def test_bom_snapshot_mismatches_reject_unflagged_pcb_only_and_missing_footprint(tmp_path):
    items = _items(tmp_path)
    snap_no_flag = copy.deepcopy(_snapshot("A"))
    snap_no_flag["boards"][0]["pcb"]["components"].append({
        "designator": "R9", "componentId": "p-r9", "footprint": "0805",
        "layer": "Top", "x": 9, "y": 10, "rotation": 0,
    })
    probs = server._bom_snapshot_mismatches(items, server.normalize_snapshot(snap_no_flag))
    assert any("R9" in p and "缺少该位号" in p for p in probs), probs
    # 快照明确标记不进 BOM 时才不要求出现在 BOM
    snap_excluded = copy.deepcopy(snap_no_flag)
    snap_excluded["boards"][0]["pcb"]["components"][-1]["addIntoBom"] = False
    probs_excluded = server._bom_snapshot_mismatches(items, server.normalize_snapshot(snap_excluded))
    assert all("R9" not in p for p in probs_excluded), probs_excluded
    # 快照有封装而 BOM 封装为空必须判不匹配
    items_no_fp = _items(tmp_path, BOM.replace("R1,10k,0603,YAGEO", "R1,10k,,YAGEO"))
    probs_fp = server._bom_snapshot_mismatches(items_no_fp, server.normalize_snapshot(_snapshot("A")))
    assert any("R1" in p and "缺少封装" in p for p in probs_fp), probs_fp

    # 端到端：recheck 也不能借漏检路径清除 stale
    snap_b9 = copy.deepcopy(_snapshot("B"))
    snap_b9["boards"][0]["pcb"]["components"].append({
        "designator": "R9", "componentId": "p-r9", "footprint": "0805",
        "layer": "Top", "x": 9, "y": 10, "rotation": 0,
    })
    server.audit_text(BOM, "snap-r9.csv",
                      context={"projectName": "测试工程", "projectId": "PRJ-067",
                               "boards": _snapshot("A")["boards"]})
    server.sync_project_snapshot({"snapshot": snap_b9})
    res_r9 = server.recheck_project({"bomText": NEW_BOM_B, "bomName": "board.csv"})
    assert res_r9.get("recheck", {}).get("mode") == "stale_blocked"
    assert any("R9" in p for p in res_r9.get("recheck", {}).get("bomMismatches") or [])

    server.audit_text(BOM, "snap-fp.csv",
                      context={"projectName": "测试工程", "projectId": "PRJ-067",
                               "boards": _snapshot("A")["boards"]})
    server.sync_project_snapshot({"snapshot": _snapshot("B")})
    bom_b_no_fp = NEW_BOM_B.replace("R1,10k,0603,YAGEO", "R1,10k,,YAGEO")
    res_fp = server.recheck_project({"bomText": bom_b_no_fp, "bomName": "board.csv"})
    assert res_fp.get("recheck", {}).get("mode") == "stale_blocked"
    assert any("R1" in p and "封装" in p for p in res_fp.get("recheck", {}).get("bomMismatches") or [])


def test_production_package_scrubs_remark_price_and_check_scans_text(tmp_path):
    bom_with_remark = (
        "位号,值,封装,制造商,料号,供应商料号,数量,分类,备注\n"
        "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,10k 采购价 0.03，上次采购历史 0.02\n"
        "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,\n"
        "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容,\n"
    )
    items = _items(tmp_path, bom_with_remark)
    pf = preflight_bom(items, snapshot=_snapshot(), profile="personal")
    assert pf["status"] == "PASS", pf["summary"]
    assert pf["productionEligible"] is True
    data, _manifest = build_delivery_zip(pf, items, bom_text=bom_with_remark, bom_name="board.csv")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        raw_bom = zf.read(next(n for n in names if n.endswith("01_BOM/BOM_原始.csv"))).decode("utf-8-sig")
        assert "备注" not in raw_bom.splitlines()[0]
        assert "采购价" not in raw_bom and "0.03" not in raw_bom
        audit_html = zf.read(next(n for n in names if n.endswith("04_审计报告/BOM审计报告.html"))).decode("utf-8")
        assert "采购价" not in audit_html and "0.03" not in audit_html
        # 整个 ZIP 的文本类文件不得残留备注里的价格/采购历史文本或数值
        for name in names:
            if not name.lower().endswith((".json", ".csv", ".html", ".txt", ".md")):
                continue
            text = zf.read(name).decode("utf-8-sig", "ignore")
            assert "采购价 0.03" not in text, name
            assert "0.03" not in text, (name, text[:400])
    zip_path = tmp_path / "prod_remark.zip"
    zip_path.write_bytes(data)
    res = check_delivery_package(zip_path)
    assert res.get("ok") is True, res.get("errors")
    from easybom.delivery import _sensitive_text_hits
    assert _sensitive_text_hits("备注：采购价 0.03") == ["采购价 0.03"]
    assert not _sensitive_text_hits("对外生产交付包不包含内部参考价格与成本估算明细")


def test_values_equivalent_case_insensitive_identifier_only():
    assert values_equivalent("STM32G431", "stm32g431") is True
    assert values_equivalent("STM32G431", "STM32G441") is False
    assert values_equivalent("10MΩ", "10mΩ") is False
    assert values_equivalent("4u7", "4700nF") is True


def test_waiver_wrapper_scope_inheritance_and_session_scope_context():
    wrapped = {
        "projectId": "PRJ-067", "auditId": "AUD-1", "scope": "SCOPE-1",
        "waivers": {"F1": {"note": "x", "approvedBy": "李工", "status": "approved"}},
    }
    ok = normalize_waivers(wrapped, context={"projectId": "PRJ-067", "auditId": "AUD-1", "scope": "SCOPE-1"})
    assert ok["F1"]["valid"] is True
    wrong = normalize_waivers(wrapped, context={"projectId": "OTHER", "auditId": "AUD-1", "scope": "SCOPE-1"})
    assert wrong["F1"]["valid"] is False and any("工程" in r for r in wrong["F1"]["invalidReasons"])
    no_ctx = normalize_waivers(wrapped)
    assert no_ctx["F1"]["valid"] is False and any("工程上下文" in r for r in no_ctx["F1"]["invalidReasons"])
    # 子记录显式范围优先于包装层
    overridden = normalize_waivers({
        "projectId": "PRJ-067",
        "waivers": {"F1": {"note": "x", "approvedBy": "李工", "status": "approved", "projectId": "OTHER"}},
    }, context={"projectId": "PRJ-067", "auditId": "AUD-1", "scope": "SCOPE-1"})
    assert overridden["F1"]["valid"] is False and any("不属于当前工程" in r for r in overridden["F1"]["invalidReasons"])
    # 会话豁免上下文必须包含 scope（含快照 sourceMeta 回退）
    ctx = server._waiver_context_for_entry({
        "projectSnapshot": {"projectId": "PRJ-067", "scope": "SCOPE-1"}, "auditId": "AUD-1",
    })
    assert ctx == {"projectId": "PRJ-067", "auditId": "AUD-1", "scope": "SCOPE-1"}
    ctx_meta = server._waiver_context_for_entry({
        "projectSnapshot": {"projectId": "PRJ-067", "sourceMeta": {"scope": "SCOPE-2"}}, "auditId": "AUD-2",
    })
    assert ctx_meta.get("scope") == "SCOPE-2"