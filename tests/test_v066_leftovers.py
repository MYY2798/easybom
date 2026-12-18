"""v0.6.6 遗留问题闭环：PDF 报告、文档目录布局、企业批量生产四项检查、变更对比。"""
from __future__ import annotations

import io
import json
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from easybom.consistency import parse_cpl_bytes
from easybom.delivery import (
    MANIFEST_NAME,
    build_delivery_zip,
    check_delivery_package,
    write_delivery_package,
)
from easybom.io import load_bom
from easybom.pdf_report import build_preflight_pdf
from easybom.preflight import finding_id_for_issue, normalize_approved, normalize_waivers, preflight_bom
from easybom.rules import audit_items

REPO = Path(__file__).resolve().parent.parent

BOM_TEXT = (
    "位号,值,封装,制造商,料号,供应商料号,数量,分类\n"
    "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容\n"
)
APPROVED = {"source": "企业批准清单", "approved": ["RC0603-10K", "CC0603-100N"]}
CHANGE_OK = {"status": "applied", "transactionId": "TX-CHG-1", "revision": "REV-B",
             "changes": [{"change_id": "CH-1", "designator": "R1", "field": "value",
                          "before": "4.7k", "after": "10k", "apply_status": "applied"}]}


def _bom(tmp_path: Path, text: str = BOM_TEXT) -> Path:
    p = tmp_path / "batch.csv"
    p.write_text(text, encoding="utf-8-sig")
    return p


def _items(tmp_path: Path, text: str = BOM_TEXT):
    return load_bom(_bom(tmp_path, text))


MM_BASIS = {
    "system": "cartesian-2d", "frame": "board-absolute", "origin": "board-origin",
    "yAxis": "up", "rotationUnit": "deg", "rotationDirection": "ccw",
    "rotationConvention": "mod360", "layerConvention": "top-bottom",
    "unit": "mm", "unitSource": "test-fixture-mm",
}


def _snapshot(revision: str = "REV-B") -> dict:
    return {
        "projectName": "批量工程",
        "variant": "STANDARD",
        "revision": revision,
        "boards": [{
            "boardId": "B1", "name": "主板",
            "pages": [{"name": "主图页", "uuid": "p1", "components": [
                {"designator": "R1", "value": "10k", "footprint": "0603"},
                {"designator": "R2", "value": "10k", "footprint": "0603"},
                {"designator": "C1", "value": "100nF", "footprint": "0603"},
            ]}],
            "pcb": {"name": "主板PCB", "unit": "mm", "coordinate": dict(MM_BASIS), "components": [
                {"designator": "R1", "footprint": "0603", "layer": "Top", "x": 1, "y": 2, "rotation": 0},
                {"designator": "R2", "footprint": "0603", "layer": "Top", "x": 3, "y": 4, "rotation": 0},
                {"designator": "C1", "footprint": "0603", "layer": "Top", "x": 5, "y": 6, "rotation": 0},
            ]},
        }],
    }


def _cpl():
    text = (
        "Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\n"
        "R1,1,2,Top,0,0603\nR2,3,4,Top,0,0603\nC1,5,6,Top,0,0603\n"
    )
    return parse_cpl_bytes(text.encode("utf-8"), "cpl.csv")


def _verify() -> dict:
    return {
        "verificationId": "VF-BATCH",
        "catalog": {"name": "目录", "entries": 3},
        "items": [{"designators": [d], "status": "match"} for d in ("R1", "R2", "C1")],
        "findings": [], "summary": {"metrics": {}, "coverage": []}, "coverage": [], "parameterChecks": [],
    }


def _supply() -> dict:
    return {
        "enabled": True, "source": "立创商城", "status": "3/3 已核对",
        "coverage": {"total": 3, "checked": 3, "unchecked": 0, "failed": 0, "notFound": 0, "quotaLimited": False},
        "quotes": {"C25804": {"price": 0.02}, "C14663": {"price": 0.05}},
    }


