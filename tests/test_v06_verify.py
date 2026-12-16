"""v0.6 采购料号参数交叉核对回归测试。"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from easybom.parameters import (
    format_value,
    parse_capacitance,
    parse_current,
    parse_dcr,
    parse_dielectric,
    parse_inductance,
    parse_parameter,
    parse_polarity,
    parse_power,
    parse_resistance,
    parse_tolerance,
    parse_voltage,
)
from easybom.verify import (
    VERIFY_RULES,
    ParameterCatalog,
    verification_html,
    verification_markdown,
    verify_bom_file,
    verify_bom_text,
    verify_items,
)
from easybom.io import load_bom

REPO = Path(__file__).resolve().parents[1]


def test_parameter_parsers_cover_engineering_units():
    assert parse_resistance("10k") == pytest.approx(10_000)
    assert parse_resistance("4.7MΩ") == pytest.approx(4_700_000)   # 大写 M 兆欧
    assert parse_resistance("4m7") == pytest.approx(0.0047)         # 小写 m 毫欧 / R 记法
    assert parse_resistance("4R7") == pytest.approx(4.7)
    assert parse_resistance("103") == pytest.approx(10_000)
    assert parse_resistance("10kΩ ±1%") == pytest.approx(10_000)
    assert parse_resistance("1MΩ") == pytest.approx(1_000_000)
    assert parse_resistance("1mΩ") == pytest.approx(0.001)
    assert parse_resistance("1meg") == pytest.approx(1_000_000)

    assert parse_capacitance("100nF") == pytest.approx(100e-9)
    assert parse_capacitance("10uF") == pytest.approx(10e-6)
    assert parse_capacitance("104") == pytest.approx(100e-9)
    assert parse_inductance("10uH") == pytest.approx(10e-6)
    assert parse_inductance("100nH") == pytest.approx(100e-9)
    assert parse_inductance("2.2mH") == pytest.approx(2.2e-3)
    assert parse_inductance("10") is None   # 电感纯数字缺单位不猜

    assert parse_tolerance("±1%") == pytest.approx(0.01)
    assert parse_tolerance("0.1%") == pytest.approx(0.001)
    assert parse_power("100mW") == pytest.approx(0.1)
    assert parse_power("1/10W") == pytest.approx(0.1)
    assert parse_voltage("50VDC") == pytest.approx(50)
    assert parse_voltage("100mV") == pytest.approx(0.1)
    assert parse_current("500mA") == pytest.approx(0.5)
    assert parse_dcr("30mΩ") == pytest.approx(0.03)
    assert parse_dielectric("NP0") == "C0G"
    assert parse_polarity("无极性") == "nonpolarized"   # 不能先被“极性”子串截胡
    assert parse_polarity("有极性") == "polarized"
    assert parse_parameter("resistance", "10k") == pytest.approx(10_000)
    assert "10k" in format_value("resistance", 10_000)
    # 规则层委托同一解析口径：大写 M 不再被旧实现小写成毫欧，无极性不再误判
    from easybom.rules import _parse_resistor
    assert _parse_resistor("4.7MΩ") == pytest.approx(4_700_000)


def test_sample_catalog_covers_all_18_rules_and_statuses():
    catalog = ParameterCatalog.from_file(REPO / "cases" / "verify_catalog.json")
    result = verify_bom_file(REPO / "cases" / "verify_bom.csv", catalog)

    rules_seen = {f["rule"] for f in result["findings"]}
    assert rules_seen == set(VERIFY_RULES)
    assert len(VERIFY_RULES) == 18

    by_ref = {tuple(it["designators"]): it for it in result["items"]}
    assert by_ref[("R1",)]["status"] == "match"
    assert by_ref[("C1",)]["status"] == "match"
    assert by_ref[("L1",)]["status"] == "match"
    assert by_ref[("R2",)]["status"] == "mismatch"
    assert by_ref[("R9",)]["status"] == "not_in_catalog"
    assert by_ref[("R10",)]["status"] == "skipped_dnp"
    assert by_ref[("D1",)]["status"] == "skipped_non_passive"

    summary = result["summary"]
    assert summary["notInCatalog"] == 1
    assert summary["skippedDnp"] == 1
    assert summary["skippedNonPassive"] == 1
    assert summary["noPartNumber"] == 1
    assert summary["errorCount"] >= 1 and summary["warningCount"] >= 1 and summary["infoCount"] >= 1
    assert 0 < summary["coverage"]["percent"] <= 100

    # 缺目录字段 / 缺少料号都只能是 Info，不能误报成参数错误
    r8 = [f for f in by_ref[("R8",)]["issues"] if f["rule"] == "parameter_verification_incomplete"]
    assert r8 and r8[0]["level"] == "Info"
    r11 = [f for f in by_ref[("R11",)]["issues"] if f["rule"] == "parameter_verification_incomplete"]
    assert r11 and r11[0]["level"] == "Info"
    # 目录未收录料号不计为参数错误
    assert by_ref[("R9",)]["issues"] == []

    # 证据编号连续唯一，问题引用的证据都能查到
    ev_ids = [ev["evidenceId"] for ev in result["evidence"]]
    assert ev_ids == [f"EV-{i:06d}" for i in range(1, len(ev_ids) + 1)]
    ev_set = set(ev_ids)
    for f in result["findings"]:
        if f["evidenceId"]:
            assert f["evidenceId"] in ev_set

    # 报告渲染
    md = verification_markdown(result)
    assert "采购料号参数核对报告" in md and "参数覆盖率" in md and "证据链" in md
    html = verification_html(result)
    assert "EasyBOM 采购料号参数核对报告" in html and "R1" in html


def test_source_conflict_is_warning_and_identical_sources_do_not_conflict():
    bom = load_bom(REPO / "cases" / "verify_bom.csv")
    target = next(it for it in bom if it.designators == ["R1"])
    catalog = ParameterCatalog.from_obj({
        "C25804": {
            "mpn": target.mpn, "manufacturer": target.manufacturer,
            "category": "电阻", "package": "0603",
            "sources": [
                {"name": "来源A", "parameters": {"resistance": "10kΩ", "tolerance": "±1%", "power": "0.1W"}},
                {"name": "来源B", "parameters": {"resistance": "10k", "tolerance": "1%", "power": "100mW"}},
            ],
        }
    })
    result = verify_items([target], catalog)
    assert result["findings"] == []
    assert result["items"][0]["status"] == "match"

    conflict_catalog = ParameterCatalog.from_obj({
        "C25804": {
            "mpn": target.mpn, "manufacturer": target.manufacturer,
            "category": "电阻", "package": "0603",
            "sources": [
                {"name": "来源A", "parameters": {"resistance": "10kΩ", "tolerance": "±1%", "power": "0.1W"}},
                {"name": "来源B", "parameters": {"resistance": "12kΩ", "tolerance": "±1%", "power": "0.1W"}},
            ],
        }
    })
    result2 = verify_items([target], conflict_catalog)
    conflict = [f for f in result2["findings"] if f["rule"] == "parameter_source_conflict"]
    assert len(conflict) == 1 and conflict[0]["level"] == "Warning"
    assert "10kΩ" in conflict[0]["message"] and "12kΩ" in conflict[0]["message"]


def test_only_explicit_bom_requirements_are_checked_and_params_override(tmp_path):
    # BOM 只写 10k、没有精度/功率：目录多写字段不能反过来被判错或缺失
    csv_text = "位号,参数值,封装,数量,制造商料号,供应商料号,分类\nR1,10k,0603,1,RC0603FR-0710KL,C25804,电阻\n"
    catalog = ParameterCatalog.from_obj({
        "C25804": {
            "mpn": "RC0603FR-0710KL", "manufacturer": "YAGEO",
            "category": "电阻", "package": "0603",
            "parameters": {"resistance": "10kΩ", "tolerance": "±5%", "power": "0.063W"},
        }
    })
    result = verify_bom_text(csv_text, catalog, name="lean.csv")
    assert result["summary"]["errorCount"] == 0
    assert result["summary"]["warningCount"] == 0
    assert result["items"][0]["status"] == "match"
    assert {r["parameter"] for r in result["coverage"]} == {"resistance", "package", "mpn", "category"}

    # 要求参数 JSON 可按位号补 1% 精度要求 → 目录 ±5% 应报电阻精度不足
    params = {"R1": {"tolerance": "1%"}}
    result2 = verify_bom_text(csv_text, catalog, params, name="lean.csv")
    assert result2["summary"]["errorCount"] == 1
    assert result2["findings"][0]["rule"] == "resistor_tolerance_mismatch"

    # 也支持按 supplier_pn: 或 mpn: 键覆盖
    result3 = verify_bom_text(csv_text, catalog, {"supplier_pn:C25804": {"power": "0.1W"}}, name="lean.csv")
    assert any(f["rule"] == "resistor_power_insufficient" for f in result3["findings"])


def test_cli_verify_outputs_and_strict_exit_code(tmp_path):
    out_md = tmp_path / "report.md"
    out_html = tmp_path / "report.html"
    out_json = tmp_path / "report.json"
    cmd = [sys.executable, "-m", "easybom", "verify",
           str(REPO / "cases" / "verify_bom.csv"),
           "--catalog", str(REPO / "cases" / "verify_catalog.json")]
    proc = subprocess.run(cmd + ["-o", str(out_md)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "采购料号参数核对报告" in out_md.read_text(encoding="utf-8")

    proc_html = subprocess.run(cmd + ["-o", str(out_html)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc_html.returncode == 0
    assert "EasyBOM 采购料号参数核对报告" in out_html.read_text(encoding="utf-8")

    proc_json = subprocess.run(cmd + ["-o", str(out_json), "--json", "--strict"],
                               capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc_json.returncode == 1   # 样例有 Error，--strict 应拦截
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["summary"]["errorCount"] == json.loads(proc_json.stdout)["summary"]["errorCount"]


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
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_server_verify_with_bom_text_latest_and_evidence(base_url):
    catalog = json.loads((REPO / "cases" / "verify_catalog.json").read_text(encoding="utf-8"))
    bom_text = (REPO / "cases" / "verify_bom.csv").read_text(encoding="utf-8-sig")
    status, data = _post_json(base_url + "/api/verify", {
        "bomText": bom_text, "name": "verify_bom.csv",
        "catalog": catalog, "catalogName": "演示目录",
    })
    assert status == 200
    assert data["verificationId"].startswith("VF-")
    assert data["summary"]["errorCount"] > 0
    assert sum(1 for f in data["findings"] if f["rule"] == "capacitor_polarity_mismatch") >= 1

    # 最近一次结果可回读
    with urllib.request.urlopen(base_url + "/api/verification/latest", timeout=10) as resp:
        latest = json.loads(resp.read().decode("utf-8"))
    assert latest["verificationId"] == data["verificationId"]

    ev_id = next(ev["evidenceId"] for ev in data["evidence"] if ev["parameter"] == "resistance")
    with urllib.request.urlopen(base_url + "/api/evidence/" + ev_id, timeout=10) as resp:
        ev = json.loads(resp.read().decode("utf-8"))
    assert ev["evidenceId"] == ev_id and ev["parameter"] == "resistance"

    # 未知证据编号返回 404 JSON
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        urllib.request.urlopen(base_url + "/api/evidence/EV-999999", timeout=10)
    assert exc_info.value.code == 404


def test_server_verify_reuses_current_audit_session(base_url):
    # 先审计 BOM，再调用 /api/verify 不带 bomText，应复用当前会话 items（含原始参数列）
    csv_text = (REPO / "cases" / "verify_bom.csv").read_text(encoding="utf-8-sig")
    _post_json(base_url + "/api/audit", {"bomText": csv_text, "name": "verify_bom.csv"})
    catalog = json.loads((REPO / "cases" / "verify_catalog.json").read_text(encoding="utf-8"))
    status, data = _post_json(base_url + "/api/verify", {"catalog": json.dumps(catalog, ensure_ascii=False)})
    assert status == 200
    assert data["name"] == "verify_bom.csv"
    assert data["summary"]["bomItems"] == 23
    # 不带任何 BOM 也没有会话时给出可读错误
    from easybom import server as server_mod
    server_mod._SESSIONS.clear()
    server_mod._CURRENT["key"] = ""
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _post_json(base_url + "/api/verify", {"catalog": catalog, "bomText": ""})
    assert exc_info.value.code == 400
    body = json.loads(exc_info.value.read().decode("utf-8"))
    assert "BOM" in body["error"]


def test_page_contains_verify_panel():
    from easybom.server_page import PAGE_HTML
    for needle in ("verifyBox", "pickVerifyCatalog", "runVerify", "renderVerify", "verifyEvidenceDetail"):
        assert needle in PAGE_HTML