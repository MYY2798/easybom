"""v0.6.4 打样前一键检查：交付状态、场景模板、供应链/成本估算、CLI、API 与页面。"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from easybom.consistency import parse_cpl_bytes
from easybom.io import load_bom
from easybom.preflight import (
    PREFLIGHT_PROFILES,
    preflight_bom,
    preflight_html,
    preflight_markdown,
    write_preflight_report,
)

REPO = Path(__file__).resolve().parent.parent

BOM_TEXT = (
    "位号,值,封装,制造商,料号,供应商料号,数量,分类\n"
    "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容\n"
)


def _write_bom(tmp_path: Path, text: str = BOM_TEXT, name: str = "board.csv") -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8-sig")
    return p


def _items(tmp_path: Path, text: str = BOM_TEXT):
    return load_bom(_write_bom(tmp_path, text))


MM_BASIS = {
    "system": "cartesian-2d", "frame": "board-absolute", "origin": "board-origin",
    "yAxis": "up", "rotationUnit": "deg", "rotationDirection": "ccw",
    "rotationConvention": "mod360", "layerConvention": "top-bottom",
    "unit": "mm", "unitSource": "test-fixture-mm",
}


def _snapshot() -> dict:
    return {
        "projectName": "打样测试工程",
        "projectId": "PRJ-PRE",
        "variant": "STANDARD",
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
        "Designator,Mid X(mm),Mid Y(mm),Layer,Rotation,Footprint\n"
        "R1,1,2,Top,0,0603\nR2,3,4,Top,0,0603\nC1,5,6,Top,0,0603\n"
    )
    return parse_cpl_bytes(text.encode("utf-8"), "cpl.csv")


def _verify_result() -> dict:
    return {
        "verificationId": "VF-PRE",
        "items": [
            {"designators": ["R1"], "status": "match"},
            {"designators": ["R2"], "status": "match"},
            {"designators": ["C1"], "status": "match"},
        ],
        "findings": [],
        "summary": {"metrics": {}},
        "parameterChecks": [],
    }


def _supply_good() -> dict:
    return {
        "enabled": True,
        "source": "立创商城",
        "status": "3 个料号：已核对 3（实查 3、缓存 0）",
        "coverage": {"total": 3, "checked": 3, "unchecked": 0, "failed": 0, "notFound": 0, "quotaLimited": False},
        "quotes": {"C25804": {"price": 0.02}, "C14663": {"price": 0.05}},
    }


BATCH_EXTRA = {
    "approved": {"source": "测试批准清单", "approved": ["RC0603-10K", "CC0603-100N"]},
    "change_record": {"status": "applied", "transactionId": "TX-PRE", "changes": [{"change_id": "CH-1"}]},
    "waivers": {},
}


def _checks(result: dict) -> dict:
    return {c["key"]: c for c in result["checklist"]}


def test_personal_and_offline_templates_pass_with_bom_only(tmp_path):
    items = _items(tmp_path)
    for profile in ("personal", "offline"):
        r = preflight_bom(items, profile=profile, bom_name="board.csv")
        assert r["status"] == "PASS", r["summary"]
        assert r["conclusion"]["completedRequired"] == 2
        assert r["conclusion"]["totalRequired"] == 2
        assert r["conclusion"]["states"] == ["PASS"]
        chk = _checks(r)
        assert chk["bom_audit"]["status"] == "passed"
        assert chk["quantity"]["status"] == "passed"
        assert chk["quantity"]["details"]["totalQuantity"] == 3
        assert chk["procurement"]["status"] == "skipped"
        assert chk["supply"]["status"] == "skipped"
        assert chk["estimate"]["status"] == "skipped"
        # 未提供采购目录时，参数核对保持 skipped，不会被计成通过
        assert chk["procurement"]["required"] is False
        assert chk["procurement"]["status"] != "passed"
    assert set(PREFLIGHT_PROFILES) == {"personal", "smt", "strict", "batch", "offline"}
    with pytest.raises(ValueError):
        preflight_bom(items, profile="nope")


def test_smt_strict_batch_templates_require_sources(tmp_path):
    items = _items(tmp_path)
    # SMT 需要 CPL；没有 CPL 时一致性为 missing 且必需 -> INCOMPLETE
    no_cpl = preflight_bom(items, profile="smt")
    assert no_cpl["status"] == "INCOMPLETE"
    assert "consistency" in no_cpl["missingChecks"]
    assert _checks(no_cpl)["consistency"]["status"] == "missing"
    # 第五轮 P0-02：SMT 贴片任务必须提供带可信坐标基准的快照；只有 CPL 不再算完整
    with_cpl_no_snapshot = preflight_bom(items, cpl=_cpl(), profile="smt")
    assert with_cpl_no_snapshot["status"] != "PASS"
    with_cpl = preflight_bom(items, snapshot=_snapshot(), cpl=_cpl(), profile="smt")
    assert with_cpl["status"] == "PASS", with_cpl["summary"]
    assert _checks(with_cpl)["consistency"]["status"] == "passed"

    # 工程严格：缺少目录与供应链 -> INCOMPLETE，同时列出多个必需缺口
    strict_missing = preflight_bom(items, snapshot=_snapshot(), cpl=_cpl(), profile="strict")
    assert strict_missing["status"] == "INCOMPLETE"
    assert set(strict_missing["missingChecks"]) == {"procurement", "supply"}
    assert _checks(strict_missing)["procurement"]["status"] == "missing"
    assert _checks(strict_missing)["supply"]["status"] == "missing"

    strict_ok = preflight_bom(
        items, snapshot=_snapshot(), cpl=_cpl(), verify_result=_verify_result(),
        supply=_supply_good(), profile="strict",
    )
    assert strict_ok["status"] == "PASS", strict_ok["summary"]
    # 第五轮新增 coordinate_validation 必需检查项，总数由 5 变为 6
    assert strict_ok["conclusion"]["completedRequired"] == strict_ok["conclusion"]["totalRequired"] == 6
    chk = _checks(strict_ok)
    assert chk["procurement"]["status"] == "passed"
    assert chk["supply"]["status"] == "passed"
    assert chk["consistency"]["status"] == "passed"

    # 企业批量生产：额外要求成本估算；完整数据 PASS 且估算只用已有参考单价
    batch = preflight_bom(
        items, snapshot=_snapshot(), cpl=_cpl(), verify_result=_verify_result(),
        supply=_supply_good(), profile="batch", **BATCH_EXTRA,
    )
    assert batch["status"] == "PASS", batch["summary"]
    est = _checks(batch)["estimate"]
    assert est["status"] == "passed"
    assert est["details"]["referenceTotal"] == pytest.approx(0.09)
    assert est["details"]["pricedRows"] == 3
    # 缺少部分报价 -> REVIEW，不编造价格
    partial_supply = _supply_good()
    partial_supply["quotes"] = {"C25804": {"price": 0.02}}
    batch_partial = preflight_bom(
        items, snapshot=_snapshot(), cpl=_cpl(), verify_result=_verify_result(),
        supply=partial_supply, profile="batch", **BATCH_EXTRA,
    )
    assert batch_partial["status"] == "REVIEW"
    est_partial = _checks(batch_partial)["estimate"]
    assert est_partial["status"] == "review"
    assert est_partial["details"]["pricedRows"] == 2
    # 单价 0.02 * (1+1) = 0.04，C1 未报价不参与估算
    assert est_partial["details"]["referenceTotal"] == pytest.approx(0.04)


def test_blocked_and_incomplete_states_coexist(tmp_path):
    dup_bom = BOM_TEXT + "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    items = _items(tmp_path, dup_bom)
    r = preflight_bom(items, profile="strict")
    assert r["status"] == "BLOCKED"
    assert r["conclusion"]["states"] == ["BLOCKED", "INCOMPLETE"]
    assert "阻塞问题" in r["summary"] and "缺少必需检查" in r["summary"]
    assert r["conclusion"]["blockingCount"] >= 1
    assert any(it["rule"] == "duplicate_designator" for it in r["blockingItems"])
    chk = _checks(r)
    assert chk["bom_audit"]["status"] == "failed"
    assert chk["bom_audit"]["errorCount"] >= 1


def test_quantity_supply_review_and_procurement_conflict(tmp_path):
    # 数量缺失直接阻塞
    bad_qty = (
        "位号,值,封装,制造商,料号,供应商料号,数量,分类\n"
        "R1,10k,0603,YAGEO,RC0603-10K,C25804,,电阻\n"
        "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容\n"
    )
    r_qty = preflight_bom(_items(tmp_path, bad_qty), profile="personal")
    assert r_qty["status"] == "BLOCKED"
    assert _checks(r_qty)["quantity"]["status"] == "failed"
    assert _checks(r_qty)["quantity"]["details"]["missingQuantityRows"]

    # 供应链还有未查询料号 -> REVIEW
    supply = _supply_good()
    supply["coverage"] = {"total": 3, "checked": 2, "unchecked": 1, "failed": 0, "notFound": 0, "quotaLimited": True}
    r_sup = preflight_bom(
        _items(tmp_path), snapshot=_snapshot(), cpl=_cpl(), verify_result=_verify_result(),
        supply=supply, profile="strict",
    )
    assert "REVIEW" in r_sup["conclusion"]["states"]
    assert _checks(r_sup)["supply"]["status"] == "review"
    assert "尚未查询" in _checks(r_sup)["supply"]["message"]

    # 参数冲突 -> BLOCKED
    bad_verify = _verify_result()
    bad_verify["items"] = [
        {"designators": ["R1"], "status": "mismatch"},
        {"designators": ["R2"], "status": "match"},
        {"designators": ["C1"], "status": "match"},
    ]
    bad_verify["findings"] = [{"level": "Error", "rule": "resistance_mismatch",
                               "designators": ["R1"], "message": "阻值不符"}]
    r_bad = preflight_bom(
        _items(tmp_path), snapshot=_snapshot(), cpl=_cpl(), verify_result=bad_verify,
        supply=_supply_good(), profile="strict",
    )
    assert r_bad["status"] == "BLOCKED"
    assert _checks(r_bad)["procurement"]["status"] == "failed"
    assert any(it["source"] == "procurement" and it["rule"] == "resistance_mismatch" for it in r_bad["blockingItems"])


def test_reports_markdown_html_json(tmp_path):
    items = _items(tmp_path)
    r = preflight_bom(items, snapshot=_snapshot(), cpl=_cpl(), verify_result=_verify_result(),
                      supply=_supply_good(), profile="batch", **BATCH_EXTRA)
    md = preflight_markdown(r)
    assert "# EasyBOM 打样前检查报告" in md
    assert "检查清单" in md and "已完成必需检查" in md
    html = preflight_html(r)
    assert "<!doctype html>" in html.lower() and "PASS" in html and "检查清单" in html
    for suffix in (".json", ".md", ".html"):
        out = tmp_path / ("pre" + suffix)
        write_preflight_report(r, out)
        assert out.exists() and out.stat().st_size > 0
    assert json.loads((tmp_path / "pre.json").read_text(encoding="utf-8"))["status"] == "PASS"


def test_cli_preflight_strict_and_report(tmp_path):
    bom = _write_bom(tmp_path)
    cpl = tmp_path / "cpl.csv"
    cpl.write_text(
        "Designator,Mid X(mm),Mid Y(mm),Layer,Rotation,Footprint\n"
        "R1,1,2,Top,0,0603\nR2,3,4,Top,0,0603\nC1,5,6,Top,0,0603\n",
        encoding="utf-8",
    )
    snap_path = tmp_path / "snapshot.json"
    snap_path.write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
    out_json = tmp_path / "pre.json"
    proc = subprocess.run(
        [sys.executable, "-m", "easybom", "preflight", str(bom), "--cpl", str(cpl),
         "--snapshot", str(snap_path),
         "--profile", "smt", "--json", "--strict", "-o", str(out_json)],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    printed = json.loads(proc.stdout)
    assert printed["status"] == "PASS"
    assert json.loads(out_json.read_text(encoding="utf-8"))["status"] == "PASS"
    # 严格模式缺必需资料 -> INCOMPLETE 且退出码 1
    proc2 = subprocess.run(
        [sys.executable, "-m", "easybom", "preflight", str(bom), "--profile", "strict", "--json", "--strict"],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc2.returncode == 1, proc2.stderr
    data2 = json.loads(proc2.stdout)
    assert data2["status"] == "INCOMPLETE"
    assert set(data2["missingChecks"]) == {"procurement", "consistency", "coordinate_validation", "supply"}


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


def _post_json(url: str, payload: dict, headers: dict | None = None) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get_json(url: str, headers: dict | None = None) -> dict:
    req = urllib.request.Request(url, headers={**(headers or {})})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_server_preflight_endpoint_latest_and_isolation(base_url):
    first = _post_json(base_url + "/api/audit", {"bomText": BOM_TEXT, "name": "打样板.csv"})
    assert first["auditId"]
    health = _get_json(base_url + "/api/health")
    caps = health.get("capabilities") or {}
    assert caps.get("preflight") is True
    assert caps.get("preflight_profiles") == 5

    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _get_json(base_url + "/api/preflight/latest")
    assert excinfo.value.code == 404

    cpl_text = (
        "Designator,Mid X(mm),Mid Y(mm),Layer,Rotation,Footprint\n"
        "R1,1,2,Top,0,0603\nR2,3,4,Top,0,0603\nC1,5,6,161,0603\n"
    ).replace("C1,5,6,161,0603", "C1,5,6,Top,0,0603")
    synced = _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot()})
    assert synced.get("ok", True) is True
    res = _post_json(base_url + "/api/preflight", {"profile": "smt", "cplText": cpl_text})
    assert res["ok"] is True
    assert res["status"] == "PASS"
    assert res["auditId"] == first["auditId"]
    assert "打样前检查报告" in res["markdown"]
    latest = _get_json(base_url + "/api/preflight/latest")
    assert latest["ok"] is True
    assert latest["preflight"]["status"] == "PASS"

    # 严格模板缺必需资料 -> INCOMPLETE
    strict = _post_json(base_url + "/api/preflight", {"profile": "strict"})
    assert strict["status"] == "INCOMPLETE"
    assert "procurement" in strict["missingChecks"]

    # 切换审计上下文后 latest 隔离
    second = _post_json(base_url + "/api/audit", {"bomText": BOM_TEXT, "name": "第二块.csv"})
    assert second["auditId"] != first["auditId"]
    with pytest.raises(urllib.error.HTTPError) as excinfo2:
        _get_json(base_url + "/api/preflight/latest")
    assert excinfo2.value.code == 404
    isolated = _get_json(base_url + "/api/preflight/latest", headers={"X-EasyBOM-Audit-Id": first["auditId"]})
    assert isolated["preflight"]["auditId"] == first["auditId"]


def test_page_contains_v064_preflight_controls(base_url):
    with urllib.request.urlopen(base_url + "/", timeout=10) as resp:
        html = resp.read().decode("utf-8")
    for marker in ("preBox", "runPreflight", "preProfile", "renderPreflight", "/api/preflight", "打样前一键检查"):
        assert marker in html