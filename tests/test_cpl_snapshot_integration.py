"""第五轮 P0-02/P0-03/P1-03：真实 HTTP 路径上的快照、活动 CPL、预检与交付包联动回归。"""
from __future__ import annotations

import hashlib
import io
import json
import urllib.error
import urllib.request
import zipfile

import pytest

from easybom import server
from easybom.delivery import check_delivery_package
from easybom.eda_basis import EDA_PCB_COORDINATE_BASIS

MM_BASIS = dict(EDA_PCB_COORDINATE_BASIS, unit="mm", unitSource="test-fixture-mm")

BOM = (
    "位号,值,封装,制造商,料号,供应商料号,数量\n"
    "R1,10k,0603,YAGEO,RC0603FR-0710KL,C25804,1\n"
    "C1,100nF,0603,YAGEO,CC0603KRX7R9BB104,C14663,1\n"
)
OLD_CPL = (
    "Designator,Mid X(mm),Mid Y(mm),Layer,Rotation,Footprint\n"
    "R1,58.293,-49.911,Top,180,0603\n"
    "C1,67.818,-35.052,Top,0,0603\n"
)
NEW_CPL = (
    "Designator,Mid X(mm),Mid Y(mm),Layer,Rotation,Footprint\n"
    "R1,60.2996,-49.911,Top,180,0603\n"
    "C1,67.818,-35.052,Top,0,0603\n"
)