def _batch(items, **overrides):
    kw = dict(
        snapshot=_snapshot(), cpl=_cpl(), verify_result=_verify(), supply=_supply(),
        profile="batch", revision="REV-B", approved=APPROVED, change_record=CHANGE_OK, waivers={},
    )
    kw.update(overrides)
    return preflight_bom(items, **kw)


def _checks(result: dict) -> dict:
    return {c["key"]: c for c in result["checklist"]}


def _zip_entries(data: bytes) -> tuple[str, dict[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        prefix = ""
        if MANIFEST_NAME not in names:
            roots = {n.split("/", 1)[0] for n in names if "/" in n}
            assert len(roots) == 1
            prefix = next(iter(roots)) + "/"
        return prefix.rstrip("/"), {(n[len(prefix):] if prefix else n): zf.read(n) for n in names}


def test_batch_template_requires_approved_change_waivers_delivery(tmp_path):
    items = _items(tmp_path)
    missing = _batch(items, approved=None, change_record=None, waivers=None)
    assert missing["status"] == "INCOMPLETE"
    assert set(missing["missingChecks"]) == {"approved", "change_record", "waivers", "delivery"}
    assert missing["conclusion"]["totalRequired"] == 11
    chk = _checks(missing)
    assert chk["approved"]["status"] == "missing"
    assert chk["change_record"]["status"] == "missing"
    assert chk["waivers"]["status"] == "missing"
    assert chk["delivery"]["status"] == "missing"
    assert "批准物料清单" in chk["delivery"]["message"]

    # 资料齐全 -> PASS（10/10 必需检查）
    ok = _batch(items)
    assert ok["status"] == "PASS", ok["summary"]
    assert ok["conclusion"]["completedRequired"] == ok["conclusion"]["totalRequired"] == 11
    ok_chk = _checks(ok)
    assert ok_chk["approved"]["status"] == "passed"
    assert ok_chk["change_record"]["status"] == "passed"
    assert ok_chk["waivers"]["status"] == "passed"
    assert ok_chk["delivery"]["status"] == "passed"

    # 显式无变更 + 空豁免也可以
    no_change = _batch(items, change_record={"status": "recorded", "noChange": True}, waivers={})
    assert no_change["status"] == "PASS", no_change["summary"]


def test_batch_approved_and_change_waivers_edge_cases(tmp_path):
    items = _items(tmp_path)
    # 未批准料号 -> BLOCKED，并能在阻塞列表定位
    unapproved = _batch(items, approved={"source": "清单", "approved": ["RC0603-10K"]})
    assert unapproved["status"] == "BLOCKED"
    assert _checks(unapproved)["approved"]["status"] == "failed"
    assert any(it["rule"] == "material_not_approved" and "C1" in it["designators"]
               for it in unapproved["blockingItems"])
    # 禁用料号同样阻塞
    rejected = _batch(items, approved={"source": "清单", "approved": ["RC0603-10K", "CC0603-100N"],
                                      "rejected": ["C14663"]})
    assert rejected["status"] == "BLOCKED"
    assert any(it["rule"] == "material_rejected" for it in rejected["blockingItems"])
    norm = normalize_approved({"source": "x", "approved": [
        {"supplier_pn": "C25804", "status": "approved"},
        {"mpn": "CC0603-100N", "status": "rejected"},
    ]})
    assert "C25804" in norm["parts"] and "CC0603-100N" in norm["rejected"]

    # 变更记录为 preview / 修订号不一致 -> REVIEW
    preview = _batch(items, change_record={"status": "preview", "revision": "REV-A",
                                          "changes": [{"change_id": "CH-1"}]})
    assert preview["status"] == "REVIEW"
    change_chk = _checks(preview)["change_record"]
    assert change_chk["status"] == "review"
    assert any("修订号" in x or "preview" in x for x in change_chk["details"]["reasons"])

    # 豁免缺少批准人 -> REVIEW
    waivers = {"F-12345678": {"note": "已知问题", "at": "2026-12-16"}}
    bad_waiver = _batch(items, waivers=waivers)
    assert bad_waiver["status"] == "REVIEW"
    assert _checks(bad_waiver)["waivers"]["status"] == "review"
    assert any(it["rule"] == "waiver_incomplete" for it in bad_waiver["reviewItems"])


def test_valid_waiver_suppresses_audit_issue_only_with_note_and_approver(tmp_path):
    dup_bom = BOM_TEXT + "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    items = _items(tmp_path, dup_bom)
    issues = audit_items(items)
    dup = next(i for i in issues if i.rule == "duplicate_designator")
    fid = finding_id_for_issue(dup)
    # 缺少批准人：问题仍保留且豁免待确认
    incomplete = _batch(items, waivers={fid: {"note": "研发确认合并"}})
    assert incomplete["status"] == "BLOCKED"
    # 说明与批准人齐全：审计阻塞项被有效豁免
    valid = _batch(items, waivers={fid: {"note": "研发确认合并", "approvedBy": "张工"}})
    assert valid["status"] == "PASS", valid["summary"]
    assert _checks(valid)["bom_audit"]["status"] == "passed"
    assert any(x["findingId"] == fid for x in valid["waivedAuditIssues"])
    norm = normalize_waivers({fid: {"note": "n", "approvedBy": "a"}})
    assert norm[fid]["valid"] is True


def test_pdf_report_is_real_pdf_and_delivery_contains_change_diff(tmp_path):
    items = _items(tmp_path)
    pre = _batch(items)
    pdf = build_preflight_pdf(pre, mode="production", project_name="批量工程")
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
    # Windows 内嵌微软雅黑体积更大；Linux 无中文字体时回退 CID 字体（STSong-Light）体积约 7 KB，仍为真实 PDF
    assert len(pdf) > 3_000

    # 上一版 BOM：把 R1 改为 4.7k，验证版本对比与显式变更记录写入交付包
    old_text = BOM_TEXT.replace("R1,10k,0603", "R1,4.7k,0603", 1)
    old_items = _items(tmp_path, old_text)
    data, manifest = build_delivery_zip(
        pre, items, bom_text=BOM_TEXT, bom_name="batch.csv", snapshot=_snapshot(), cpl=_cpl(),
        verify_result=_verify(), supply=_supply(), mode="internal",
        fix_record=CHANGE_OK, previous_items=old_items, previous_bom_name="上一版.csv",
    )
    prefix, entries = _zip_entries(data)
    assert entries["04_审计报告/综合审计报告.pdf"].startswith(b"%PDF-")
    fix_record = json.loads(entries["05_工程变更/修复记录.json"].decode("utf-8"))
    assert fix_record.get("transactionId") == "TX-CHG-1" or fix_record.get("transaction_id") == "TX-CHG-1"
    summary_csv = entries["05_工程变更/变更摘要.csv"].decode("utf-8-sig")
    assert "CH-1" in summary_csv and "4.7k" in summary_csv and "10k" in summary_csv
    diff_html = entries["05_工程变更/版本对比报告.html"].decode("utf-8")
    assert "上一版.csv" in diff_html and "batch.csv" in diff_html
    assert "EasyBOM 改版对比报告" in diff_html
    out = write_delivery_package(data, tmp_path / "full.zip")
    check = check_delivery_package(out)
    assert check["ok"] is True, check["errors"]
    assert check["schemaVersion"] == "1.1"
    assert manifest["rootFolder"] == prefix

    # 没有上一版 BOM 时版本对比报告明确说明未对比，不伪造差异
    data2, _ = build_delivery_zip(
        pre, items, bom_text=BOM_TEXT, bom_name="batch.csv", snapshot=_snapshot(), cpl=_cpl(),
        verify_result=_verify(), supply=_supply(), mode="production",
    )
    _, entries2 = _zip_entries(data2)
    diff2 = entries2["05_工程变更/版本对比报告.html"].decode("utf-8")
    assert "未提供上一版本 BOM" in diff2
    fix2 = json.loads(entries2["05_工程变更/修复记录.json"].decode("utf-8"))
    assert fix2["generatedFromAudit"] is True and fix2["status"] == "preview"


def test_cli_batch_package_with_approved_change_previous(tmp_path):
    bom = _bom(tmp_path)
    old = tmp_path / "old.csv"
    old.write_text(BOM_TEXT.replace("R1,10k,0603", "R1,4.7k,0603", 1), encoding="utf-8-sig")
    cpl = tmp_path / "cpl.csv"
    cpl.write_text(
        "Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\n"
        "R1,1,2,Top,0,0603\nR2,3,4,Top,0,0603\nC1,5,6,Top,0,0603\n", encoding="utf-8",
    )
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
    supply = tmp_path / "supply.json"
    supply.write_text(json.dumps(_supply(), ensure_ascii=False), encoding="utf-8")
    approved = tmp_path / "approved.json"
    approved.write_text(json.dumps(APPROVED, ensure_ascii=False), encoding="utf-8")
    change = tmp_path / "change.json"
    change.write_text(json.dumps(CHANGE_OK, ensure_ascii=False), encoding="utf-8")
    waivers = tmp_path / "waivers.json"
    waivers.write_text("{}", encoding="utf-8")
    out = tmp_path / "batch.zip"
    proc = subprocess.run(
        [sys.executable, "-m", "easybom", "package", str(bom), "--snapshot", str(snapshot),
         "--cpl", str(cpl), "--supply", str(supply), "--approved", str(approved),
         "--change-record", str(change), "--waivers", str(waivers), "--previous-bom", str(old),
         "--profile", "batch", "--revision", "REV-B", "--mode", "internal", "--json", "-o", str(out)],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
    )
    assert proc.returncode == 0, proc.stderr
    manifest = json.loads(proc.stdout)
    # 未提供参数目录/供应链，batch 的采购核对无法通过 -> INCOMPLETE；生产包必须拒绝，内部审计包可留档
    assert manifest["status"] == "INCOMPLETE"
    assert manifest["packageMode"] == "internal"
    check = check_delivery_package(out)
    assert check["ok"] is True, check["errors"]
    _, entries = _zip_entries(out.read_bytes())
    assert "04_审计报告/综合审计报告.pdf" in entries
    assert "CH-1" in entries["05_工程变更/变更摘要.csv"].decode("utf-8-sig")


def test_legacy_flat_v065_package_still_checks_ok(tmp_path):
    """旧 v0.6.5 扁平结构（schema 1.0）仍可被校验器识别。"""
    import hashlib
    files = {
        "00_交付说明/README.html": b"<html>readme</html>",
        "00_交付说明/检查状态.json": b"{}",
        "00_交付说明/未完成检查清单.csv": b"key\n",
        "01_BOM/BOM_原始.csv": b"a\n",
        "05_报告/综合审计报告.html": b"<html>report</html>",
    }
    manifest = {
        "schemaVersion": "1.0", "packageMode": "production", "status": "PASS",
        "files": [{"path": p, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
                  for p, b in sorted(files.items())],
        "excludedForProduction": ["内部价格"],
    }
    manifest_bytes = json.dumps(manifest).encode("utf-8")
    all_files = dict(files)
    all_files[MANIFEST_NAME] = manifest_bytes
    sums = "\n".join(f"{hashlib.sha256(all_files[p]).hexdigest()}  {p}" for p in sorted(all_files)) + "\n"
    all_files["SHA256SUMS.txt"] = sums.encode("utf-8")
    out = tmp_path / "legacy.zip"
    with zipfile.ZipFile(out, "w") as zf:
        for p, b in all_files.items():
            zf.writestr(p, b)
    res = check_delivery_package(out)
    # 第五轮 P1-03：旧版扁平包结构仍完整，但缺少生产资格字段，必须明确不能用于正式生产
    assert res["integrityOk"] is True
    assert res["productionEligible"] is False
    assert res["ok"] is False
    assert any("productionEligible" in e or "cplSnapshotValidation" in e or "deliveryTask" in e for e in res["errors"])
    assert res["schemaVersion"] == "1.0"


@pytest.fixture()
def base_url():
    from easybom import server as server_mod
    server_mod._SESSIONS.clear()
    server_mod._HISTORY.clear()
    server_mod._AUDIT_SESSIONS.clear()
    server_mod._CURRENT["key"] = ""
    server_mod._VERIFY_RESULTS.clear()
    server_mod._VERIFY_LATEST.clear()
    httpd, url = server_mod.serve_in_thread(port=0)
    try:
        yield url
    finally:
        httpd.shutdown()
        httpd.server_close()


def _post_raw(url: str, payload: dict):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        return resp.headers, resp.read()


def test_server_batch_preflight_and_package_with_pdf(tmp_path, base_url):
    headers, body = _post_raw(base_url + "/api/audit", {"bomText": BOM_TEXT, "name": "批量板.csv"})
    cpl_text = (
        "Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\n"
        "R1,1,2,Top,0,0603\nR2,3,4,Top,0,0603\nC1,5,6,Top,0,0603\n"
    )
    _post_raw(base_url + "/api/project/snapshot", {"snapshot": _snapshot()})
    payload = {
        "profile": "batch", "revision": "REV-B", "cplText": cpl_text,
        "approved": APPROVED, "changeRecord": CHANGE_OK, "waivers": {},
        "previousBomText": BOM_TEXT.replace("R1,10k,0603", "R1,4.7k,0603", 1),
        "previousBomName": "上一版.csv", "mode": "production",
    }
    # 无参数目录/供应链 -> 企业批量检查 INCOMPLETE：正式生产包必须拒绝，内部审计包才允许留档
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _post_raw(base_url + "/api/package", payload)
    assert excinfo.value.code == 400
    payload_internal = dict(payload, mode="internal")
    _, body = _post_raw(base_url + "/api/package", payload_internal)
    _, entries = _zip_entries(body)
    manifest = json.loads(entries[MANIFEST_NAME].decode("utf-8"))
    assert manifest["status"] == "INCOMPLETE"
    assert manifest["packageMode"] == "internal"
    assert entries["04_审计报告/综合审计报告.pdf"].startswith(b"%PDF-")
    assert "上一版.csv" in entries["05_工程变更/版本对比报告.html"].decode("utf-8")
    # 内部审计包保留参考价格明细，但 manifest 明确 productionEligible=false
    assert "03_采购/参考价格明细.csv" in entries
    assert manifest.get("productionEligible") is False
    out = write_delivery_package(body, tmp_path / "srv_batch.zip")
    check = check_delivery_package(out)
    assert check["ok"] is True, check["errors"]

    # 仅传核心三样，batch 四项必需不再报缺失
    payload2 = {
        "profile": "batch", "cplText": cpl_text, "snapshot": _snapshot(),
        "approved": APPROVED, "changeRecord": CHANGE_OK, "waivers": {},
        "mode": "internal",
    }
    (base_url + "/api/package")
    _, body2 = _post_raw(base_url + "/api/package", payload2)
    _, entries2 = _zip_entries(body2)
    manifest2 = json.loads(entries2[MANIFEST_NAME].decode("utf-8"))
    assert manifest2["status"] == "INCOMPLETE"
    state = json.loads(entries2["00_交付说明/检查状态.json"].decode("utf-8"))
    failed_keys = {c["key"] for c in state["checklist"] if c["required"] and c["status"] in {"missing", "skipped"}}
    assert "approved" not in failed_keys and "change_record" not in failed_keys and "waivers" not in failed_keys
    assert {"procurement", "supply", "estimate"} <= failed_keys