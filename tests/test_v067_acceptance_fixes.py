"""v0.6.7 真实 EDA 验收后修复回归：CPL 单元格单位与参数核对失效。

覆盖真机验收两项 P1：
1. 嘉立创 EDA 专业版 V4.1.128 导出的 TSV CPL 把 mm/mil 写在坐标单元格里，
   解析后必须在导出表头/回读校验/manifest 中保留单位，无单位输入不得生成交付包。
2. BOM 修复或撤销后，旧参数核对结果不得再被 /api/verification/latest、预检
   或交付包复用（即使修复前后来源哈希相同）；重新核对后新结果应恢复正常。
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from easybom import server
from easybom.consistency import parse_cpl_bytes
from easybom.cpl import parse_cpl
from easybom.delivery import build_delivery_zip, check_delivery_package
from easybom.model import BomItem

SNAP = {
    "projectName": "验收修复工程",
    "projectId": "PRJ-FIX",
    "variant": "STANDARD",
    "boards": [{
        "boardId": "B1",
        "name": "主板",
        "pages": [{"name": "主图页", "uuid": "p1", "components": [
            {"designator": "R1", "componentId": "s-r1", "value": "10k", "footprint": "0603"},
            {"designator": "R2", "componentId": "s-r2", "value": "10k", "footprint": "0603"},
            {"designator": "C1", "componentId": "s-c1", "value": "100nF", "footprint": "0603"},
        ]}],
        "pcb": {"name": "主板PCB", "uuid": "pcb1", "components": [
            {"designator": "R1", "componentId": "p-r1", "footprint": "0603", "layer": "Top", "x": 0, "y": -61.849},
            {"designator": "R2", "componentId": "p-r2", "footprint": "0603", "layer": "Top", "x": 60.706, "y": 2.5},
            {"designator": "C1", "componentId": "p-c1", "footprint": "0603", "layer": "Bottom", "x": -1.25, "y": 0},
        ]},
    }],
}

BOM = (
    "位号,值,封装,制造商,料号,供应商料号,数量,分类\n"
    "R1,10k,0603,YAGEO,RC0603-10K,C25804,2 个,电阻\n"
    "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容\n"
)

CATALOG = {
    "name": "验收回归参数目录",
    "entries": {
        "C25804": {
            "mpn": "RC0603FR-0710KL",
            "manufacturer": "YAGEO",
            "category": "电阻",
            "package": "0603",
            "parameters": {"resistance": "10kΩ", "tolerance": "±1%", "power": "0.1W"},
        },
        "C14663": {
            "mpn": "CC0603KRX7R9BB104",
            "manufacturer": "YAGEO",
            "category": "电容",
            "package": "0603",
            "parameters": {
                "capacitance": "100nF", "voltage": "50V", "tolerance": "±10%",
                "dielectric": "X7R", "polarity": "nonpolarized",
            },
        },
    },
}

ITEMS = [
    BomItem(designators=["R1"], value="10k", footprint="0603", quantity=2),
    BomItem(designators=["R2"], value="10k", footprint="0603", quantity=1),
    BomItem(designators=["C1"], value="100nF", footprint="0603", quantity=1),
]


def _read_zip_json(data: bytes, suffix: str) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        name = next(n for n in zf.namelist() if n.endswith(suffix))
        return json.loads(zf.read(name).decode("utf-8"))


def _read_zip_text(data: bytes, suffix: str) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        name = next(n for n in zf.namelist() if n.endswith(suffix))
        return zf.read(name).decode("utf-8")


# ---------------------------------------------------------------------------
# P1-1 CPL 单元格单位
# ---------------------------------------------------------------------------

def test_real_eda_tsv_cell_units_preserved_to_package_manifest(tmp_path):
    """真实 V4.1.128 形态：TSV + 表头无单位 + 单元格带 mm。"""
    tsv = (
        "Designator\tDevice\tFootprint\tMid X\tMid Y\tLayer\tRotation\n"
        "R1\t10k\t0603\t60.706mm\t-61.849mm\tTop\t0\n"
        "R2\t10k\t0603\t0mm\t2.5mm\tBottom\t90\n"
        "C1\t100nF\t0603\t-1.25mm\t0.5mm\tTop\t180\n"
    )
    path = tmp_path / "PickAndPlace_20261218.txt"
    path.write_text(tsv, encoding="utf-8")
    parsed = parse_cpl(path)
    assert parsed.x_unit == "mm" and parsed.y_unit == "mm"
    assert [(r.designator, r.x, r.y) for r in parsed.rows] == [
        ("R1", 60.706, -61.849),
        ("R2", 0.0, 2.5),
        ("C1", -1.25, 0.5),
    ]
    # 0、负数、小数均保持原值；单元格单位也被记录
    assert parsed.rows[1].x == 0.0 and parsed.rows[1].y == 2.5
    assert all(r.x_unit == "mm" and r.y_unit == "mm" for r in parsed.rows)

    data, manifest = build_delivery_zip({}, ITEMS, cpl=parsed, mode="internal")
    assert manifest["cplValidation"]["ok"] is True, manifest["cplValidation"]
    cpl_text = _read_zip_text(data, "02_贴片装配/CPL.csv")
    assert "Mid X (mm)" in cpl_text and "Mid Y (mm)" in cpl_text
    assert "R1,60.706,-61.849,Top,0,0603" in cpl_text
    assert "R2,0,2.5,Bottom,90,0603" in cpl_text
    # 回读包内 CPL 仍能确认单位
    pkg_path = tmp_path / "pkg_mm.zip"
    pkg_path.write_bytes(data)
    checked = check_delivery_package(pkg_path)
    assert checked.get("ok") is True, checked.get("errors")


def test_real_eda_tsv_cell_units_mil_and_inch_alias(tmp_path):
    tsv = (
        "Designator\tFootprint\tMid X\tMid Y\tLayer\tRotation\n"
        "R1\t0603\t2390mil\t-2435mil\tTop\t0\n"
        "R2\t0603\t0mil\t12.5mil\tBottom\t270\n"
    )
    path = tmp_path / "cpl_mil.txt"
    path.write_text(tsv, encoding="utf-8")
    parsed = parse_cpl(path)
    assert parsed.x_unit == "mil" and parsed.y_unit == "mil"
    assert parsed.rows[0].x == 2390 and parsed.rows[0].y == -2435
    assert parsed.rows[1].x == 0 and parsed.rows[1].y == 12.5
    data, manifest = build_delivery_zip({}, ITEMS[:2], cpl=parsed, mode="internal")
    assert manifest["cplValidation"]["ok"] is True
    cpl_text = _read_zip_text(data, "02_贴片装配/CPL.csv")
    assert "Mid X (mil)" in cpl_text and "Mid Y (mil)" in cpl_text
    assert "R1,2390,-2435,Top,0,0603" in cpl_text

    # 表头单位 + 单元格无单位（传统 CSV）仍按表头单位保留；inches 别名归一为 in
    csv_units = parse_cpl_bytes(
        b"Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\n"
        b"R1,1.5,-2.25,Top,0,0603\nR2,0,3,Top,90,0603\n",
        "cpl.csv",
    )
    assert csv_units.x_unit == "mm" and csv_units.y_unit == "mm"
    assert csv_units.rows[0].x == 1.5 and csv_units.rows[0].y == -2.25
    # 表头写 mm，单元格写 mm 不冲突
    same = parse_cpl_bytes(
        b"Designator,Mid X (mm),Mid Y (mm),Layer,Rotation\nR1,1.5mm,-2mm,Top,0\n",
        "cpl.csv",
    )
    assert same.x_unit == "mm" and same.rows[0].y == -2
    inch = parse_cpl_bytes(
        b"Designator,Mid X (inches),Mid Y (inches),Layer,Rotation\nR1,1.5in,-2in,Top,0\n",
        "cpl_in.csv",
    )
    assert inch.x_unit == "in" and inch.y_unit == "in"
    assert inch.rows[0].x == 1.5 and inch.rows[0].y == -2


def test_cpl_unit_conflict_mixed_unknown_and_partial_rejected_readably():
    with pytest.raises(ValueError, match="与表头声明的「mm」冲突"):
        parse_cpl_bytes(
            b"Designator,Mid X (mm),Mid Y (mm),Layer,Rotation\nR1,1mm,2mil,Top,0\n",
            "conflict.csv",
        )
    with pytest.raises(ValueError, match="混用单位"):
        parse_cpl_bytes(
            b"Designator,Mid X,Mid Y,Layer,Rotation\n"
            b"R1,1mm,2mm,Top,0\nR2,3mil,4mil,Top,0\n",
            "mixed.csv",
        )
    with pytest.raises(ValueError, match="单元格单位不完整"):
        parse_cpl_bytes(
            b"Designator,Mid X,Mid Y,Layer,Rotation\n"
            b"R1,1mm,2mm,Top,0\nR2,3,4,Top,0\n",
            "partial.csv",
        )
    with pytest.raises(ValueError, match="无法识别"):
        parse_cpl_bytes(
            b"Designator,Mid X,Mid Y,Layer,Rotation\nR1,60cm,2mm,Top,0\n",
            "unknown.csv",
        )


def test_cpl_unitless_still_parsed_for_diagnostics_but_delivery_blocked(tmp_path):
    plain = parse_cpl_bytes(
        b"Designator,Mid X,Mid Y,Layer,Rotation,Footprint\nR1,1,2,Top,0,0603\n",
        "cpl.csv",
    )
    # 解析阶段仍可用于一致性诊断
    assert plain.x_unit == "" and plain.y_unit == ""
    assert plain.rows[0].x == 1 and plain.rows[0].y == 2
    with pytest.raises(ValueError, match="坐标单位未确认"):
        build_delivery_zip({}, ITEMS[:1], cpl=plain, mode="internal")

    # 正常包被篡改掉表头单位后，包检查必须仅凭 CPL 文件本身报出单位未确认
    mm = parse_cpl_bytes(
        b"Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\nR1,1,2,Top,0,0603\n",
        "cpl.csv",
    )
    good, _ = build_delivery_zip({}, ITEMS[:1], cpl=mm, mode="internal")
    out_path = tmp_path / "tampered_unitless.zip"
    with zipfile.ZipFile(io.BytesIO(good)) as src, zipfile.ZipFile(out_path, "w") as dst:
        for info in src.infolist():
            content = src.read(info.filename)
            if info.filename.endswith("02_贴片装配/CPL.csv"):
                content = content.replace(b"Mid X (mm)", b"Mid X").replace(b"Mid Y (mm)", b"Mid Y")
            dst.writestr(info, content)
    checked = check_delivery_package(out_path)
    assert checked.get("ok") is False
    assert any("CPL 坐标单位未确认" in e for e in checked.get("errors") or []), checked.get("errors")


# ---------------------------------------------------------------------------
# P1-2 参数核对结果在工作版本变化后失效
# ---------------------------------------------------------------------------

def _reset_server_state() -> None:
    server._SESSIONS.clear()
    server._AUDIT_SESSIONS.clear()
    server._CURRENT["key"] = ""
    server._VERIFY_RESULTS.clear()
    server._VERIFY_LATEST.clear()


def _procurement_check(preflight: dict) -> dict:
    return next(c for c in preflight["checklist"] if c["key"] == "procurement")


def test_parameter_verification_invalidated_after_fix_undo_and_reusable_after_reverify():
    _reset_server_state()
    server.audit_text(BOM, "verify-fix.csv",
                      context={"projectName": "验收修复工程", "projectId": "PRJ-FIX",
                               "boards": SNAP["boards"]})
    entry = server._active_entry()
    v0 = entry["workingVersion"]["versionId"]

    verified = server.run_parameter_verification({"catalog": CATALOG})
    old_vid = verified["verificationId"]
    assert entry["lastVerificationId"] == old_vid
    assert verified["workingVersionId"] == v0
    assert server.latest_verification()["verificationId"] == old_vid
    old_hash = verified["sourceBomHash"]
    assert old_hash == server._items_source_hash(entry["items"])

    # 执行数量文本自动修复；只改数量写法，raw 未变，来源哈希保持相同
    applied = server.apply_fix(None)
    assert applied["applied"] >= 1
    assert applied["versionId"] != v0
    assert entry["lastVerificationId"] == ""
    assert entry["verificationInvalidated"] is True
    assert server._items_source_hash(entry["items"]) == old_hash  # 关键：哈希相同的场景
    assert old_vid not in server._VERIFY_RESULTS
    assert server.latest_verification() is None

    pf_after_fix = server.run_preflight_check({})
    assert old_vid not in json.dumps(pf_after_fix, ensure_ascii=False)
    assert _procurement_check(pf_after_fix)["details"].get("verificationId", "") == ""

    # 第六轮保守政策：自动修复后仍有待确认事项时，REVIEW 只能导出内部审计包
    assert pf_after_fix["productionEligible"] is False
    with pytest.raises(ValueError, match="REVIEW|内部审计包"):
        server.run_package_request({"mode": "production", "manualReviewApproved": True})
    pkg_fix, manifest_fix, _ = server.run_package_request({"mode": "internal"})
    assert _read_zip_json(pkg_fix, "06_证据/verification.json").get("verificationId", "") == ""
    assert _read_zip_json(pkg_fix, "00_交付说明/检查状态.json")["procurement"]["verificationId"] == ""
    assert old_vid not in (manifest_fix.get("cplValidation") or {})
    assert old_vid not in json.dumps(manifest_fix, ensure_ascii=False)

    # 撤销后同样不能取回旧结果或把旧 ID 打进交付包
    undone = server.fix_undo()
    assert undone.get("versionId") != applied["versionId"]
    assert server.latest_verification() is None
    pf_after_undo = server.run_preflight_check({})
    assert old_vid not in json.dumps(pf_after_undo, ensure_ascii=False)
    assert _procurement_check(pf_after_undo)["details"].get("verificationId", "") == ""
    # 第五轮 P0-02：撤销回原始“2 个”写法后预检为 BLOCKED，不能用正式生产包留档，改验内部审计包
    pkg_undo, manifest_undo, _ = server.run_package_request({"mode": "internal"})
    assert _read_zip_json(pkg_undo, "06_证据/verification.json").get("verificationId", "") == ""
    assert _read_zip_json(pkg_undo, "00_交付说明/检查状态.json")["procurement"]["verificationId"] == ""
    assert old_vid not in json.dumps(manifest_undo, ensure_ascii=False)

    # 对当前版本重新核对后，新结果可正常通过 latest/预检/交付包取回
    re_verified = server.run_parameter_verification({"catalog": CATALOG})
    new_vid = re_verified["verificationId"]
    assert new_vid != old_vid
    assert entry["lastVerificationId"] == new_vid
    assert re_verified["workingVersionId"] == entry["workingVersion"]["versionId"]
    assert server.latest_verification()["verificationId"] == new_vid
    pf_new = server.run_preflight_check({})
    assert _procurement_check(pf_new)["details"].get("verificationId", "") == new_vid
    # 当前工作版本仍处于撤销后的原始状态（预检 BLOCKED），用内部包验证新核对结果可正常打包
    pkg_new, manifest_new, _ = server.run_package_request({"mode": "internal"})
    assert _read_zip_json(pkg_new, "06_证据/verification.json").get("verificationId") == new_vid
    assert _read_zip_json(pkg_new, "00_交付说明/检查状态.json")["procurement"]["verificationId"] == new_vid
    assert old_vid not in json.dumps(manifest_new, ensure_ascii=False)


def test_verification_binding_rejects_same_source_hash_different_version():
    items = [BomItem(designators=["R1"], value="10k", footprint="0603", quantity=1)]
    hash_same = server._items_source_hash(items)
    result = {
        "verificationId": "VF-OLD",
        "sourceBomHash": hash_same,
        "workingVersionId": "BOM-AAAA",
    }
    # 来源哈希相同，但绑定的工作版本已经变化：必须判定不匹配
    assert server._verify_matches_current(result, items, "", working_version_id="BOM-BBBB") is False
    assert server._verify_matches_current(result, items, "", working_version_id="BOM-AAAA") is True
    # 兼容旧结果（没有 workingVersionId）时仍按来源哈希判断
    legacy = {"verificationId": "VF-LEGACY", "sourceBomHash": server._items_source_hash(items)}
    assert server._verify_matches_current(legacy, items, "") is True


def test_invalidation_isolated_to_current_audit_session():
    _reset_server_state()
    server._VERIFY_RESULTS.update({
        "VF-A": {"verificationId": "VF-A"},
        "VF-B": {"verificationId": "VF-B"},
    })
    server._VERIFY_LATEST.update({"AUD-A": "VF-A", "AUD-B": "VF-B"})
    entry_a = {"lastVerificationId": "VF-A", "verificationInvalidated": False}
    entry_b = {"lastVerificationId": "VF-B", "verificationInvalidated": False}
    server._invalidate_entry_verification(entry_a)
    assert entry_a["lastVerificationId"] == "" and entry_a["verificationInvalidated"] is True
    assert "VF-A" not in server._VERIFY_RESULTS and "AUD-A" not in server._VERIFY_LATEST
    # 其他审计会话的结果与最新映射不受影响
    assert server._VERIFY_RESULTS.get("VF-B") == {"verificationId": "VF-B"}
    assert server._VERIFY_LATEST.get("AUD-B") == "VF-B"
    assert entry_b == {"lastVerificationId": "VF-B", "verificationInvalidated": False}