def _snapshot(r1_x: float = 2374.0) -> dict:
    return {
        "schemaVersion": "2.0", "source": "eda_page", "edaVersion": "4.1.128",
        "projectId": "PRJ-INTEG", "projectName": "集成测试", "variant": "STANDARD",
        "boards": [
            {
                "boardId": "B1", "name": "浇花",
                "pages": [{
                    "sheetId": "S1", "name": "主图", "uuid": "S1",
                    "components": [
                        {"designator": "R1", "value": "10k", "footprint": "0603",
                         "docName": "S1", "docUuid": "S1"},
                        {"designator": "C1", "value": "100nF", "footprint": "0603",
                         "docName": "S1", "docUuid": "S1"},
                    ],
                }],
                "pcb": {
                    "docId": "D1", "name": "PCB", "uuid": "PCB-1", "unit": "mil",
                    "coordinate": dict(EDA_PCB_COORDINATE_BASIS),
                    "components": [
                        {"designator": "R1", "x": r1_x, "y": -1965, "rotation": 180,
                         "layer": "Top", "docName": "PCB", "docUuid": "PCB-1", "docId": "D1"},
                        {"designator": "C1", "x": 2670, "y": -1380, "rotation": 0,
                         "layer": "Top", "docName": "PCB", "docUuid": "PCB-1", "docId": "D1"},
                    ],
                },
            },
            {
                "boardId": "B2", "name": "Board1", "pages": [],
                "pcb": {
                    "docId": "D2", "name": "PCB15", "uuid": "PCB-15", "unit": "mil",
                    "coordinate": dict(EDA_PCB_COORDINATE_BASIS), "components": [],
                },
            },
        ],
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


def _post_raw(url: str, body: bytes, content_type: str = "text/csv"):
    req = urllib.request.Request(url, data=body, headers={"Content-Type": content_type}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, resp.read(), dict(resp.headers)


def _post_raw_err(url: str, body: bytes):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post_raw(url, body, "application/json")
    err = exc.value
    return err.code, err.read().decode("utf-8", "ignore")


def _zip_entries(blob: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        return {n.split("/", 1)[1] if "/" in n else n: zf.read(n)
                for n in zf.namelist() if not n.endswith("/")}


def test_http_cpl_check_active_binding_replacement_and_production_block(base_url, tmp_path):
    audit = _post_json(base_url + "/api/audit", {"bomText": BOM, "name": "board.csv"})
    assert audit.get("ok", True) is True, audit.get("error")

    synced = _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot()})
    assert synced.get("activeCpl") in (None, {})
    assert synced.get("cplInvalidated") is False

    # 上传新 CPL：/api/cpl-check 登记 activeCpl 且坐标通过
    _, new_body, _ = _post_raw(base_url + "/api/cpl-check?name=new.csv", NEW_CPL.encode("utf-8"))
    new_res = json.loads(new_body.decode("utf-8"))
    assert new_res["cplSnapshotValidation"]["status"] == "PASSED"
    assert new_res["cplSnapshotValidation"]["matched"] == 2
    assert new_res["activeCpl"]["fileName"] == "new.csv"
    assert new_res["activeCpl"]["validationStatus"] == "PASSED"
    assert new_res["activeCpl"]["cplSourceHash"] == hashlib.sha256(NEW_CPL.encode()).hexdigest()[:16]

    # 预检不传 cplText：复用同一 activeCpl 并通过全部必需检查
    pf = _post_json(base_url + "/api/preflight", {"profile": "smt"})
    assert pf["status"] == "PASS", pf.get("summary")
    assert pf["cplSnapshotValidation"]["status"] == "PASSED"
    assert pf["productionEligible"] is True

    # 生产包不传 cplText：实际导出的 CPL 必须是 new.csv（哈希绑定一致）
    status, blob, headers = _post_raw(base_url + "/api/package",
                                      json.dumps({"profile": "smt", "mode": "production"}).encode(),
                                      "application/json")
    assert status == 200
    entries = _zip_entries(blob)
    manifest = json.loads(entries["manifest.json"].decode("utf-8"))
    assert manifest["productionEligible"] is True
    pkg_cpl = entries["02_贴片装配/CPL.csv"]
    assert manifest["cplSha256"] == hashlib.sha256(pkg_cpl).hexdigest()
    ev = json.loads(entries["06_证据/evidence.json"].decode("utf-8"))
    assert ev["cplSha256"] == manifest["cplSha256"]
    cpl_text = pkg_cpl.decode("utf-8")
    assert "60.2996" in cpl_text and "67.818" in cpl_text
    assert "mm" in cpl_text.lower()
    zip_path = tmp_path / "prod_new.zip"
    zip_path.write_bytes(blob)
    checked = check_delivery_package(zip_path)
    assert checked["ok"] is True, checked["errors"]
    assert checked["productionEligible"] is True

    # T06：更换为旧 CPL 后旧预检必须立即失效，旧绿色 PASS 不得残留
    _, old_body, _ = _post_raw(base_url + "/api/cpl-check?name=old.csv", OLD_CPL.encode("utf-8"))
    old_res = json.loads(old_body.decode("utf-8"))
    assert old_res["cplSnapshotValidation"]["status"] == "FAILED"
    assert old_res["cplSnapshotValidation"]["mismatched"] == 1
    assert old_res["productionEligible"] is False
    assert old_res["activeCpl"]["fileName"] == "old.csv"
    assert old_res["activeCpl"]["validationStatus"] == "FAILED"
    entry = server._active_entry()
    assert entry is not None and entry.get("preflightResult") is None

    # 旧 CPL 触发的预检：BLOCKED + R1 偏差明确给出，productionEligible=false
    pf_old = _post_json(base_url + "/api/preflight", {"profile": "smt"})
    assert pf_old["status"] == "BLOCKED"
    assert pf_old["cplSnapshotValidation"]["status"] == "FAILED"
    assert pf_old["cplSnapshotValidation"]["mismatched"] == 1
    assert pf_old["productionEligible"] is False
    assert pf_old["productionEligibility"]["coordinateStatus"] == "FAILED"
    assert any("R1" in r or "坐标" in r for r in pf_old["blockingReasons"])
    assert server._active_entry()["activeCpl"]["fileName"] == "old.csv"

    # 正式生产包必须拒绝；错误里不得伪装成可生产，也不得回退用 new.csv
    code, err = _post_raw_err(base_url + "/api/package",
                              json.dumps({"profile": "smt", "mode": "production"}).encode())
    assert code == 400
    assert "不满足正式生产交付条件" in err or "坐标一致性校验失败" in err
    assert "new.csv" not in err

    # 内部审计包可留档诊断，但 manifest 明确 productionEligible=false 且绑定的是旧 CPL 哈希
    status_i, blob_i, _ = _post_raw(base_url + "/api/package",
                                    json.dumps({"profile": "smt", "mode": "internal"}).encode(),
                                    "application/json")
    assert status_i == 200
    entries_i = _zip_entries(blob_i)
    manifest_i = json.loads(entries_i["manifest.json"].decode("utf-8"))
    assert manifest_i["packageMode"] == "internal"
    assert manifest_i["productionEligible"] is False
    assert manifest_i["cplSnapshotValidation"]["status"] == "FAILED"
    pkg_cpl_i = entries_i["02_贴片装配/CPL.csv"]
    assert manifest_i["cplSha256"] == hashlib.sha256(pkg_cpl_i).hexdigest()
    ev_i = json.loads(entries_i["06_证据/evidence.json"].decode("utf-8"))
    assert ev_i["cplSha256"] == manifest_i["cplSha256"]
    assert "58.293" in pkg_cpl_i.decode("utf-8")
    int_zip = tmp_path / "internal_old.zip"
    int_zip.write_bytes(blob_i)
    assert check_delivery_package(int_zip)["ok"] is True

    # /api/cpl-clear 清空活动 CPL 后，预检不再有坐标资料，SMT 任务阻断
    cleared = _post_json(base_url + "/api/cpl-clear", {})
    assert cleared["ok"] is True and cleared["activeCpl"] == {}
    assert server._active_entry()["activeCpl"] is None
    pf_none = _post_json(base_url + "/api/preflight", {"profile": "smt"})
    assert pf_none["status"] != "PASS"
    assert pf_none["productionEligible"] is False
    assert any("CPL" in r for r in pf_none["blockingReasons"])


def test_http_pcb_snapshot_change_invalidates_active_cpl(base_url):
    _post_json(base_url + "/api/audit", {"bomText": BOM, "name": "board.csv"})
    _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot(2374.0)})
    _, body, _ = _post_raw(base_url + "/api/cpl-check?name=new.csv", NEW_CPL.encode("utf-8"))
    res = json.loads(body.decode("utf-8"))
    assert res["cplSnapshotValidation"]["status"] == "PASSED"
    assert server._active_entry()["activeCpl"]["validationStatus"] == "PASSED"

    # T07：PCB 布局变化（R1 从 2374mil 移到 2400mil）后同步快照，旧 CPL 通过状态必须失效
    synced = _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot(2400.0)})
    assert synced.get("cplInvalidated") is True
    ac = server._active_entry().get("activeCpl")
    assert ac is not None and ac.get("stale") is True
    assert synced.get("activeCpl", {}).get("stale") is True

    pf = _post_json(base_url + "/api/preflight", {"profile": "smt"})
    assert pf["status"] != "PASS"
    assert pf["productionEligible"] is False
    assert pf["cplSnapshotValidation"]["status"] != "PASSED"
    code, err = _post_raw_err(base_url + "/api/package",
                              json.dumps({"profile": "smt", "mode": "production"}).encode())
    assert code == 400
    assert "不满足正式生产交付条件" in err

    # 重新上传按新快照重新导出的 CPL 后才能恢复；旧文件仍不能通过
    new2 = NEW_CPL.replace("60.2996", "60.96")  # 2400 mil = 60.96 mm
    _, body2, _ = _post_raw(base_url + "/api/cpl-check?name=new2.csv", new2.encode("utf-8"))
    r2 = json.loads(body2.decode("utf-8"))
    assert r2["cplSnapshotValidation"]["status"] == "PASSED"
    pf2 = _post_json(base_url + "/api/preflight", {"profile": "smt"})
    assert pf2["status"] == "PASS" and pf2["productionEligible"] is True


