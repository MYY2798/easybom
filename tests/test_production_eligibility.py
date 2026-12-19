"""第五轮 P0-02/P1-03/T01-T11：统一生产交付资格策略与交付包独立检查器。"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from easybom.delivery import build_delivery_zip, check_delivery_package
from easybom.eda_basis import EDA_PCB_COORDINATE_BASIS
from easybom.model import BomItem
from easybom.preflight import preflight_bom
from easybom.production_policy import (
    DELIVERY_TASKS,
    evaluate_production_eligibility,
    resolve_delivery_task,
)

MM_BASIS = dict(EDA_PCB_COORDINATE_BASIS, unit="mm", unitSource="test-fixture-mm")


def _snap(r1_x: float = 1.0, r1_y: float = 2.0) -> dict:
    return {
        "schemaVersion": "2.0", "source": "eda_page", "edaVersion": "4.1.128",
        "projectId": "P-ELIG", "projectName": "资格测试", "variant": "STANDARD",
        "boards": [{
            "boardId": "B1", "name": "主板", "pages": [],
            "pcb": {
                "docId": "d1", "name": "PCB", "uuid": "PCB-1", "unit": "mm",
                "coordinate": dict(MM_BASIS),
                "components": [
                    {"designator": "R1", "x": r1_x, "y": r1_y, "rotation": 0,
                     "layer": "Top", "docName": "PCB", "docUuid": "PCB-1", "docId": "d1"},
                ],
            },
        }],
    }


def _cpl(x: float = 1.0, y: float = 2.0):
    text = (
        "Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\n"
        f"R1,{x},{y},Top,0,0603\n"
    )
    from easybom.consistency import parse_cpl_bytes
    return parse_cpl_bytes(text.encode("utf-8"), "cpl.csv")


def _items(with_procurement_keys: bool = True) -> list[BomItem]:
    kwargs = dict(mpn="RC0603FR-0710KL", supplier_pn="C25804") if with_procurement_keys else {}
    return [BomItem(designators=["R1"], value="10k", footprint="0603", quantity=1, **kwargs)]


def _pf(status="PASS", *, task="smt_assembly", scope="smt", manual=False, extra=None) -> dict:
    out = {
        "status": status, "profile": "smt", "deliveryTask": task, "assemblyScope": scope,
        "manualReviewApproved": manual, "checklist": [],
    }
    if extra:
        out.update(extra)
    return out


def _pass_val(compared=1, matched=1, mismatched=0, unverified=0) -> dict:
    return {"status": "PASSED", "checked": True, "compared": compared, "matched": matched,
            "mismatched": mismatched, "unverifiedCount": unverified, "reason": "ok"}


def _rewrite_zip(src: Path, dst: Path, *, manifest_update=None, cpl_text: str | None = None) -> None:
    """重写生产 ZIP 并同步 manifest.files 与 SHA256SUMS，用于制造“只有业务检查能发现”的篡改样本。"""
    def _sha(b: bytes) -> str:
        return hashlib.sha256(b).hexdigest()
    with zipfile.ZipFile(src) as zf:
        entries = {i.filename: zf.read(i.filename) for i in zf.infolist() if not i.is_dir()}
    root = next((n.split("/", 1)[0] for n in entries if n.endswith("/manifest.json")), "")
    prefix = root + "/" if root else ""
    manifest_rel = prefix + "manifest.json"
    sums_rel = prefix + "SHA256SUMS.txt"
    cpl_rel = prefix + "02_贴片装配/CPL.csv"
    manifest = json.loads(entries[manifest_rel].decode("utf-8"))
    changed_rels = set()
    if cpl_text is not None:
        entries[cpl_rel] = cpl_text.encode("utf-8")
        changed_rels.add("02_贴片装配/CPL.csv")
    if manifest_update is not None:
        manifest_update(manifest)
        changed_rels.add("manifest.json")
    for item in manifest.get("files") or []:
        rel = item.get("path")
        if rel in changed_rels or rel == "02_贴片装配/CPL.csv":
            blob = entries[prefix + rel]
            item["size"] = len(blob)
            item["sha256"] = _sha(blob)
    entries[manifest_rel] = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    lines = []
    for name in sorted(entries):
        if name == sums_rel:
            continue
        rel = name[len(prefix):] if prefix else name
        lines.append(f"{_sha(entries[name])}  {rel}")
    entries[sums_rel] = ("\n".join(lines) + "\n").encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(entries):
            zf.writestr(name, entries[name])
    dst.write_bytes(buf.getvalue())


def test_resolve_delivery_task_matrix_and_conflicts():
    assert resolve_delivery_task("smt")["deliveryTask"] == "smt_assembly"
    assert resolve_delivery_task("strict")["deliveryTask"] == "smt_assembly"
    assert resolve_delivery_task("batch")["deliveryTask"] == "smt_assembly"
    assert resolve_delivery_task("personal")["deliveryTask"] == "bom_procurement"
    assert resolve_delivery_task("offline")["deliveryTask"] == "bom_procurement"
    assert resolve_delivery_task("", "仅采购")["deliveryTask"] == "bom_procurement"
    assert resolve_delivery_task("", "人工装配")["deliveryTask"] == "manual_assembly"
    assert resolve_delivery_task("personal", "smt_assembly")["deliveryTask"] == "smt_assembly"
    assert resolve_delivery_task("personal", "smt_assembly")["requiresCoordinateValidation"] is True
    # 删除 CPL/省略字段不能把 SMT 降级为不适用；未知/冲突值必须阻断
    conflict = resolve_delivery_task("smt", "smt_assembly", "none")
    assert conflict["conflicts"]
    unknown = resolve_delivery_task("personal", "unknown_task")
    assert unknown["conflicts"] and unknown["deliveryTask"] == ""
    assert all(t in DELIVERY_TASKS for t in ("smt_assembly", "bom_procurement", "manual_assembly"))


def test_evaluate_production_eligibility_matrix():
    # PASS + 坐标 PASSED -> 放行
    r = evaluate_production_eligibility(preflight=_pf(), snapshot_validation=_pass_val(),
                                        cpl_present=True, cpl_validation_ok=True)
    assert r["eligible"] is True and r["productionEligible"] is True

    # v0.6.7 第六轮保守政策：REVIEW 即使记录人工确认，也不能直接放行正式生产包
    unapproved = evaluate_production_eligibility(
        preflight=_pf("REVIEW"), snapshot_validation=_pass_val(), cpl_present=True)
    assert unapproved["eligible"] is False
    assert any(b["code"] == "preflight_review_unapproved" for b in unapproved["blockers"])
    approved_pf = _pf("REVIEW", manual=True)
    approved = evaluate_production_eligibility(preflight=approved_pf, snapshot_validation=_pass_val(),
                                               cpl_present=True)
    assert approved["eligible"] is False
    assert approved["manualReviewApproved"] is True
    assert any(b["code"] == "preflight_review_not_production_ready" for b in approved["blockers"])

    # BLOCKED / INCOMPLETE / 缺失状态不得放行
    for status in ("BLOCKED", "INCOMPLETE", "", "WHATEVER"):
        res = evaluate_production_eligibility(preflight=_pf(status), snapshot_validation=_pass_val(),
                                              cpl_present=True)
        assert res["eligible"] is False, status

    # 预检 stale / 过期阻断
    assert evaluate_production_eligibility(
        preflight=_pf(extra={"staleDuringCheck": True}), snapshot_validation=_pass_val(),
        cpl_present=True)["eligible"] is False
    assert evaluate_production_eligibility(
        preflight=_pf(extra={"projectStale": True}), snapshot_validation=_pass_val(),
        cpl_present=True)["eligible"] is False

    # SMT：缺 CPL、NOT_APPLICABLE、UNVERIFIED、FAILED、缺失结果全部阻断
    assert evaluate_production_eligibility(
        preflight=_pf(), snapshot_validation=_pass_val(), cpl_present=False)["eligible"] is False
    for status in ("NOT_APPLICABLE", "UNVERIFIED", "FAILED", "", None):
        sv = {"status": status, "checked": False, "compared": 0, "matched": 0, "mismatched": 0}
        assert evaluate_production_eligibility(
            preflight=_pf(), snapshot_validation=sv, cpl_present=True)["eligible"] is False

    # 声称 PASSED 但计数不自洽（未实际比较/有误差）也阻断
    for bad in (_pass_val(compared=0, matched=0), _pass_val(matched=0),
                _pass_val(mismatched=1, matched=0), _pass_val(unverified=1),
                dict(_pass_val(), checked=False)):
        assert evaluate_production_eligibility(
            preflight=_pf(), snapshot_validation=bad, cpl_present=True)["eligible"] is False

    # 非 SMT 独立 BOM 采购：无 CPL 合法；带 CPL 则必须 PASSED
    bom_pf = _pf(task="bom_procurement", scope="none")
    assert evaluate_production_eligibility(
        preflight=bom_pf, snapshot_validation={"status": "NOT_APPLICABLE"}, cpl_present=False)["eligible"] is True
    assert evaluate_production_eligibility(
        preflight=bom_pf, snapshot_validation=_pass_val(), cpl_present=True)["eligible"] is True
    for status in ("UNVERIFIED", "FAILED", "NOT_APPLICABLE", "MISSING"):
        assert evaluate_production_eligibility(
            preflight=bom_pf, snapshot_validation={"status": status, "checked": False},
            cpl_present=True)["eligible"] is False
    # 人工装配无 CPL 不误阻断
    manual_pf = _pf(task="manual_assembly", scope="manual")
    assert evaluate_production_eligibility(
        preflight=manual_pf, snapshot_validation={"status": "NOT_APPLICABLE"}, cpl_present=False)["eligible"] is True

    # CPL 回读失败永远阻断；预检必需检查 failed/missing 也不能被 PASS 掩盖
    assert evaluate_production_eligibility(
        preflight=_pf(), snapshot_validation=_pass_val(), cpl_present=True,
        cpl_validation_ok=False)["eligible"] is False
    failed_check_pf = _pf(extra={"checklist": [
        {"key": "procurement", "label": "参数核对", "required": True, "status": "failed"}]})
    assert evaluate_production_eligibility(
        preflight=failed_check_pf, snapshot_validation=_pass_val(), cpl_present=True)["eligible"] is False


def test_preflight_coordinate_checklist_four_states_and_task_inference():
    items = _items()
    snap = _snap(1.0, 2.0)
    passed = preflight_bom(items, snapshot=snap, cpl=_cpl(1.0, 2.0), profile="smt")
    assert passed["status"] == "PASS", passed["summary"]
    assert passed["deliveryTask"] == "smt_assembly"
    assert passed["requiresCoordinateValidation"] is True
    coord = next(c for c in passed["checklist"] if c["key"] == "coordinate_validation")
    assert coord["status"] == "passed" and coord["required"] is True
    assert passed["productionEligible"] is True and passed["blockingReasons"] == []

    failed = preflight_bom(items, snapshot=snap, cpl=_cpl(3.0066, 2.0), profile="smt")
    coord_f = next(c for c in failed["checklist"] if c["key"] == "coordinate_validation")
    assert coord_f["status"] == "failed"
    assert failed["productionEligible"] is False
    assert any("坐标" in r or "FAILED" in r for r in failed["blockingReasons"])

    # 有 CPL 但快照缺坐标基准 -> UNVERIFIED；缺快照 PCB 数据 -> NOT_APPLICABLE，两者都不得通过
    snap_no_basis = copy.deepcopy(snap)
    snap_no_basis["boards"][0]["pcb"].pop("unit")
    snap_no_basis["boards"][0]["pcb"].pop("coordinate")
    unverified = preflight_bom(items, snapshot=snap_no_basis, cpl=_cpl(1.0, 2.0), profile="smt")
    coord_u = next(c for c in unverified["checklist"] if c["key"] == "coordinate_validation")
    assert coord_u["status"] == "failed"
    assert coord_u["details"]["status"] == "UNVERIFIED"
    assert unverified["productionEligible"] is False
    assert any("UNVERIFIED" in r or "未完成验证" in r for r in unverified["blockingReasons"])

    no_snapshot = preflight_bom(items, cpl=_cpl(1.0, 2.0), profile="smt")
    coord_ns = next(c for c in no_snapshot["checklist"] if c["key"] == "coordinate_validation")
    assert coord_ns["details"]["status"] == "NOT_APPLICABLE"
    assert no_snapshot["productionEligible"] is False

    # SMT 缺少 CPL -> 清单标记 missing，原始状态 NOT_APPLICABLE 也被明确阻断（T08/T09）
    missing = preflight_bom(items, snapshot=snap, profile="smt")
    coord_m = next(c for c in missing["checklist"] if c["key"] == "coordinate_validation")
    assert coord_m["status"] == "missing"
    assert coord_m["details"]["status"] == "NOT_APPLICABLE"
    assert missing["productionEligible"] is False
    assert any("必须提供 CPL" in r for r in missing["blockingReasons"])

    # 低风险独立 BOM 采购任务：无 CPL 不误阻断
    bom = preflight_bom(items, snapshot=snap, profile="personal")
    assert bom["deliveryTask"] == "bom_procurement"
    assert bom["requiresCoordinateValidation"] is False
    assert bom["productionEligible"] is True, bom["blockingReasons"]


def test_delivery_build_and_check_production_vs_internal_matrix(tmp_path):
    items = _items()
    snap = _snap(1.0, 2.0)
    good_cpl = _cpl(1.0, 2.0)
    bad_cpl = _cpl(3.0066, 2.0)

    # 合法正式生产包：生成并通过独立检查
    pf_ok = preflight_bom(items, snapshot=snap, cpl=good_cpl, profile="smt")
    data, manifest = build_delivery_zip(pf_ok, items, snapshot=snap, cpl=good_cpl, mode="production")
    assert manifest["productionEligible"] is True
    assert manifest["deliveryTask"] == "smt_assembly"
    assert manifest["requiresCoordinateValidation"] is True
    assert manifest["cplSnapshotValidation"]["status"] == "PASSED"
    assert manifest["cplSha256"] and len(manifest["cplSha256"]) == 64
    good_zip = tmp_path / "good.zip"
    good_zip.write_bytes(data)
    checked = check_delivery_package(good_zip)
    assert checked["ok"] is True, checked["errors"]
    assert checked["integrityOk"] is True and checked["productionEligible"] is True
    assert checked["productionBlockers"] == []

    # T01/T02：旧 CPL FAILED 正式阻断；新 CPL PASSED 放行
    pf_old = preflight_bom(items, snapshot=snap, cpl=bad_cpl, profile="smt")
    assert pf_old["cplSnapshotValidation"]["status"] == "FAILED"
    with pytest.raises(ValueError, match="不满足正式生产交付条件|坐标一致性校验失败"):
        build_delivery_zip(pf_old, items, snapshot=snap, cpl=bad_cpl, mode="production")
    # 内部审计包在 FAILED 状态仍可生成，但明确标记不可生产
    internal_data, internal_manifest = build_delivery_zip(
        pf_old, items, snapshot=snap, cpl=bad_cpl, mode="internal")
    assert internal_manifest["packageMode"] == "internal"
    assert internal_manifest["productionEligible"] is False
    assert internal_manifest["cplSnapshotValidation"]["status"] == "FAILED"
    internal_zip = tmp_path / "internal.zip"
    internal_zip.write_bytes(internal_data)
    checked_int = check_delivery_package(internal_zip)
    assert checked_int["ok"] is True, checked_int["errors"]
    assert checked_int["productionEligible"] is False

    # T08：SMT 缺 CPL 正式阻断，内部包允许诊断留档
    pf_nocpl = preflight_bom(items, snapshot=snap, profile="smt")
    with pytest.raises(ValueError, match="CPL|坐标"):
        build_delivery_zip(pf_nocpl, items, snapshot=snap, cpl=None, mode="production")
    int_nocpl_data, _ = build_delivery_zip(pf_nocpl, items, snapshot=snap, cpl=None, mode="internal")
    assert len(int_nocpl_data) > 1000

    # v0.6.7 第六轮：REVIEW 只能导出内部审计包；即使记录人工确认也不能直接转正式生产
    review_items = _items(with_procurement_keys=False)
    pf_review = preflight_bom(review_items, snapshot=snap, profile="personal")
    assert pf_review["status"] == "REVIEW", pf_review["summary"]
    assert pf_review["productionEligible"] is False
    with pytest.raises(ValueError, match="REVIEW|内部审计包"):
        build_delivery_zip(pf_review, review_items, snapshot=snap, cpl=None, mode="production")
    pf_review_ok = preflight_bom(review_items, snapshot=snap, profile="personal",
                                 manual_review_approved=True)
    assert pf_review_ok["manualReviewApproved"] is True
    assert pf_review_ok["productionEligible"] is False
    with pytest.raises(ValueError, match="REVIEW|人工确认|内部审计包"):
        build_delivery_zip(pf_review_ok, review_items, snapshot=snap, cpl=None, mode="production")
    r_data, r_manifest = build_delivery_zip(pf_review_ok, review_items, snapshot=snap,
                                            cpl=None, mode="internal")
    assert r_manifest["productionEligible"] is False and r_manifest["packageMode"] == "internal"
    assert len(r_data) > 1000

    # T10：独立 BOM 采购任务合法放行，不误阻断
    r_items = _items()
    pf_bom = preflight_bom(r_items, snapshot=snap, profile="personal")
    b_data, b_manifest = build_delivery_zip(pf_bom, r_items, snapshot=snap, cpl=None, mode="production")
    assert b_manifest["deliveryTask"] == "bom_procurement"
    assert b_manifest["requiresCoordinateValidation"] is False
    assert b_manifest["productionEligible"] is True
    b_zip = tmp_path / "bom_only.zip"
    b_zip.write_bytes(b_data)
    assert check_delivery_package(b_zip)["ok"] is True


def test_check_delivery_package_detects_tampering_and_verified_cpl_replacement(tmp_path):
    items = _items()
    snap = _snap(1.0, 2.0)
    cpl = _cpl(1.0, 2.0)
    pf = preflight_bom(items, snapshot=snap, cpl=cpl, profile="smt")
    data, _ = build_delivery_zip(pf, items, snapshot=snap, cpl=cpl, mode="production")
    good = tmp_path / "good.zip"
    good.write_bytes(data)

    # T11：验证后把包内 CPL 换成旧坐标而更新文件哈希——cplSha256 绑定必须识别
    replaced = tmp_path / "replaced_cpl.zip"
    old_cpl_text = (
        "Designator,Mid X(mm),Mid Y(mm),Layer,Rotation,Footprint\n"
        "R1,3.0066,2,Top,0,0603\n"
    )
    _rewrite_zip(good, replaced, cpl_text=old_cpl_text)
    res_rep = check_delivery_package(replaced)
    assert res_rep["ok"] is False
    assert res_rep["productionEligible"] is False
    assert any("cplSha256" in e or "CPL 实际文件" in e for e in res_rep["errors"]), res_rep["errors"]

    # 篡改 manifest.productionEligible=false（同时更新哈希，结构完整但资格虚假）必须阻断
    claimed_false = tmp_path / "eligible_false.zip"
    _rewrite_zip(good, claimed_false, manifest_update=lambda m: m.__setitem__("productionEligible", False))
    res_false = check_delivery_package(claimed_false)
    assert res_false["ok"] is False and res_false["productionEligible"] is False
    assert any("productionEligible" in e for e in res_false["errors"]), res_false["errors"]

    # 篡改 manifest 声称 PASSED 但 compared=0 且更新哈希：计数自洽检查必须阻断
    def _zero_compared(m):
        m["cplSnapshotValidation"] = dict(m["cplSnapshotValidation"], compared=0, matched=0)
    zero_zip = tmp_path / "zero_compared.zip"
    _rewrite_zip(good, zero_zip, manifest_update=_zero_compared)
    res_zero = check_delivery_package(zero_zip)
    assert res_zero["ok"] is False and res_zero["productionEligible"] is False
    assert any("compared=0" in e or "少比" in e or "计数不自洽" in e for e in res_zero["errors"]), res_zero["errors"]

    # 篡改 manifest.deliveryTask 为空：资格无法确认 -> 阻断
    empty_task = tmp_path / "no_task.zip"
    _rewrite_zip(good, empty_task, manifest_update=lambda m: m.__setitem__("deliveryTask", ""))
    res_task = check_delivery_package(empty_task)
    assert res_task["ok"] is False and res_task["productionEligible"] is False
    assert any("deliveryTask" in e for e in res_task["errors"]), res_task["errors"]