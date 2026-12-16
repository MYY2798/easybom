"""v0.6.1 参数目录导入、可信度指标、身份匹配、证据隔离与 Benchmark 回归测试。"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from easybom.catalog import (
    catalog_entries_from_lcsc_cache,
    catalog_payload_from_bytes,
    entries_from_supply_items,
    import_catalog,
    validate_catalog_payload,
    write_catalog_template,
)
from easybom.io import BomItem, load_bom
from easybom.verify import ParameterCatalog, verify_bom_file, verify_bom_text, verify_items

REPO = Path(__file__).resolve().parent.parent


def _xlsx_bytes(rows_by_sheet: dict[str, list[list]]) -> bytes:
    import io

    from openpyxl import Workbook

    wb = Workbook()
    first = True
    for name, rows in rows_by_sheet.items():
        ws = wb.active if first else wb.create_sheet()
        ws.title = name
        first = False
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_import_catalog_csv_aliases_gbk_and_manual_mapping():
    text = (
        "采购料号,厂商,型号,分类,参数值,精度,额定功率,封装,供应商链接,数据时间,神秘列\n"
        "C25804,YAGEO,RC0603FR-0710KL,电阻,10kΩ,±1%,1/8W,0603,https://item.szlcsc.com/C25804.html,2026-12-16,abc\n"
        "C25805,YAGEO,CC0603KRX7R9BB104,电容,100nF,±10%,,0603,,2026-12-16,def\n"
    )
    payload = import_catalog(text.encode("gb18030"), filename="供应商目录.csv")
    assert len(payload["entries"]) == 2
    e0 = payload["entries"][0]
    assert e0["supplier_pn"] == "C25804"
    assert e0["parameters"]["resistance"] == "10kΩ"
    assert e0["parameters"]["power"] == "1/8W"
    assert e0["package"] == "0603"
    assert e0["rawFields"]["神秘列"] == "abc"
    rep = payload["importReport"]
    assert "神秘列" in rep["unknownHeaders"]
    assert rep["mappedFields"].get("采购料号") == "supplier_pn"
    # 电容 nominal_value 根据分类推断为 capacitance
    assert payload["entries"][1]["parameters"]["capacitance"] == "100nF"


def test_template_roundtrip_xlsx_and_notes_sheet_skipped(tmp_path):
    tpl = write_catalog_template(tmp_path / "模板.xlsx")
    from openpyxl import load_workbook

    wb = load_workbook(tpl)
    ws = wb["参数目录"]
    assert ws.cell(row=1, column=1).value == "supplier_pn"
    # 填入一行并保存，再导入；填写说明工作表不应产生 issue
    ws.append(["C25804", "立创商城", "YAGEO", "RC0603FR-0710KL", "电阻", "10kΩ",
               "±1%", "", "0.1W", "0603", "", "", "", "", "", "", "", "https://item.szlcsc.com/C25804.html", "2026-12-16"])
    wb.save(tpl)
    payload = catalog_payload_from_bytes(tpl.read_bytes(), "模板.xlsx")
    assert len(payload["entries"]) == 1
    assert payload["entries"][0]["parameters"]["resistance"] == "10kΩ"
    assert payload["importReport"]["issues"] == []
    sheets = payload["importReport"]["sheets"]
    assert any(s.get("name") == "填写说明" and s.get("skipped") for s in sheets)


def test_import_catalog_xlsx_multisheet_and_duplicate_sources_conflict():
    data = _xlsx_bytes({
        "电阻": [
            ["supplier_pn", "manufacturer", "mpn", "category", "nominal_value", "tolerance", "package"],
            ["C1", "YAGEO", "R-10K", "电阻", "10kΩ", "±1%", "0603"],
            ["C1", "YAGEO", "R-10K", "电阻", "4.7kΩ", "±1%", "0603"],
        ],
        "电容": [
            ["供应商料号", "制造商", "MPN", "类别", "容值", "耐压", "介质", "封装", "极性"],
            ["C2", "YAGEO", "C-100N", "电容", "100nF", "50V", "X7R", "0603", "无极性"],
        ],
    })
    payload = catalog_payload_from_bytes(data, "多表目录.xlsx")
    assert len(payload["entries"]) == 2
    c1 = next(e for e in payload["entries"] if e["supplier_pn"] == "C1")
    assert len(c1["sources"]) == 2
    report = validate_catalog_payload(payload)
    assert report["ok"]
    assert any("10kΩ" in w and "4.7kΩ" in w for w in report["warnings"])


def test_validate_catalog_reports_bad_units_without_crash():
    report = validate_catalog_payload([
        {"supplier_pn": "C1", "mpn": "R1", "category": "电阻", "parameters": {"resistance": "badvalue"}},
        {"supplier_pn": "", "parameters": {}},
    ])
    assert not report["ok"]
    assert any("badvalue" in i["reason"] for i in report["issues"])
    assert any("缺少 supplier_pn" in e for e in report["errors"])


def test_new_metrics_and_independent_checks_on_sample():
    result = verify_bom_file(
        REPO / "cases" / "verify_bom.csv",
        ParameterCatalog.from_file(REPO / "cases" / "verify_catalog.json"),
    )
    s = result["summary"]
    # 旧字段保留兼容
    assert s["coverage"]["required"] == 144 and s["coverage"]["compared"] == 140
    assert s["coverage"]["percent"] == 97.2
    metrics = s["metrics"]
    # 身份 19/21（排除 DNP）；总检查项把未匹配/缺料号也计入分母
    assert metrics["identity_match_rate"]["numerator"] == 19
    assert metrics["identity_match_rate"]["denominator"] == 21
    assert s["parameterCheckCount"] == len(result["parameterChecks"]) == 156
    assert s["checkStatusCounts"]["source_conflict"] == 1
    assert s["checkStatusCounts"]["identity_unresolved"] == 12
    # 140/156 是目录参数可获取率；可比较与完成率都不含冲突项
    assert metrics["catalog_parameter_coverage"]["numerator"] == 140
    assert metrics["comparable_rate"]["numerator"] == 139
    assert metrics["verification_completion_rate"]["numerator"] == 139
    assert metrics["verification_completion_rate"]["denominator"] == 156
    assert all(0 <= (m["percentage"] or 0) <= 100 for m in metrics.values())
    # 每条检查都有状态、分母口径和证据编号数组
    for c in result["parameterChecks"]:
        assert c["checkId"].startswith("PC-")
        assert c["applicable"] is True
        assert isinstance(c["evidenceIds"], list)


def test_mpn_exact_not_substring_and_ambiguous_mpn_not_auto_picked():
    # 旧实现用子串会把短料号误判为一致；现在必须整料号相等
    item = BomItem(designators=["R1"], value="10k", footprint="0603", manufacturer="YAGEO",
                   mpn="RC0603FR-0710K", supplier_pn="C25804", raw={})
    cat = ParameterCatalog.from_obj({
        "C25804": {"mpn": "RC0603FR-0710KL", "manufacturer": "YAGEO", "category": "电阻",
                   "package": "0603", "parameters": {"resistance": "10kΩ"}}
    })
    r = verify_items([item], cat)
    assert any(f["rule"] == "supplier_mpn_mismatch" for f in r["findings"])

    # 两个供应商料号共用同一 MPN 且 BOM 未给 supplier_pn：必须报身份歧义，不自动选
    ambiguous_item = BomItem(designators=["R2"], value="10k", footprint="0603", manufacturer="YAGEO",
                             mpn="RC0603FR-0710KL", supplier_pn="", raw={})
    amb_cat = ParameterCatalog.from_obj([
        {"supplier_pn": "C1", "mpn": "RC0603FR-0710KL", "manufacturer": "YAGEO", "category": "电阻",
         "package": "0603", "parameters": {"resistance": "10kΩ"}},
        {"supplier_pn": "C2", "mpn": "RC0603FR-0710KL", "manufacturer": "YAGEO", "category": "电阻",
         "package": "0603", "parameters": {"resistance": "4.7kΩ"}},
    ])
    r2 = verify_items([ambiguous_item], amb_cat)
    assert r2["summary"]["ambiguousIdentity"] == 1
    assert r2["items"][0]["status"] == "ambiguous_identity"
    assert r2["summary"]["inCatalog"] == 0
    assert any("身份存在歧义" in i["summary"] for i in r2["items"])
    assert any(c["status"] == "ambiguous" for c in r2["parameterChecks"])


def test_supply_reuse_helper_and_lcsc_cache(tmp_path):
    entries = entries_from_supply_items([
        {"part_number": "C25804", "package": "0603", "raw": {"productModel": "RC0603FR-0710KL"}},
        {"part_number": "C999", "mpn": "X1", "parameters": {"resistance": "1kΩ"}},
    ])
    assert entries[0]["supplier_pn"] == "C25804" and entries[0]["mpn"] == "RC0603FR-0710KL"
    assert entries[1]["parameters"]["resistance"] == "1kΩ"

    cache = tmp_path / "lcsc_cache.json"
    cache.write_text(json.dumps({
        "C25804": {"found": True, "fetched_at": 1765900000,
                   "info": {"package": "0603", "raw": {"productModel": "RC0603FR-0710KL"}}}
    }), encoding="utf-8")
    found = catalog_entries_from_lcsc_cache(["C25804"], cache_path=cache)
    assert len(found) == 1
    assert found[0]["package"] == "0603" and found[0]["source"] == "立创商城缓存"


def test_cli_catalog_commands_and_verify_with_csv_catalog(tmp_path):
    out_tpl = tmp_path / "tpl.csv"
    p = subprocess.run([sys.executable, "-m", "easybom", "catalog", "template", "-o", str(out_tpl)],
                       cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0 and out_tpl.exists()

    csv_cat = tmp_path / "cat.csv"
    csv_cat.write_text(
        "供应商料号,制造商,型号,分类,标称值,精度,额定功率,封装\n"
        "C1,YAGEO,R-10K,电阻,10kΩ,±1%,0.1W,0603\n",
        encoding="utf-8-sig",
    )
    out_json = tmp_path / "cat.json"
    p = subprocess.run([sys.executable, "-m", "easybom", "catalog", "import", str(csv_cat), "-o", str(out_json)],
                       cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0 and out_json.exists()
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["entries"][0]["supplier_pn"] == "C1"

    p = subprocess.run([sys.executable, "-m", "easybom", "catalog", "validate", str(out_json)],
                       cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr

    # verify 直接读取 CSV 目录
    bom = tmp_path / "bom.csv"
    bom.write_text("位号,参数值,封装,数量,制造商料号,供应商料号,分类,精度,额定功率\n"
                   "R1,10k,0603,1,R-10K,C1,电阻,±1%,0.1W\n", encoding="utf-8-sig")
    p = subprocess.run([sys.executable, "-m", "easybom", "verify", str(bom), "--catalog", str(csv_cat), "--json"],
                       cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr
    data = json.loads(p.stdout)
    assert data["summary"]["errorCount"] == 0
    assert data["summary"]["metrics"]["verification_completion_rate"]["percentage"] == 100.0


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


def _post_json(url: str, payload: dict, headers: dict | None = None):
    data = json.dumps(payload).encode("utf-8")
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, method="POST", headers=h)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_server_catalog_import_template_and_file_upload(base_url):
    csv_cat = (
        "supplier_pn,manufacturer,mpn,category,nominal_value,tolerance,rated_power,package\n"
        "C25804,YAGEO,RC0603FR-0710KL,电阻,10kΩ,±1%,0.1W,0603\n"
    ).encode("utf-8")
    req = urllib.request.Request(base_url + "/api/catalog/import?name=demo.csv", data=csv_cat, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    assert len(payload["entries"]) == 1 and payload["importReport"]["format"] == "csv"

    # verify 用 catalogFileBase64 上传 CSV 目录
    bom_text = "位号,参数值,封装,数量,制造商,制造商料号,供应商料号,分类,精度,额定功率\nR1,10k,0603,1,YAGEO,RC0603FR-0710KL,C25804,电阻,±1%,0.1W\n"
    status, data = _post_json(base_url + "/api/verify", {
        "bomText": bom_text, "name": "bom.csv",
        "catalogName": "cat.csv",
        "catalogFileBase64": base64.b64encode(csv_cat).decode("ascii"),
    })
    assert status == 200 and data["summary"]["errorCount"] == 0
    assert data["parserVersion"] == "0.6.1"
    assert data["sourceBomHash"] and data["sourceCatalogHash"]
    assert all(ev.get("verificationId") == data["verificationId"] for ev in data["evidence"])

    # 模板接口保存到下载目录
    with urllib.request.urlopen(base_url + "/api/catalog/template?format=csv", timeout=15) as resp:
        tpl = json.loads(resp.read().decode("utf-8"))
    assert tpl["filename"].endswith(".csv") and Path(tpl["path"]).exists()
    Path(tpl["path"]).unlink(missing_ok=True)


def test_server_evidence_isolation_by_audit_and_verification(base_url):
    bom_a = "位号,参数值,封装,数量,制造商料号,供应商料号,分类\nR1,10k,0603,1,R-10K,C1,电阻\n"
    cat_a = {"C1": {"mpn": "R-10K", "category": "电阻", "package": "0603", "parameters": {"resistance": "4.7kΩ"}}}
    bom_b = "位号,参数值,封装,数量,制造商料号,供应商料号,分类\nR9,100nF,0603,1,C-100N,C9,电容\n"
    cat_b = {"C9": {"mpn": "C-100N", "category": "电容", "package": "0603", "parameters": {"capacitance": "10nF"}}}

    _, a = _post_json(base_url + "/api/verify", {"bomText": bom_a, "catalog": cat_a, "name": "a.csv"},
                      headers={"X-EasyBOM-Audit-Id": "audit-A"})
    _, b = _post_json(base_url + "/api/verify", {"bomText": bom_b, "catalog": cat_b, "name": "b.csv"},
                      headers={"X-EasyBOM-Audit-Id": "audit-B"})
    assert a["evidence"][0]["evidenceId"] == b["evidence"][0]["evidenceId"] == "EV-000001"
    assert a["auditId"] == "audit-A" and b["auditId"] == "audit-B"

    # 按 verificationId + evidenceId 回查必须严格隔离
    def _get(url):
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    ea = _get(f"{base_url}/api/verifications/{a['verificationId']}/evidence/EV-000001")
    eb = _get(f"{base_url}/api/verifications/{b['verificationId']}/evidence/EV-000001")
    assert ea["designators"] == ["R1"] and ea["verificationId"] == a["verificationId"]
    assert eb["designators"] == ["R9"] and eb["verificationId"] == b["verificationId"]
    va = _get(f"{base_url}/api/verifications/{a['verificationId']}")
    assert va["summary"]["metrics"]["identity_match_rate"]["denominator"] == 1

    # 不存在的组合返回 404
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"{base_url}/api/verifications/{a['verificationId']}/evidence/EV-999999", timeout=10)
    assert exc.value.code == 404


def test_server_reuses_supply_cache_when_requested(base_url, tmp_path, monkeypatch):
    cache = tmp_path / "cache.json"
    cache.write_text(json.dumps({
        "C25804": {"found": True, "fetched_at": 1765900000,
                   "info": {"package": "0603", "raw": {"productModel": "RC0603FR-0710KL"}}}
    }), encoding="utf-8")
    monkeypatch.setenv("EASYBOM_LCSC_CACHE", str(cache))
    bom_text = "位号,参数值,封装,数量,制造商,制造商料号,供应商料号,分类\nR1,10k,0603,1,YAGEO,RC0603FR-0710KL,C25804,电阻\n"
    _post_json(base_url + "/api/audit", {"bomText": bom_text, "name": "bom.csv"})
    # 目录只收录另一个缺字段料号，不提供参数；复用缓存后应并入 C25804 的 package/mpn
    catalog = {"entries": {"C99999": {"mpn": "X999", "category": "电阻"}}}
    status, data = _post_json(base_url + "/api/verify", {"catalog": catalog, "reuseSupply": True})
    assert status == 200
    assert data["catalog"]["entries"] == 2
    assert data["summary"]["inCatalog"] == 1


def test_benchmark_includes_verify_cases_and_no_regression():
    from easybom.benchmark import compare_reports, run_benchmark

    report = run_benchmark(REPO / "benchmark" / "datasets")
    case_ids = {c["caseId"] for c in report["cases"]}
    assert {"REG-verify-all-rules", "REG-verify-clean"} <= case_ids
    clean = next(c for c in report["cases"] if c["caseId"] == "REG-verify-clean")
    assert clean["counts"]["fp"] == 0 and clean["counts"]["fn"] == 0
    all_rules = next(c for c in report["cases"] if c["caseId"] == "REG-verify-all-rules")
    assert all_rules["counts"]["tp"] == 20 and all_rules["counts"]["fp"] == 0 and all_rules["counts"]["fn"] == 0
    rule_names = {r["rule"] for r in report["rules"]}
    assert "resistance_mismatch" in rule_names and "parameter_source_conflict" in rule_names
    baseline = json.loads((REPO / "benchmark" / "baselines" / "v0.5.0.json").read_text(encoding="utf-8"))
    diff = compare_reports(baseline, report)
    assert diff["hasRegression"] is False
    assert any(r["status"] == "improved" and r["rule"] == "resistance_mismatch" for r in diff["perRule"])