def test_http_explicit_request_cpl_wins_over_active_and_persists_after_success(base_url):
    _post_json(base_url + "/api/audit", {"bomText": BOM, "name": "board.csv"})
    _post_json(base_url + "/api/project/snapshot", {"snapshot": _snapshot()})
    # 先登记旧 CPL（失败），再在预检请求中显式携带新 CPL：必须以请求文件为准并更新 activeCpl
    _post_raw(base_url + "/api/cpl-check?name=old.csv", OLD_CPL.encode("utf-8"))
    pf = _post_json(base_url + "/api/preflight", {"profile": "smt", "cplText": NEW_CPL})
    assert pf["status"] == "PASS" and pf["productionEligible"] is True
    assert pf["cplSnapshotValidation"]["status"] == "PASSED"
    entry = server._active_entry()
    assert entry["activeCpl"]["fileName"] != "" and entry["activeCpl"]["validationStatus"] == "PASSED"
    assert entry["activeCpl"]["cplSourceHash"] == hashlib.sha256(NEW_CPL.encode()).hexdigest()[:16]

    # 随后不带 cplText 的打包只能使用刚验证的新 CPL
    _, blob, _ = _post_raw(base_url + "/api/package",
                           json.dumps({"profile": "smt", "mode": "production"}).encode(),
                           "application/json")
    entries = _zip_entries(blob)
    manifest = json.loads(entries["manifest.json"].decode("utf-8"))
    pkg_cpl = entries["02_贴片装配/CPL.csv"]
    assert manifest["cplSha256"] == hashlib.sha256(pkg_cpl).hexdigest()
    assert "60.2996" in pkg_cpl.decode("utf-8")