"""Benchmark 评测体系（v0.5.1）与问题反馈接口回归测试。"""
from __future__ import annotations

import json
import shutil
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from easybom import benchmark
from easybom.cli import main as cli_main

ROOT = Path(__file__).resolve().parent.parent


def _write_case(case_dir: Path, annotations: list, reviewed_rules: list,
                annotation_complete: bool = True, dataset_type: str = "real_annotated") -> Path:
    case_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "cases" / "problem_board.csv", case_dir / "bom.csv")
    meta = {
        "case_id": case_dir.name,
        "dataset_type": dataset_type,
        "board": "main",
        "variant": "standard",
        "bom": "bom.csv",
        "annotations": "annotations.json",
        "reviewed_rules": reviewed_rules,
        "annotation_complete": annotation_complete,
    }
    (case_dir / "case.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    (case_dir / "annotations.json").write_text(
        json.dumps({"findings": annotations}, ensure_ascii=False), encoding="utf-8"
    )
    return case_dir


def test_validate_repo_dataset_ok():
    result = benchmark.validate_dataset(ROOT / "benchmark" / "datasets")
    assert result["ok"] is True
    assert result["cases"] >= 7
    assert result["invalid"] == 0


def test_validate_reports_missing_bom(tmp_path):
    case_dir = tmp_path / "bad"
    case_dir.mkdir()
    (case_dir / "case.json").write_text(json.dumps({
        "case_id": "BAD", "dataset_type": "regression", "bom": "nope.csv",
        "reviewed_rules": ["duplicate_designator"], "annotation_complete": True,
    }), encoding="utf-8")
    result = benchmark.validate_dataset(tmp_path)
    assert result["ok"] is False
    assert any("BOM 文件不存在" in e for e in result["results"][0]["errors"])


def test_evaluate_mixed_labels_metrics(tmp_path):
    case = _write_case(
        tmp_path / "EB-0001",
        annotations=[
            {"rule_id": "duplicate_designator", "designators": ["R1"], "label": "confirmed_defect"},
            {"rule_id": "missing_footprint", "designators": ["R3"], "label": "confirmed_defect"},
            {"rule_id": "missing_value", "designators": ["U1"], "label": "false_positive"},
            {"rule_id": "quantity_ref_mismatch", "designators": ["C1"], "label": "accepted_exception"},
            {"rule_id": "missing_category", "designators": ["X1"], "label": "confirmed_defect"},
        ],
        reviewed_rules=[
            "duplicate_designator", "missing_footprint", "missing_value",
            "quantity_ref_mismatch", "missing_category",
        ],
    )
    result = benchmark.evaluate_case(case)
    assert result["status"] == "scored"
    m = result["metrics"]
    assert (m["tp"], m["fp"], m["fn"]) == (2, 1, 1)
    assert m["acceptedExceptions"] == 1
    assert m["precision"] == pytest.approx(66.67, abs=0.01)
    assert m["recall"] == pytest.approx(66.67, abs=0.01)
    outcomes = {d["outcome"] for d in result["details"]}
    assert {"tp", "fp", "fn", "accepted_exception"} <= outcomes


def test_incomplete_annotation_marks_unreviewed_and_precision_na(tmp_path):
    case = _write_case(
        tmp_path / "EB-PARTIAL",
        annotations=[{"rule_id": "duplicate_designator", "designators": ["R1"], "label": "confirmed_defect"}],
        reviewed_rules=["*"],
        annotation_complete=False,
    )
    result = benchmark.evaluate_case(case)
    m = result["metrics"]
    assert m["tp"] == 1
    assert m["unreviewedPredictions"] > 0
    assert m["precision"] is None
    assert m["f1"] is None
    assert m["recall"] == 100.0


def test_repo_injected_and_cpl_cases_scored():
    report = benchmark.run_benchmark(ROOT / "benchmark" / "datasets")
    assert report["summary"]["errorCases"] == 0
    by_type = report["summary"]["byDatasetType"]
    assert by_type["injected"]["metrics"]["tp"] >= 30
    assert by_type["injected"]["metrics"]["fn"] == 0
    # v0.6.1 起 regression 数据集合入 REG-verify-all-rules（20 条）与 REG-verify-clean（0 条）
    assert by_type["regression"]["metrics"]["tp"] == 26
    assert by_type["regression"]["metrics"]["fp"] == 0
    # 注入案例未全量标注自然命中，精确率必须是 N/A 而不是 100%
    assert by_type["injected"]["metrics"]["precision"] is None
    case_ids = {c["caseId"] for c in report["cases"]}
    assert "REG-cpl-mismatch" in case_ids and "INJ-board1" in case_ids


