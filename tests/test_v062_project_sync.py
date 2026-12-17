"""v0.6.2 工程实例模型、工程变化同步、增量复审与问题生命周期测试。"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

from easybom.instances import (
    GLOBAL_RULES,
    build_instance_index,
    compare_snapshots,
    compute_issue_statuses,
    detect_changes,
    infer_assembly,
    infer_role,
    issue_sets_equal,
    normalize_snapshot,
    quick_recheck,
)
from easybom.io import load_bom
from easybom.rules import audit_items

REPO = Path(__file__).resolve().parent.parent

BOM_TEXT = (
    "位号,值,封装,制造商,料号,数量,分类\n"
    "R1,10k,0603,YAGEO,RC0603-10K,1,电阻\n"
    "R2,10k,0603,YAGEO,RC0603-10K,1,电阻\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,1,电容\n"
)


def _write_bom(tmp_path: Path, text: str = BOM_TEXT, name: str = "board.csv") -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8-sig")
    return p


def _snapshot(version: str = "A") -> dict:
    """两次快照：B 版把 R2 的阻值/封装和 C1 的 PCB 层别改掉，并新增 R3。"""
    r2_value = "20k" if version == "B" else "10k"
    r2_fp = "0805" if version == "B" else "0603"
    c1_layer = "Bottom" if version == "B" else "Top"
    sch_comps = [
        {"designator": "R1", "componentId": "sch-r1", "value": "10k", "footprint": "0603"},
        {"designator": "R2", "componentId": "sch-r2", "value": r2_value, "footprint": r2_fp},
        {"designator": "C1", "componentId": "sch-c1", "value": "100nF", "footprint": "0603"},
    ]
    pcb_comps = [
        {"designator": "R1", "componentId": "pcb-r1", "footprint": "0603", "layer": "Top", "x": 1, "y": 2, "rotation": 0},
        {"designator": "R2", "componentId": "pcb-r2", "footprint": r2_fp, "layer": "Top", "x": 3, "y": 4, "rotation": 90},
        {"designator": "C1", "componentId": "pcb-c1", "footprint": "0603", "layer": c1_layer, "x": 5, "y": 6, "rotation": 0},
    ]
    if version == "B":
        sch_comps.append({"designator": "R3", "componentId": "sch-r3", "value": "1k", "footprint": "0603"})
        pcb_comps.append({"designator": "R3", "componentId": "pcb-r3", "footprint": "0603", "layer": "Top", "x": 7, "y": 8, "rotation": 0})
    return {
        "projectName": "测试工程",
        "projectId": "PRJ-TEST",
        "variant": "STANDARD",
        "boards": [{
            "boardId": "BOARD-01",
            "name": "主板",
            "pages": [{"name": "主图页", "uuid": "page-1", "components": sch_comps}],
            "pcb": {"name": "主板 PCB", "uuid": "pcb-1", "components": pcb_comps},
        }],
    }


def test_normalize_snapshot_and_instance_index_map_sch_pcb_bom(tmp_path):
    bom = _write_bom(tmp_path)
    items = load_bom(bom)
    snap = normalize_snapshot(_snapshot("A"))
    assert snap["digest"]
    index = build_instance_index(items, snap)
    s = index["summary"]
    assert s["instanceCount"] == 3
    assert s["boardCount"] == 1
    assert s["schematicComponentCount"] == 3
    assert s["pcbComponentCount"] == 3
    assert s["mappedBomRowCount"] == 3
    r2 = next(x for x in index["instances"] if x["designator"] == "R2")
    assert r2["instanceId"].startswith("INST-")
    assert r2["board"] == "主板"
    assert r2["schematic"]["sheetId"] == "page-1"
    assert r2["schematic"]["componentId"] == "sch-r2"
    assert r2["pcb"]["componentId"] == "pcb-r2"
    assert r2["pcb"]["layer"] == "Top"
    assert r2["bom"]["rowId"].startswith("ROW-")
    assert r2["supplier"]["mpn"] == "RC0603-10K"
    assert r2["role"] == "电气元器件"
    assert r2["assembly"] == "SMT"


def test_multidesignator_bom_row_splits_and_ambiguous_boards(tmp_path):
    text = "位号,值,封装,零件号,数量,分类\n\"R1,R2\",10k,0603,RC0603-10K,2,电阻\n"
    bom = _write_bom(tmp_path, text, "multi.csv")
    items = load_bom(bom)
    index = build_instance_index(items, _snapshot("A"))
    r1 = next(x for x in index["instances"] if x["designator"] == "R1")
    r2 = next(x for x in index["instances"] if x["designator"] == "R2")
    assert r1["bom"]["rowId"] == r2["bom"]["rowId"]
    assert len(index["byBomRow"][r1["bom"]["rowId"]]) == 2

    two_boards = {
        "projectName": "双板工程",
        "boards": [
            {"name": "A板", "pages": [{"name": "P1", "components": [{"designator": "R1", "value": "10k"}]}],
             "pcb": {"components": [{"designator": "R1", "footprint": "0603"}]}},
            {"name": "B板", "pages": [{"name": "P2", "components": [{"designator": "R1", "value": "1k"}]}],
             "pcb": {"components": [{"designator": "R1", "footprint": "0402"}]}},
        ],
    }
    idx2 = build_instance_index([], two_boards)
    assert len(idx2["byDesignator"]["R1"]) == 2
    assert "R1" in idx2["summary"]["ambiguousDesignators"]
    for inst in idx2["instances"]:
        assert "component_identity_ambiguous" in inst["flags"]


def test_role_and_assembly_inference():
    assert infer_role("TP1") == "测试点"
    assert infer_role("MH1", category="安装孔") == "安装孔"
    assert infer_role("FID1", footprint="Fiducial") == "光学定位点"
    assert infer_role("LOGO1", category="文档") == "文档对象"
    assert infer_role("M1", category="结构件") == "机械器件"
    assert infer_assembly(role="电气元器件", footprint="DIP-8") == "THT"
    assert infer_assembly(role="电气元器件", assembly_status="DNP", quantity=0) == "DNP"
    assert infer_assembly(role="电气元器件", assembly_status="optional") == "选装"
    assert infer_assembly(role="安装孔") == "机械装配"
    assert infer_assembly(role="电气元器件", comment="手焊") == "手焊"


def test_compare_snapshots_and_detect_changes(tmp_path):
    prev = normalize_snapshot(_snapshot("A"))
    curr = normalize_snapshot(_snapshot("B"))
    cmp_report = compare_snapshots(prev, curr)
    assert cmp_report["changed"] is True
    assert set(cmp_report["affectedDesignators"]) == {"R2", "C1", "R3"}
    assert "R3" in cmp_report["addedDesignators"]
    assert "R2" in cmp_report["modifiedDesignators"]

    items = load_bom(_write_bom(tmp_path))
    idx_a = build_instance_index(items, prev)
    idx_b = build_instance_index(items, curr)
    diff = detect_changes(idx_a, idx_b)
    assert diff["changed"] is True
    assert set(diff["affectedDesignators"]) == {"R2", "C1", "R3"}
    r2_changes = next(c for c in diff["changes"] if c["designator"] == "R2")
    assert r2_changes["status"] == "changed"
    assert "schematic.value" in r2_changes["fields"]
    assert "pcb.footprint" in r2_changes["fields"]
    c1_changes = next(c for c in diff["changes"] if c["designator"] == "C1")
    assert "pcb.layer" in c1_changes["fields"]
    r3_changes = next(c for c in diff["changes"] if c["designator"] == "R3")
    assert r3_changes["status"] == "added"

    # 删除器件：affectedDesignators 含 R1，removedDesignators 标明移除
    shrunk = json.loads(json.dumps(_snapshot("A")))
    shrunk["boards"][0]["pages"][0]["components"] = [
        c for c in shrunk["boards"][0]["pages"][0]["components"] if c["designator"] != "R1"
    ]
    shrunk["boards"][0]["pcb"]["components"] = [
        c for c in shrunk["boards"][0]["pcb"]["components"] if c["designator"] != "R1"
    ]
    shrunk_idx = build_instance_index(items, normalize_snapshot(shrunk))
    removed = detect_changes(idx_a, shrunk_idx)
    assert "R1" in removed["removedDesignators"]
    assert "R1" in removed["affectedDesignators"]


def test_quick_recheck_matches_full_audit_local_and_global_rules(tmp_path):
    bom = _write_bom(tmp_path)
    items = load_bom(bom)
    previous = audit_items(items)
    full_new = audit_items(items)

    # 局部修改：R2 值/封装变化，受影响行只有 R2 所在行
    changed_items = load_bom(_write_bom(
        tmp_path,
        "位号,值,封装,制造商,料号,数量,分类\n"
        "R1,10k,0603,YAGEO,RC0603-10K,1,电阻\n"
        "R2,20k,0805,YAGEO,RC0603-10K,1,电阻\n"
        "C1,100nF,0603,YAGEO,CC0603-100N,1,电容\n",
        "changed.csv",
    ))
    full_changed = audit_items(changed_items)
    result = quick_recheck(changed_items, previous, ["R2"], full_issues=full_changed, verify_full=False)
    assert result["consistentWithFull"] is True
    assert result["fallbackFull"] is False
    assert result["affectedRows"] == [3]
    assert issue_sets_equal(result["issues"], full_changed)

    # 全局规则变化：新增一行重复位号 R1，增量复审也必须全量重算 duplicate_designator
    dup_items = load_bom(_write_bom(
        tmp_path,
        "位号,值,封装,制造商,料号,数量,分类\n"
        "R1,10k,0603,YAGEO,RC0603-10K,1,电阻\n"
        "R2,10k,0603,YAGEO,RC0603-10K,1,电阻\n"
        "C1,100nF,0603,YAGEO,CC0603-100N,1,电容\n"
        "R1,10k,0603,YAGEO,RC0603-10K,1,电阻\n",
        "dup.csv",
    ))
    full_dup = audit_items(dup_items)
    result2 = quick_recheck(dup_items, previous, ["R1"], full_issues=full_dup, verify_full=False)
    assert result2["consistentWithFull"] is True
    assert "duplicate_designator" in GLOBAL_RULES
    assert any(i.rule == "duplicate_designator" for i in result2["issues"])
    assert issue_sets_equal(result2["issues"], full_dup)

    # 传入故意错误的 full_issues 时，应回退到全量结果（避免漏报）
    fallback = quick_recheck(changed_items, previous, ["R2"], full_issues=[], verify_full=False)
    assert fallback["fallbackFull"] is True
    assert issue_sets_equal(fallback["issues"], [])
    assert full_new is not None


def test_issue_status_lifecycle_waived_and_stale():
    prev = [
        {"findingId": "F1", "level": "Warning", "rule": "missing_value", "designators": ["R1"], "message": "缺少值-1", "row": 1},
        {"findingId": "F2", "level": "Warning", "rule": "missing_value", "designators": ["R2"], "message": "缺少值-旧", "row": 2},
        {"findingId": "F3", "level": "Info", "rule": "missing_supplier_pn", "designators": ["C1"], "message": "缺少供应商料号", "row": 3},
    ]
    curr = [
        {"findingId": "F1", "level": "Warning", "rule": "missing_value", "designators": ["R1"], "message": "缺少值-1", "row": 1},
        {"findingId": "F4", "level": "Warning", "rule": "missing_value", "designators": ["R2"], "message": "缺少值-新", "row": 2},
    ]
    report = {"affectedDesignators": ["R2"], "removedDesignators": []}
    res = compute_issue_statuses(prev, curr, change_report=report, waived={"F1": {"note": "客户确认"}})
    st = res["statuses"]
    assert st["F1"]["status"] == "Waived"
    assert st["F4"]["status"] == "Changed"
    assert st["F2"]["status"] == "Changed"  # 同规则同位号但文案变化
    assert st["F3"]["status"] == "Resolved"
    assert res["counts"]["Waived"] == 1
    assert res["counts"]["Resolved"] == 1

    # 删除器件对应旧问题 -> Removed
    res2 = compute_issue_statuses(prev, [curr[0]], change_report={"affectedDesignators": ["R2", "C1"], "removedDesignators": ["C1"]})
    assert res2["statuses"]["F3"]["status"] == "Removed"
    # 工程快照变化但尚未重核：状态保留并标记 Stale
    res3 = compute_issue_statuses(prev, prev, change_report=report, stale=True)
    assert res3["stale"] is True
    assert all("Stale" in row["note"] for row in res3["statuses"].values())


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


def test_server_project_snapshot_recheck_and_issue_status(base_url):
    first = _post_json(base_url + "/api/audit", {
        "bomText": BOM_TEXT, "name": "工程A.csv",
        "context": {"projectName": "工程A", "boards": [{"name": "主板", "pages": ["主图页"], "pcb": "主板 PCB"}]},
    })
    audit_a = first["auditId"]
    assert first["project"]["instanceSummary"]["instanceCount"] == 3
    assert first["project"]["stale"] is False

    state = _get_json(base_url + "/api/project/instances")
    assert state["project"]["projectName"] == "工程A"
    assert state["project"]["stale"] is False

    # 第一次快照作为实例基线，不应把刚审完的结果判成 Stale
    snap_a = _snapshot("A")
    r1 = _post_json(base_url + "/api/project/snapshot", {"snapshot": snap_a})
    assert r1["stale"] is False
    assert r1["changeReport"]["baseline"] is True
    # 首次采集只建立基线，不应把所有当前问题误标为「已变化」
    assert "Changed" not in (r1["issueStatuses"].get("counts") or {})
    assert r1["instanceSummary"]["schematicComponentCount"] == 3
    assert r1["instanceSummary"]["pcbComponentCount"] == 3

    # 工程被修改：R2 值/封装变化、C1 所在层变化、新增 R3 -> 旧结果 Stale
    r2 = _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot("B")})
    assert r2["stale"] is True
    assert set(r2["changeReport"]["affectedDesignators"]) == {"R2", "C1", "R3"}
    assert "本次工程修改涉及 3 个位号" in r2["changeSummary"]

    # 增量复审：新 BOM 把 R2 改成 20k/0805 并补齐快照新增的 R3，结果必须与全量一致且清除 Stale
    changed_bom = (
        "位号,值,封装,制造商,料号,供应商料号,数量,分类\n"
        "R1,10k,0603,YAGEO,RC0603-10K,,1,电阻\n"
        "R2,20k,0805,YAGEO,RC0603-10K,,1,电阻\n"
        "C1,100nF,0603,YAGEO,CC0603-100N,,1,电容\n"
        "R3,1k,0603,YAGEO,RC0603-1K,C12345,1,电阻\n"
    )
    rechecked = _post_json(base_url + "/api/project/recheck", {
        "mode": "affected", "designators": ["R2"], "bomText": changed_bom, "bomName": "工程A.csv",
        "snapshot": _snapshot("B"),
    })
    assert rechecked["recheck"]["mode"] == "affected"
    assert rechecked["recheck"]["affectedRows"] == [3]
    assert rechecked["recheck"]["consistentWithFull"] is True
    assert rechecked["recheck"]["stale"] is False
    assert rechecked["project"]["stale"] is False
    assert rechecked["auditId"] == audit_a
    assert rechecked["issueStatuses"]["counts"]

    # 人工豁免一个问题，再恢复，状态计数随之变化
    issues = rechecked["issues"]
    assert issues
    fid = issues[0]["findingId"]
    waived = _post_json(base_url + "/api/issue-status", {"findingId": fid, "status": "waived", "note": "测试豁免"})
    assert waived["issueStatuses"]["statuses"][fid]["status"] == "Waived"
    assert waived["issueStatuses"]["counts"].get("Waived", 0) >= 1
    restored = _post_json(base_url + "/api/issue-status", {"findingId": fid, "status": "open"})
    assert restored["issueStatuses"]["statuses"][fid]["status"] != "Waived"

    # 多工程隔离：再审计工程B 不影响工程A 的 auditId 上下文
    second = _post_json(base_url + "/api/audit", {
        "bomText": BOM_TEXT, "name": "工程B.csv",
        "context": {"projectName": "工程B", "boards": [{"name": "B板", "pages": ["B图页"], "pcb": "B PCB"}]},
    })
    assert second["auditId"] != audit_a
    latest_state = _get_json(base_url + "/api/project/instances")
    assert latest_state["project"]["projectName"] == "工程B"
    isolated_a = _get_json(base_url + "/api/project/instances", headers={"X-EasyBOM-Audit-Id": audit_a})
    assert isolated_a["project"]["projectName"] == "测试工程"
    # 工程A 版快照与补齐后的新 BOM 均包含 R3，共 4 个实例且 R3 不再只是工程侧遗留器件
    assert isolated_a["index"]["summary"]["instanceCount"] == 4
    assert "R3" not in isolated_a["index"]["summary"]["projectOnlyDesignators"]


def test_page_contains_v062_project_sync_controls(base_url):
    with urllib.request.urlopen(base_url + "/", timeout=10) as resp:
        html = resp.read().decode("utf-8")
    assert "projectBox" in html
    assert "syncProjectBtn" in html
    assert "quickRecheckBtn" in html
    assert "collectProjectSnapshot" in html
    assert "recheckProject" in html
    assert "标记豁免" in html
    assert "/api/project/recheck" in html


def test_cli_instances_command(tmp_path):
    bom = _write_bom(tmp_path)
    snap_file = tmp_path / "snapshot.json"
    snap_file.write_text(json.dumps(_snapshot("A"), ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "instances.json"
    proc = subprocess.run(
        [sys.executable, "-m", "easybom", "instances", str(bom), "--snapshot", str(snap_file), "-o", str(out)],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["summary"]["instanceCount"] == 3
    assert data["summary"]["schematicComponentCount"] == 3
    assert len(data["instances"]) == 3