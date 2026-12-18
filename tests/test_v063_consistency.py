"""v0.6.3 多源工程一致性检查：14 条规则、一致性矩阵、分级模板、报告、CLI 与服务器。"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from easybom.consistency import (
    CONSISTENCY_RULES,
    check_consistency,
    check_consistency_files,
    consistency_html,
    consistency_markdown,
    parse_cpl_bytes,
    parse_pcb_export,
    values_equivalent,
    write_consistency_report,
)
from easybom.io import load_bom

REPO = Path(__file__).resolve().parent.parent

BOM_TEXT = (
    "位号,值,封装,制造商,料号,数量,分类\n"
    "R1,10k,0603,YAGEO,RC0603-10K,1,电阻\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,1,电容\n"
)


def _write_bom(tmp_path: Path, text: str = BOM_TEXT, name: str = "board.csv") -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8-sig")
    return p


def _items(tmp_path: Path, text: str = BOM_TEXT):
    return load_bom(_write_bom(tmp_path, text))


def _snapshot(*, sch=None, pcb=None, variant: str = "STANDARD", revision: str = "") -> dict:
    sch = sch if sch is not None else [
        {"designator": "R1", "componentId": "sch-r1", "value": "10k", "footprint": "0603"},
        {"designator": "C1", "componentId": "sch-c1", "value": "100nF", "footprint": "0603"},
    ]
    pcb = pcb if pcb is not None else [
        {"designator": "R1", "componentId": "pcb-r1", "footprint": "0603", "layer": "Top", "x": 1, "y": 2},
        {"designator": "C1", "componentId": "pcb-c1", "footprint": "0603", "layer": "Top", "x": 3, "y": 4},
    ]
    snap = {
        "projectName": "一致性测试工程",
        "projectId": "PRJ-CONS",
        "variant": variant,
        "boards": [{
            "boardId": "B1", "name": "主板",
            "pages": [{"name": "主图页", "uuid": "p1", "components": sch}],
            "pcb": {"name": "主板PCB", "uuid": "pcb1", "components": pcb},
        }],
    }
    if revision:
        snap["revision"] = revision
    return snap


def _cpl(text: str | None = None):
    if text is None:
        text = (
            "Designator,Mid X,Mid Y,Layer,Rotation,Footprint\n"
            "R1,1,2,Top,0,0603\n"
            "C1,3,4,Top,0,0603\n"
        )
    return parse_cpl_bytes(text.encode("utf-8"), "cpl.csv")


def _rules(result: dict) -> list[str]:
    return [f["rule"] for f in result["issues"]]


def test_clean_project_passes_with_full_matrix_and_procurement_column(tmp_path):
    items = _items(tmp_path)
    snap = _snapshot()
    cpl = _cpl()
    verify_result = {
        "verificationId": "VF-TEST",
        "items": [
            {"designators": ["R1"], "status": "match"},
            {"designators": ["C1"], "status": "match"},
        ],
        "findings": [],
        "summary": {"metrics": {}},
        "parameterChecks": [],
    }
    result = check_consistency(items, snap, cpl, verify_result, profile="production")
    assert result["conclusion"]["status"] == "PASS"
    assert result["counts"] == {"Error": 0, "Warning": 0, "Info": 0}
    assert result["issues"] == []
    assert len(result["rules"]) == 15
    assert len(result["rulesEvaluated"]) == 12  # revision/stale 无元数据时跳过；变体来自快照故装配变体规则已执行；新增坐标规则因快照/CPL 无单位声明跳过
    rows = {r["designator"]: r for r in result["matrix"]}
    assert rows["R1"]["cells"] == {"schematic": "✓", "pcb": "✓", "bom": "✓", "cpl": "✓", "procurement": "✓"}
    assert rows["R1"]["result"] == "正常"
    assert result["procurement"]["available"] is True
    assert result["procurement"]["verificationId"] == "VF-TEST"

    # 未提供采购核实时：采购列显示 ?，不把缺失当通过
    bare = check_consistency(items, snap, cpl, None, profile="strict")
    bare_rows = {r["designator"]: r for r in bare["matrix"]}
    assert bare_rows["R1"]["cells"]["procurement"] == "?"
    assert bare_rows["R1"]["result"] == "采购核对缺少目录/未完成"
    assert bare["conclusion"]["status"] == "PASS"  # strict 不要求目录

    # 采购不符：采购列 / 对应位号显示 ✗
    bad_verify = {
        "verificationId": "VF-BAD",
        "items": [{"designators": ["R1"], "status": "match"}, {"designators": ["C1"], "status": "mismatch"}],
        "findings": [{"level": "Error", "designators": ["C1"], "message": "耐压不符"}],
        "summary": {"metrics": {}},
        "parameterChecks": [],
    }
    bad = check_consistency(items, snap, cpl, bad_verify, profile="production")
    bad_rows = {r["designator"]: r for r in bad["matrix"]}
    assert bad_rows["C1"]["cells"]["procurement"] == "✗"
    assert bad_rows["R1"]["cells"]["procurement"] == "✓"
    assert bad["procurement"]["findingCount"] == 1


def test_missing_sources_are_incomplete_not_pass(tmp_path):
    items = _items(tmp_path)
    # 只有 BOM：strict 模板必需 BOM/原理图/PCB/CPL，全部缺失必须 INCOMPLETE
    strict = check_consistency(items, None, None, None, profile="strict")
    assert strict["conclusion"]["status"] == "INCOMPLETE"
    assert set(strict["conclusion"]["requiredMissing"]) == {"schematic", "pcb", "cpl"}
    skipped = {s["rule"]: s["reason"] for s in strict["rulesSkipped"]}
    assert "schematic_missing_in_bom" in skipped and "缺少原理图" in skipped["schematic_missing_in_bom"]
    assert "pcb_missing_in_cpl" in skipped
    rows = {r["designator"]: r for r in strict["matrix"]}
    assert rows["R1"]["cells"]["schematic"] == "?"
    assert rows["R1"]["cells"]["pcb"] == "?"
    assert rows["R1"]["cells"]["cpl"] == "?"
    assert rows["R1"]["result"] == "数据不完整"
    # 分级模板：个人打样仅要求 BOM
    personal = check_consistency(items, None, None, None, profile="personal")
    assert personal["profile"] == "personal"
    assert personal["conclusion"]["status"] == "PASS"
    assert personal["sources"]["bom"]["required"] is True
    assert personal["sources"]["schematic"]["required"] is False
    # SMT 模板要求 BOM+CPL，缺 CPL -> INCOMPLETE
    smt_missing = check_consistency(items, None, None, None, profile="smt")
    assert smt_missing["conclusion"]["status"] == "INCOMPLETE"
    assert smt_missing["conclusion"]["requiredMissing"] == ["cpl"]
    # 完整生产要求目录
    prod = check_consistency(items, _snapshot(), _cpl(), None, profile="production")
    assert prod["conclusion"]["status"] == "INCOMPLETE"
    assert prod["conclusion"]["requiredMissing"] == ["catalog"]
    with pytest.raises(ValueError):
        check_consistency(items, profile="unknown")


def test_schematic_bom_pcb_cross_rules(tmp_path):
    # 1) schematic_missing_in_bom + 2) bom_missing_in_schematic
    snap = _snapshot(
        sch=[
            {"designator": "R1", "value": "10k", "footprint": "0603"},
            {"designator": "C1", "value": "100nF", "footprint": "0603"},
            {"designator": "R9", "value": "1k", "footprint": "0603"},
        ],
        pcb=[
            {"designator": "R1", "footprint": "0603", "layer": "Top"},
            {"designator": "C1", "footprint": "0603", "layer": "Top"},
            {"designator": "C3", "footprint": "0603", "layer": "Top"},
        ],
    )
    bom_missing = (
        "位号,值,封装,制造商,料号,数量,分类\n"
        "R1,10k,0603,YAGEO,RC0603-10K,1,电阻\n"
        "C1,100nF,0603,YAGEO,CC0603-100N,1,电容\n"
        "R8,2k,0603,YAGEO,RC0603-2K,1,电阻\n"
    )
    items = _items(tmp_path, bom_missing)
    r = check_consistency(items, snap, None, None, profile="personal")
    rules = _rules(r)
    assert "schematic_missing_in_bom" in rules and "bom_missing_in_schematic" in rules
    assert "schematic_missing_in_pcb" in rules and "pcb_missing_in_schematic" in rules
    by_rule = {f["rule"]: f for f in r["issues"] if f["rule"] in {
        "schematic_missing_in_bom", "bom_missing_in_schematic", "schematic_missing_in_pcb", "pcb_missing_in_schematic"}}
    assert by_rule["schematic_missing_in_bom"]["designators"] == ["R9"]
    assert by_rule["bom_missing_in_schematic"]["designators"] == ["R8"]
    assert by_rule["schematic_missing_in_pcb"]["designators"] == ["R9"]
    assert by_rule["pcb_missing_in_schematic"]["designators"] == ["C3"]


def test_package_and_value_mismatch_rules(tmp_path):
    # 原理图封装 0805 / PCB 封装 0603 / BOM 封装 0402；原理图值 10k / BOM 值 20k
    snap = _snapshot(
        sch=[
            {"designator": "R1", "value": "10k", "footprint": "0805"},
            {"designator": "C1", "value": "100nF", "footprint": "0603"},
        ],
        pcb=[
            {"designator": "R1", "footprint": "0603", "layer": "Top"},
            {"designator": "C1", "footprint": "0603", "layer": "Top"},
        ],
    )
    bom = (
        "位号,值,封装,制造商,料号,数量,分类\n"
        "R1,20k,0402,YAGEO,RC0402-20K,1,电阻\n"
        "C1,100nF,0603,YAGEO,CC0603-100N,1,电容\n"
    )
    items = _items(tmp_path, bom)
    r = check_consistency(items, snap, _cpl(), None, profile="strict")
    rules = _rules(r)
    assert "schematic_pcb_package_mismatch" in rules
    assert "schematic_bom_value_mismatch" in rules
    assert "pcb_bom_package_mismatch" in rules
    assert r["conclusion"]["status"] == "BLOCKED"
    rows = {x["designator"]: x for x in r["matrix"]}
    assert rows["R1"]["cells"]["pcb"] == "✗"
    assert rows["R1"]["cells"]["bom"] == "✗"
    # 等效写法不误报
    assert values_equivalent("4K7", "4700Ω")
    assert values_equivalent("100nF", "0.1uF")
    assert not values_equivalent("10k", "20k")
    same = _items(tmp_path)
    ok = check_consistency(same, _snapshot(), _cpl(), None, profile="strict")
    assert "schematic_bom_value_mismatch" not in _rules(ok)


def test_cpl_rules_reuse_and_dedup(tmp_path):
    # PCB/BOM 有 R1、C1；CPL 缺 C1 且多出 X9；C1 贴装面冲突位另测
    snap = _snapshot()
    cpl = _cpl("Designator,Mid X,Mid Y,Layer,Rotation,Footprint\nR1,1,2,Top,0,0603\nX9,5,6,Top,0,0603\n")
    r = check_consistency(_items(tmp_path), snap, cpl, None, profile="strict")
    rules = _rules(r)
    # C1 缺失坐标归入 pcb_missing_in_cpl，不再重复报 bom_missing_in_cpl
    assert rules.count("pcb_missing_in_cpl") == 1
    assert "bom_missing_in_cpl" not in rules
    # X9 在 PCB 中不存在，归入 cpl_missing_in_pcb，而不是 cpl_missing_in_bom
    assert "cpl_missing_in_pcb" in rules
    assert "cpl_missing_in_bom" not in rules
    reused = {x["rule"] for x in r["reusedCplRules"]}
    assert "pcb_missing_in_cpl" in reused and "cpl_missing_in_pcb" in reused

    # 贴装面冲突
    side_snap = _snapshot(
        pcb=[
            {"designator": "R1", "footprint": "0603", "layer": "Top"},
            {"designator": "C1", "footprint": "0603", "layer": "Bottom"},
        ],
    )
    side = check_consistency(_items(tmp_path), side_snap, _cpl(), None, profile="strict")
    side_rules = {f["rule"]: f for f in side["issues"] if f["rule"] == "pcb_cpl_side_mismatch"}
    assert side_rules and side_rules["pcb_cpl_side_mismatch"]["designators"] == ["C1"]


def test_variant_revision_stale_and_ambiguous_rules(tmp_path):
    items = _items(tmp_path)
    snap = _snapshot(variant="STANDARD", revision="REV-A")
    meta = {
        "bom": {"variant": "NO_R1", "revision": "REV-A"},
        "pcb": {"revision": "REV-B", "stale": True},
    }
    r = check_consistency(items, snap, _cpl(), None, source_meta=meta, profile="strict")
    rules = _rules(r)
    assert "assembly_variant_mismatch" in rules
    assert "manufacturing_revision_mismatch" in rules
    assert "source_document_stale" in rules
    by_rule = {f["rule"]: f for f in r["issues"]}
    assert by_rule["assembly_variant_mismatch"]["level"] == "Error"
    assert by_rule["manufacturing_revision_mismatch"]["level"] == "Error"
    assert by_rule["source_document_stale"]["level"] == "Warning"
    assert r["conclusion"]["status"] == "BLOCKED"
    assert r["conclusion"]["states"] == ["BLOCKED", "REVIEW"]

    # 多板同名位号 -> component_identity_ambiguous
    two_boards = {
        "projectName": "双板工程",
        "variant": "STANDARD",
        "boards": [
            {"boardId": "B1", "name": "板A",
             "pages": [{"name": "页1", "components": [{"designator": "R1", "value": "10k", "footprint": "0603"}]}],
             "pcb": {"components": [{"designator": "R1", "footprint": "0603", "layer": "Top"}]}},
            {"boardId": "B2", "name": "板B",
             "pages": [{"name": "页2", "components": [{"designator": "R1", "value": "10k", "footprint": "0603"}]}],
             "pcb": {"components": [{"designator": "R1", "footprint": "0603", "layer": "Top"}]}},
        ],
    }
    amb = check_consistency(items, two_boards, None, None, profile="personal")
    amb_issues = [f for f in amb["issues"] if f["rule"] == "component_identity_ambiguous"]
    assert amb_issues and "R1" in amb_issues[0]["designators"]
    assert amb_issues[0]["level"] == "Warning"


def test_parse_pcb_export_and_report_outputs(tmp_path):
    pcb_csv = tmp_path / "pcb.csv"
    pcb_csv.write_text("Designator,Footprint,Layer\nR1,0603,Top\nC1,0603,Top\n", encoding="utf-8-sig")
    parsed = parse_pcb_export(pcb_csv)
    assert len(parsed["components"]) == 2
    assert parsed["components"][0]["designator"] == "R1"

    result = check_consistency(_items(tmp_path), _snapshot(), _cpl(), None, profile="strict",
                               pcb_export=parsed)
    assert result["sources"]["pcb"]["available"] is True
    md = consistency_markdown(result)
    assert "# EasyBOM 多源工程一致性" in md or "多源工程一致性" in md
    assert "## 4. 一致性矩阵" in md and "## 2. 结论与总清单" in md
    html = consistency_html(result)
    assert "<html" in html.lower() and "一致性矩阵" in html
    for suffix in (".json", ".md", ".html"):
        out = tmp_path / f"report{suffix}"
        write_consistency_report(result, out)
        assert out.exists() and out.stat().st_size > 0
    data = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert data["schemaVersion"] == result["schemaVersion"]


def test_cli_consistency_strict_and_reports(tmp_path):
    bom = _write_bom(tmp_path)
    snap = tmp_path / "snapshot.json"
    snap.write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
    cpl = tmp_path / "cpl.csv"
    cpl.write_text("Designator,Mid X,Mid Y,Layer,Rotation,Footprint\nR1,1,2,Top,0,0603\nC1,3,4,Top,0,0603\n", encoding="utf-8")
    out_json = tmp_path / "cons.json"
    proc = subprocess.run(
        [sys.executable, "-m", "easybom", "consistency", str(bom), "--snapshot", str(snap),
         "--cpl", str(cpl), "--profile", "strict", "--json", "-o", str(out_json)],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    printed = json.loads(proc.stdout)
    assert printed["conclusion"]["status"] == "PASS"
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["conclusion"]["status"] == "PASS"
    # 缺必需数据时 --strict 返回 1
    proc2 = subprocess.run(
        [sys.executable, "-m", "easybom", "consistency", str(bom), "--profile", "strict", "--json", "--strict"],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc2.returncode == 1, proc2.stderr
    assert json.loads(proc2.stdout)["conclusion"]["status"] == "INCOMPLETE"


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


def test_server_consistency_endpoint_latest_and_isolation(base_url):
    first = _post_json(base_url + "/api/audit", {"bomText": BOM_TEXT, "name": "一致性.csv"})
    assert first["auditId"]
    health = _get_json(base_url + "/api/health")
    caps = health.get("capabilities") or {}
    assert caps.get("consistency") is True
    assert caps.get("consistency_rules") == 15

    # latest 尚无结果 -> 404
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _get_json(base_url + "/api/consistency/latest")
    assert excinfo.value.code == 404

    cpl_text = "Designator,Mid X,Mid Y,Layer,Rotation,Footprint\nR1,1,2,Top,0,0603\nC1,3,4,Top,0,0603\n"
    res = _post_json(base_url + "/api/consistency", {
        "snapshot": _snapshot(), "pcbRows": [
            {"designator": "R1", "footprint": "0603", "layer": "Top"},
            {"designator": "C1", "footprint": "0603", "layer": "Top"},
        ],
        "cplText": cpl_text, "profile": "strict",
    })
    assert res["ok"] is True
    assert res["conclusion"]["status"] == "PASS"
    assert "一致性矩阵" in res["markdown"]
    assert res["auditId"] == first["auditId"]

    latest = _get_json(base_url + "/api/consistency/latest")
    assert latest["ok"] is True
    assert latest["consistency"]["conclusion"]["status"] == "PASS"

    # 新审计切换上下文后看不到旧工程的一致性结果
    second = _post_json(base_url + "/api/audit", {"bomText": BOM_TEXT, "name": "另一个.csv"})
    assert second["auditId"] != first["auditId"]
    with pytest.raises(urllib.error.HTTPError) as excinfo2:
        _get_json(base_url + "/api/consistency/latest")
    assert excinfo2.value.code == 404
    # 指定 auditId 仍可读回工程 A 的结果
    isolated = _get_json(base_url + "/api/consistency/latest", headers={"X-EasyBOM-Audit-Id": first["auditId"]})
    assert isolated["consistency"]["auditId"] == first["auditId"]


def test_server_consistency_uses_session_snapshot_and_validates_profile(base_url):
    _post_json(base_url + "/api/audit", {"bomText": BOM_TEXT, "name": "会话工程.csv"})
    # 先用会话快照接口同步工程快照
    _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot()})
    res = _post_json(base_url + "/api/consistency", {
        "profile": "strict",
        "cplText": "Designator,Mid X,Mid Y,Layer,Rotation,Footprint\nR1,1,2,Top,0,0603\nC1,3,4,Top,0,0603\n",
    })
    # 复用审计会话中的工程快照，来源里原理图/PCB 可用
    assert res["sources"]["schematic"]["available"] is True
    assert res["sources"]["pcb"]["available"] is True
    assert res["conclusion"]["status"] == "PASS"
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _post_json(base_url + "/api/consistency", {"profile": "nope"})
    assert excinfo.value.code == 400


def test_page_contains_v063_consistency_controls(base_url):
    with urllib.request.urlopen(base_url + "/", timeout=10) as resp:
        html = resp.read().decode("utf-8")
    for marker in ("consBox", "runConsistency", "consProfile", "consSnapshot", "consPcb",
                   "consCpl", "consCatalog", "renderConsistency", "/api/consistency"):
        assert marker in html