def test_compare_detects_regression_and_improvement():
    base = {
        "generatedAt": "t0", "toolVersion": "0.5.0",
        "summary": {"metrics": {"tp": 10, "fp": 0, "fn": 2, "precision": 100.0, "recall": 83.33, "f1": 90.9}},
        "rules": [{"rule": "duplicate_designator", "tp": 10, "fp": 0, "fn": 2, "precision": 100.0, "recall": 83.33, "f1": 90.9}],
    }
    cur = {
        "generatedAt": "t1", "toolVersion": "0.5.1",
        "summary": {"metrics": {"tp": 12, "fp": 3, "fn": 0, "precision": 80.0, "recall": 100.0, "f1": 88.89}},
        "rules": [{"rule": "duplicate_designator", "tp": 12, "fp": 3, "fn": 0, "precision": 80.0, "recall": 100.0, "f1": 88.89}],
    }
    diff = benchmark.compare_reports(base, cur)
    assert diff["hasRegression"] is True
    assert diff["overall"]["deltaFp"] == 3
    assert diff["regressions"][0]["rule"] == "duplicate_designator"


def test_cli_benchmark_run_report_compare(tmp_path, capsys):
    out = tmp_path / "summary.json"
    rc = cli_main(["benchmark", "run", "--dataset", str(ROOT / "benchmark" / "datasets"),
                   "--type", "regression", "-o", str(out)])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["summary"]["scoredCases"] == 4
    assert data["summary"]["metrics"]["tp"] == 26
    html = tmp_path / "report.html"
    assert cli_main(["benchmark", "report", "--input", str(out), "--output", str(html)]) == 0
    text = html.read_text(encoding="utf-8")
    assert "EasyBOM Benchmark 评测报告" in text and "REG-cpl-mismatch" in text
    md = tmp_path / "diff.md"
    assert cli_main(["benchmark", "compare", "--baseline", str(out), "--current", str(out),
                     "-o", str(md)]) == 0
    assert "未发现回退" in md.read_text(encoding="utf-8")
    assert cli_main(["benchmark", "validate", "--dataset", str(ROOT / "benchmark" / "datasets")]) == 0
    captured = capsys.readouterr()
    assert "数据集校验" in captured.out


def _post_json(url: str, payload: dict):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_feedback_roundtrip_and_validation():
    from easybom import server
    server._SESSIONS.clear(); server._HISTORY.clear(); server._CURRENT.clear()
    httpd, base = server.serve_in_thread(port=0)
    try:
        text = (ROOT / "cases" / "problem_board.csv").read_text(encoding="utf-8-sig")
        status, payload = _post_json(base + "/api/audit", {"bomText": text, "name": "problem.csv", "mode": "offline"})
        assert status == 200 and payload["issues"]
        issue = next(i for i in payload["issues"] if i["rule"] == "duplicate_designator")
        assert issue["findingId"].startswith("F-")
        status, rec = _post_json(base + "/api/feedback", {
            "findingId": issue["findingId"], "decision": "false_positive", "comment": "测试误报反馈",
        })
        assert status == 200
        assert rec["rule_id"] == "duplicate_designator" and rec["decision"] == "false_positive"
        assert rec["project_scope"] == "local" and rec["rule_version"]
        with urllib.request.urlopen(base + "/api/feedback", timeout=10) as resp:
            exported = json.loads(resp.read().decode("utf-8"))
        assert exported["total"] == 1
        assert exported["items"][0]["finding_id"] == issue["findingId"]
        assert exported["items"][0]["comment"] == "测试误报反馈"
        status, err = _post_json(base + "/api/feedback", {
            "findingId": issue["findingId"], "decision": "bogus",
        })
        assert status == 400 and "decision" in err["error"]
        status, err = _post_json(base + "/api/feedback", {
            "findingId": "F-NOTEXIST", "decision": "false_positive",
        })
        assert status == 400 and "找不到" in err["error"]
    finally:
        httpd.shutdown(); httpd.server_close()


def test_page_contains_feedback_controls():
    from easybom.server_page import PAGE_HTML
    assert 'id="expFeedback"' in PAGE_HTML
    assert "sendFeedback" in PAGE_HTML and "FEEDBACK_LABEL" in PAGE_HTML
    assert "/api/feedback" in PAGE_HTML