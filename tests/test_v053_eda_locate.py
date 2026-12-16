"""v0.5.3 EDA 点击定位与审计任务上下文绑定测试。"""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from easybom import server
from easybom.server_page import PAGE_HTML

ROOT = Path(__file__).resolve().parent.parent
BOM_TEXT = (
    "位号,备注,值,封装,数量,制造商料号,供应商料号,分类\n"
    "R1,10k,10k,0603,2 个,MPN-R1,S1,电阻\n"
    "C1,100nF,100nF,0603,1,MPN-C1,S2,电容\n"
)


def _request(url, method="GET", payload=None, audit_id=""):
    headers = {"User-Agent": "easybom-test"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if audit_id:
        headers["X-EasyBOM-Audit-Id"] = audit_id
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_audit_payload_has_audit_id_context_and_plan_binding():
    server._SESSIONS.clear(); server._AUDIT_SESSIONS.clear(); server._HISTORY.clear(); server._CURRENT["key"] = ""
    ctx = {"source": "eda", "projectName": "测试工程", "boardCount": 1,
           "boards": [{"name": "主板", "pages": ["主图页"], "pcb": "主板PCB"}]}
    payload = server.audit_text(BOM_TEXT, "测试工程.csv", context=ctx)
    aid = payload.get("auditId")
    assert aid and aid.startswith("A-")
    assert payload["context"]["projectName"] == "测试工程"
    assert payload["fix"].get("auditId") == aid
    preview = server.fix_preview()
    assert preview["auditId"] == aid and preview["plan"]["auditId"] == aid
    applied = server.apply_fix([a["changeId"] for a in preview["plan"]["actions"] if a.get("kind") == "auto"][:1])
    assert applied["record"]["auditId"] == aid and applied["record"]["audit_id"] == aid


def test_audit_id_header_isolates_two_boards_in_parallel():
    server._SESSIONS.clear(); server._AUDIT_SESSIONS.clear(); server._HISTORY.clear(); server._CURRENT["key"] = ""
    httpd, base = server.serve_in_thread(port=0)
    try:
        bom_a = BOM_TEXT
        bom_b = (
            "位号,备注,值,封装,数量,制造商料号,供应商料号,分类\n"
            "U1,STM32F103,STM32F103, LQFP48,1,MPN-U1,S-U1,MCU\n"
        )
        _, pa = _request(base + "/api/audit", "POST", {"bomText": bom_a, "name": "A板.csv", "mode": "offline"})
        aid_a = pa["auditId"]
        _, pb = _request(base + "/api/audit", "POST", {"bomText": bom_b, "name": "B板.csv", "mode": "offline"})
        aid_b = pb["auditId"]
        assert aid_a != aid_b
        # 默认取最近一次（B 板）
        _, latest = _request(base + "/api/latest")
        assert latest["auditId"] == aid_b and latest["source"] == "B板.csv"
        # 标签页 A 带自己的 auditId 请求，仍拿到 A 板，不被 B 板覆盖
        _, latest_a = _request(base + "/api/latest", audit_id=aid_a)
        assert latest_a["auditId"] == aid_a and latest_a["source"] == "A板.csv"
        _, preview_a = _request(base + "/api/fix/preview", "POST", {}, audit_id=aid_a)
        assert preview_a["auditId"] == aid_a and preview_a["source"] == "A板.csv"
        _, applied_a = _request(base + "/api/fix/apply", "POST", {}, audit_id=aid_a)
        assert applied_a["record"]["source"] == "A板.csv" and applied_a["record"]["auditId"] == aid_a
        # 不带 header 的会话（B）不受影响
        _, preview_b = _request(base + "/api/fix/preview", "POST", {}, audit_id=aid_b)
        assert preview_b["auditId"] == aid_b and preview_b["source"] == "B板.csv"
    finally:
        httpd.shutdown(); httpd.server_close()


def test_page_contains_eda_locate_controls_and_context_binding():
    html = PAGE_HTML
    for needle in [
        "X-EasyBOM-Audit-Id", "edaLocBtn", "copyDesBtn", "locateInEda",
        "jumpToLocateCandidate", "edaLocateDocs", "sch_SelectControl",
        "pcb_SelectControl", "zoomToSelectedPrimitives", "doSelectPrimitives",
        "getCurrentProjectInfo", "projectContext", "locateBox",
        # 改版对比的新增/删除行：服务端 designators 是字符串，前端不能直接 .join
        "Array.isArray(it.designators)",
    ]:
        assert needle in html, needle


def test_eda_capabilities_doc_records_verified_sdk_apis():
    doc = (ROOT / "docs" / "eda-capabilities.md").read_text(encoding="utf-8")
    assert "sch_PrimitiveComponent.getAll" in doc
    assert "sch_SelectControl.doSelectPrimitives" in doc
    assert "zoomToSelectedPrimitives" in doc
    assert "allSchematicPages" in doc and "未打开" in doc
    assert "pcb_PrimitiveComponent.getAll" in doc