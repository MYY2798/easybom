"""v0.6.7 第六轮：发布前生产正确性回归（分类、严格审批、任务冲突、CPL 失效）。"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from easybom import server
from easybom.cpl import CplParseResult, CplRow, check_bom_cpl, classify_bom_item
from easybom.eda_basis import EDA_PCB_COORDINATE_BASIS
from easybom.io import load_bom
from easybom.model import BomItem
from easybom.production_policy import (
    evaluate_production_eligibility,
    parse_manual_review_approved,
    resolve_delivery_task,
)

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "output" / "v067_production" / "manual_gui" / "test_files"

BOM = (
    "位号,值,封装,制造商,料号,供应商料号,数量\n"
    "R1,10k,0603,YAGEO,RC0603FR-0710KL,C25804,1\n"
    "C1,100nF,0603,YAGEO,CC0603KRX7R9BB104,C14663,1\n"
)
GOOD_CPL = (
    "Designator,Mid X(mm),Mid Y(mm),Layer,Rotation,Footprint\n"
    "R1,60.2996,-49.911,Top,180,0603\n"
    "C1,67.818,-35.052,Top,0,0603\n"
)


def _snapshot() -> dict:
    return {
        "schemaVersion": "2.0", "source": "eda_page", "edaVersion": "4.1.128",
        "projectId": "PRJ-R6", "projectName": "第六轮回归板", "variant": "STANDARD",
        "boards": [{
            "boardId": "B1", "name": "主板",
            "pages": [{
                "sheetId": "S1", "name": "主图", "uuid": "S1",
                "components": [
                    {"designator": "R1", "value": "10k", "footprint": "0603", "docName": "S1", "docUuid": "S1"},
                    {"designator": "C1", "value": "100nF", "footprint": "0603", "docName": "S1", "docUuid": "S1"},
                ],
            }],
            "pcb": {
                "docId": "D1", "name": "PCB", "uuid": "PCB-1", "unit": "mil",
                "coordinate": dict(EDA_PCB_COORDINATE_BASIS),
                "components": [
                    {"designator": "R1", "x": 2374, "y": -1965, "rotation": 180, "layer": "Top",
                     "docName": "PCB", "docUuid": "PCB-1", "docId": "D1"},
                    {"designator": "C1", "x": 2670, "y": -1380, "rotation": 0, "layer": "Top",
                     "docName": "PCB", "docUuid": "PCB-1", "docId": "D1"},
                ],
            },
        }],
    }


@pytest.fixture()
def base_url():
    server._SESSIONS.clear()
    server._HISTORY.clear()
    server._AUDIT_SESSIONS.clear()
    server._CURRENT["key"] = ""
    server._VERIFY_RESULTS.clear()
    server._VERIFY_LATEST.clear()
    server._REQ.audit_id = ""
    httpd, url = server.serve_in_thread(port=0)
    try:
        yield url
    finally:
        httpd.shutdown()
        httpd.server_close()


def _post_json(url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_raw(url: str, body: bytes, content_type: str = "text/csv") -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers={"Content-Type": content_type}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, resp.read()


def _post_raw_err(url: str, body: bytes) -> tuple[int, dict]:
    with pytest.raises(urllib.error.HTTPError) as exc:
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "text/csv"}, method="POST")
        urllib.request.urlopen(req, timeout=30)
    return exc.value.code, json.loads(exc.value.read().decode("utf-8", "ignore"))


# ---------------------------------------------------------------------------
# 1) SMT/插件分类：真实工程 26 器件全部为通孔/插件，不再误算 SMT
# ---------------------------------------------------------------------------
def test_real_project_26_components_are_through_hole_not_smt():
    bom_path = FIXTURES / "base_bom.csv"
    if not bom_path.exists():
        pytest.skip("缺少真实工程调查夹具（仅本地验收环境有）")
    items = load_bom(bom_path)
    roles = [classify_bom_item(it) for it in items]
    assert len(roles) == 18
    assert set(roles) == {"through_hole"}, list(zip([it.designators for it in items], roles))
    assert sum(len(it.designators) for it in items) == 26
    assert all(classify_bom_item(it) != "smt" for it in items)


def test_classification_uses_footprint_policy_and_unknown_not_default_smt():
    assert classify_bom_item(BomItem(designators=["R1"], footprint="R0402", category="电阻")) == "smt"
    assert classify_bom_item(BomItem(designators=["Q1"], footprint="S8550P_TO-92", category="三极管")) == "through_hole"
    assert classify_bom_item(BomItem(designators=["R1"], footprint="Res_1/4W", category="电阻")) == "through_hole"
    assert classify_bom_item(BomItem(designators=["X1"], footprint="HC-49US_L11.5-W4.5-P4.88")) == "through_hole"
    assert classify_bom_item(BomItem(designators=["U5"], footprint="MODULE-TH_LCM1602K")) == "through_hole"
    # 显式用户策略优先于封装推断
    explicit_smt = BomItem(designators=["R1"], footprint="Res_1/4W", raw={"贴装方式": "SMT贴片"})
    assert classify_bom_item(explicit_smt) == "smt"
    explicit_th = BomItem(designators=["R1"], footprint="R0402", raw={"装配方式": "插件/手焊"})
    assert classify_bom_item(explicit_th) == "through_hole"
    # 冲突策略 / 缺封装都必须人工确认，不能默认 SMT
    assert classify_bom_item(BomItem(designators=["R1"], footprint="R0402", raw={"装配方式": "贴片/插件"})) == "needs_review"
    assert classify_bom_item(BomItem(designators=["R1"], footprint="")) == "needs_review"


def test_needs_review_item_warns_and_is_not_required_in_cpl():
    items = [BomItem(designators=["R1"], footprint="", quantity=1, row_number=2)]
    parsed = CplParseResult(rows=[], has_layer=False, has_rotation=False, has_package=False)
    result = check_bom_cpl(items, parsed)
    assert result["smtExpected"] == 0
    assert result["skippedReasons"]["needsReview"] == 1
    assert any(i.rule == "assembly_class_unknown" and i.level == "Warning" for i in result["issues"])


# ---------------------------------------------------------------------------
# 2) manualReviewApproved 严格布尔 + 保守生产政策
# ---------------------------------------------------------------------------
def test_manual_review_flag_only_accepts_strict_bool():
    assert parse_manual_review_approved({}) is False
    assert parse_manual_review_approved({"manualReviewApproved": True}) is True
    assert parse_manual_review_approved({"manual_review_approved": False}) is False
    for bad in ("false", "true", 0, 1, "", None, [], {}):
        with pytest.raises(ValueError):
            parse_manual_review_approved({"manualReviewApproved": bad})
    with pytest.raises(ValueError, match="冲突"):
        parse_manual_review_approved({"manualReviewApproved": True, "manual_review_approved": False})


def test_review_never_unlocks_production_even_with_manual_flag():
    sv = {"status": "PASSED", "checked": True, "compared": 1, "matched": 1,
          "mismatched": 0, "unverifiedCount": 0}
    pf = {"status": "REVIEW", "profile": "smt", "deliveryTask": "smt_assembly",
          "manualReviewApproved": True, "checklist": []}
    res = evaluate_production_eligibility(preflight=pf, snapshot_validation=sv,
                                          cpl_present=True, manual_review_approved=True)
    assert res["eligible"] is False and res["manualReviewApproved"] is True
    assert any(b["code"] == "preflight_review_not_production_ready" for b in res["blockers"])


# ---------------------------------------------------------------------------
# 3) 交付任务 / 装配范围冲突不再静默降级
# ---------------------------------------------------------------------------
def test_delivery_task_conflicts_not_silently_downgraded():
    for prof, scope in (("smt", "none"), ("smt", "manual")):
        res = resolve_delivery_task(prof, "", scope)
        assert res["deliveryTask"] == "smt_assembly"
        assert res["requiresCoordinateValidation"] is True
        assert res["conflicts"], (prof, scope)
    # personal + 显式 SMT 范围也不能被静默吞掉
    assert resolve_delivery_task("personal", "", "smt")["conflicts"]
    # strict 模板 + 显式仅采购任务：显式任务生效，不要求坐标
    explicit = resolve_delivery_task("strict", "bom_procurement", "")
    assert explicit["deliveryTask"] == "bom_procurement"
    assert explicit["requiresCoordinateValidation"] is False
    assert explicit["conflicts"] == []
    # 未知任务 / 未知范围 / 未知模板都要阻断
    assert resolve_delivery_task("personal", "no_such_task")["conflicts"]
    assert resolve_delivery_task("personal", "", "no_such_scope")["conflicts"]
    assert resolve_delivery_task("no_such_profile")["conflicts"]


# ---------------------------------------------------------------------------
# 4) HTTP：CPL 换文件失败/空文件/坏格式后旧 PASS 立即失效；txt/tsv 支持
# ---------------------------------------------------------------------------
def _prepare_audited_session(base_url: str) -> None:
    audit = _post_json(base_url + "/api/audit", {"bomText": BOM, "name": "board.csv"})
    assert audit.get("ok", True) is True
    _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot()})
    status, body = _post_raw(base_url + "/api/cpl-check?name=good.csv", GOOD_CPL.encode("utf-8"))
    assert status == 200
    assert json.loads(body.decode("utf-8"))["cplSnapshotValidation"]["status"] == "PASSED"


def test_failed_cpl_upload_clears_previous_pass_and_blocks_production(base_url):
    _prepare_audited_session(base_url)
    pf_ok = _post_json(base_url + "/api/preflight", {"profile": "smt"})
    assert pf_ok["status"] == "PASS" and pf_ok["productionEligible"] is True

    code, err = _post_raw_err(base_url + "/api/cpl-check?name=broken.csv", b"this is not cpl")
    assert code == 400 and err.get("cplCleared") is True and err.get("activeCpl") == {}

    # 旧 PASS 必须已经失效：重新预检缺 CPL 被阻断，正式包 HTTP 400
    pf_after = _post_json(base_url + "/api/preflight", {"profile": "smt"})
    assert pf_after["productionEligible"] is False
    assert pf_after["status"] in {"BLOCKED", "INCOMPLETE", "REVIEW"}
    assert any("CPL" in r or "坐标" in r for r in pf_after.get("blockingReasons") or [])
    code2, _ = _post_raw_err(base_url + "/api/package",
                             json.dumps({"profile": "smt", "mode": "production"}).encode("utf-8"))
    assert code2 == 400


def test_empty_and_unsupported_cpl_upload_also_clear_previous_state(base_url):
    _prepare_audited_session(base_url)
    code, err = _post_raw_err(base_url + "/api/cpl-check?name=empty.csv", b"")
    assert code == 400 and err.get("cplCleared") is True and err.get("activeCpl") == {}
    pf = _post_json(base_url + "/api/preflight", {"profile": "smt"})
    assert pf["productionEligible"] is False

    _post_raw(base_url + "/api/cpl-check?name=good.csv", GOOD_CPL.encode("utf-8"))
    code2, err2 = _post_raw_err(base_url + "/api/cpl-check?name=cpl.pdf", b"%PDF-1.4 not a cpl")
    assert code2 == 400 and err2.get("cplCleared") is True
    assert "不支持" in err2.get("error", "")
    pf2 = _post_json(base_url + "/api/preflight", {"profile": "smt"})
    assert pf2["productionEligible"] is False


def test_txt_and_tsv_cpl_upload_are_accepted(base_url):
    audit = _post_json(base_url + "/api/audit", {"bomText": BOM, "name": "board.csv"})
    assert audit.get("ok", True) is True
    _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot()})
    tsv = GOOD_CPL.replace(",", "\t")
    status, body = _post_raw(base_url + "/api/cpl-check?name=cpl.tsv", tsv.encode("utf-8"))
    res = json.loads(body.decode("utf-8"))
    assert status == 200 and res["cplSnapshotValidation"]["status"] == "PASSED"
    status2, body2 = _post_raw(base_url + "/api/cpl-check?name=cpl.txt", GOOD_CPL.encode("utf-8"))
    res2 = json.loads(body2.decode("utf-8"))
    assert status2 == 200 and res2["cplSnapshotValidation"]["status"] == "PASSED"
    assert res2["cplFileName"] == "cpl.txt"


def test_http_manual_review_bool_rejects_string_number_and_conflict(base_url):
    _post_json(base_url + "/api/audit", {"bomText": BOM, "name": "board.csv"})
    _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot()})
    _post_raw(base_url + "/api/cpl-check?name=good.csv", GOOD_CPL.encode("utf-8"))
    for payload in (
        {"profile": "smt", "manualReviewApproved": "false"},
        {"profile": "smt", "manualReviewApproved": "true"},
        {"profile": "smt", "manualReviewApproved": 1},
        {"profile": "smt", "manualReviewApproved": None},
        {"profile": "smt", "manualReviewApproved": True, "manual_review_approved": False},
    ):
        with pytest.raises(urllib.error.HTTPError) as exc:
            _post_json(base_url + "/api/preflight", payload)
        assert exc.value.code == 400, payload
    ok = _post_json(base_url + "/api/preflight", {"profile": "smt", "manualReviewApproved": False})
    assert ok["status"] == "PASS" and ok["manualReviewApproved"] is False


def test_http_task_conflict_and_explicit_bom_task(base_url):
    _post_json(base_url + "/api/audit", {"bomText": BOM, "name": "board.csv"})
    _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot()})
    _post_raw(base_url + "/api/cpl-check?name=good.csv", GOOD_CPL.encode("utf-8"))
    conflict = _post_json(base_url + "/api/preflight", {"profile": "smt", "assemblyScope": "none"})
    assert conflict["deliveryTask"] == "smt_assembly"
    assert conflict["productionEligible"] is False
    assert any("冲突" in r for r in conflict.get("blockingReasons") or [])
    explicit = _post_json(base_url + "/api/preflight", {"profile": "strict", "deliveryTask": "bom_procurement"})
    assert explicit["deliveryTask"] == "bom_procurement"
    assert explicit["requiresCoordinateValidation"] is False
    unknown = _post_json(base_url + "/api/preflight", {"profile": "smt", "deliveryTask": "unknown"})
    assert unknown["productionEligible"] is False
    assert any("未知" in r for r in unknown.get("blockingReasons") or [])