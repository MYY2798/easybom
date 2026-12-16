"""v0.6.5 生产交付中心：交付 ZIP、脱敏边界、package-check、CLI、API 与页面。"""
from __future__ import annotations

import hashlib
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
    SUMS_NAME,
    build_delivery_zip,
    check_delivery_package,
    write_delivery_package,
)
from easybom.io import load_bom
from easybom.preflight import preflight_bom

REPO = Path(__file__).resolve().parent.parent

BOM_TEXT = (
    "位号,值,封装,制造商,料号,供应商料号,数量,分类\n"
    "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容\n"
)


def _write_bom(tmp_path: Path) -> Path:
    p = tmp_path / "board.csv"
    p.write_text(BOM_TEXT, encoding="utf-8-sig")
    return p


def _items(tmp_path: Path):
    return load_bom(_write_bom(tmp_path))


def _snapshot() -> dict:
    return {
        "projectName": "交付测试工程",
        "projectId": "PRJ-PKG",
        "variant": "STANDARD",
        "boards": [{
            "boardId": "B1", "name": "主板",
            "pages": [{"name": "主图页", "uuid": "p1", "components": [
                {"designator": "R1", "value": "10k", "footprint": "0603"},
                {"designator": "R2", "value": "10k", "footprint": "0603"},
                {"designator": "C1", "value": "100nF", "footprint": "0603"},
            ]}],
            "pcb": {"name": "主板PCB", "components": [
                {"designator": "R1", "footprint": "0603", "layer": "Top", "x": 1, "y": 2},
                {"designator": "R2", "footprint": "0603", "layer": "Top", "x": 3, "y": 4},
                {"designator": "C1", "footprint": "0603", "layer": "Top", "x": 5, "y": 6},
            ]},
        }],
    }


def _cpl():
    text = (
        "Designator,Mid X,Mid Y,Layer,Rotation,Footprint\n"
        "R1,1,2,Top,0,0603\nR2,3,4,Top,0,0603\nC1,5,6,Top,0,0603\n"
    )
    return parse_cpl_bytes(text.encode("utf-8"), "cpl.csv")


def _verify_result() -> dict:
    return {
        "verificationId": "VF-PKG",
        "catalog": {"name": "测试目录", "entries": 3},
        "items": [
            {"designators": ["R1"], "status": "match"},
            {"designators": ["R2"], "status": "match"},
            {"designators": ["C1"], "status": "match"},
        ],
        "findings": [],
        "summary": {"metrics": {}, "coverage": []},
        "coverage": [],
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


def _preflight(tmp_path: Path, **kwargs) -> dict:
    return preflight_bom(
        _items(tmp_path), snapshot=_snapshot(), cpl=_cpl(), verify_result=_verify_result(),
        supply=_supply_good(), profile=kwargs.pop("profile", "batch"), **kwargs,
    )


def test_production_package_structure_manifest_and_check(tmp_path):
    items = _items(tmp_path)
    pre = _preflight(tmp_path)
    assert pre["status"] == "PASS", pre["summary"]
    data, manifest = build_delivery_zip(
        pre, items, bom_text=BOM_TEXT, bom_name="board.csv", snapshot=_snapshot(),
        cpl=_cpl(), verify_result=_verify_result(), supply=_supply_good(), mode="production",
    )
    out = write_delivery_package(data, tmp_path / "prod.zip")
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
    assert "00_交付说明/README.html" in names
    assert "00_交付说明/检查状态.json" in names
    assert "01_BOM/BOM_原始.csv" in names
    assert "01_BOM/BOM_修订.csv" in names
    assert "02_CPL/CPL.csv" in names
    assert "04_采购核对/采购清单.csv" in names
    assert "04_采购核对/供应链风险.csv" in names
    assert "05_报告/综合审计报告.html" in names
    assert "06_证据/evidence.json" in names
    assert MANIFEST_NAME in names and SUMS_NAME in names
    # 对外生产包不得包含内部价格/内部审核记录/完整证据链
    assert "04_采购核对/参考价格明细.csv" not in names
    assert "00_交付说明/内部审核记录.json" not in names
    assert "06_证据/内部证据完整.json" not in names
    assert manifest["packageMode"] == "production"
    assert manifest["excludedForProduction"]
    check = check_delivery_package(out)
    assert check["ok"] is True, check["errors"]
    assert check["packageMode"] == "production"
    assert check["checkedFiles"] == len(manifest["files"])


def test_internal_package_keeps_price_and_internal_records(tmp_path):
    items = _items(tmp_path)
    pre = _preflight(tmp_path)
    data, manifest = build_delivery_zip(
        pre, items, bom_text=BOM_TEXT, bom_name="board.csv", snapshot=_snapshot(),
        cpl=_cpl(), verify_result=_verify_result(), supply=_supply_good(), mode="internal",
    )
    out = write_delivery_package(data, tmp_path / "internal.zip")
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        price_csv = zf.read("04_采购核对/参考价格明细.csv").decode("utf-8-sig")
        state = json.loads(zf.read("00_交付说明/检查状态.json").decode("utf-8"))
    assert "04_采购核对/参考价格明细.csv" in names
    assert "00_交付说明/内部审核记录.json" in names
    assert "06_证据/内部证据完整.json" in names
    assert "参考单价" in price_csv and "0.02" in price_csv
    assert state["estimate"]["referenceTotal"] == pytest.approx(0.09)
    assert manifest["packageMode"] == "internal"
    assert manifest["excludedForProduction"] == []
    assert check_delivery_package(out)["ok"] is True


def test_package_check_detects_tamper_and_restricted_file(tmp_path):
    items = _items(tmp_path)
    pre = _preflight(tmp_path)
    data, _ = build_delivery_zip(
        pre, items, bom_text=BOM_TEXT, bom_name="board.csv", snapshot=_snapshot(),
        cpl=_cpl(), verify_result=_verify_result(), supply=_supply_good(), mode="production",
    )
    good = write_delivery_package(data, tmp_path / "good.zip")
    # 篡改 BOM_修订.csv 内容 -> 哈希不符
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(tampered, "w") as dst:
        for name in src.namelist():
            blob = src.read(name)
            if name == "01_BOM/BOM_修订.csv":
                blob = blob + b"\nHACKED\n"
            dst.writestr(name, blob)
    res = check_delivery_package(tampered)
    assert res["ok"] is False
    assert any("SHA256" in e or "大小不符" in e for e in res["errors"])
    assert any("SHA256SUMS" in e for e in res["errors"])

    # 内部包伪装成对外生产包并夹带参考价格明细 -> 脱敏校验必须报错
    internal_data, _ = build_delivery_zip(
        pre, items, bom_text=BOM_TEXT, bom_name="board.csv", snapshot=_snapshot(),
        cpl=_cpl(), verify_result=_verify_result(), supply=_supply_good(), mode="internal",
    )
    entries = {}
    with zipfile.ZipFile(io.BytesIO(internal_data)) as zf:
        for name in zf.namelist():
            entries[name] = zf.read(name)
    entries.pop("00_交付说明/内部审核记录.json")
    entries.pop("06_证据/内部证据完整.json")
    manifest = json.loads(entries.pop(MANIFEST_NAME).decode("utf-8"))
    entries.pop(SUMS_NAME)
    manifest["packageMode"] = "production"
    manifest["excludedForProduction"] = ["内部价格"]
    manifest["files"] = [
        {"path": p, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
        for p, b in sorted(entries.items())
    ]
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    entries[MANIFEST_NAME] = manifest_bytes
    sums = "\n".join(
        f"{hashlib.sha256(entries[p]).hexdigest()}  {p}" for p in sorted(entries)
    ) + "\n"
    entries[SUMS_NAME] = sums.encode("utf-8")
    disguised = tmp_path / "disguised.zip"
    with zipfile.ZipFile(disguised, "w") as dst:
        for p in sorted(entries):
            dst.writestr(p, entries[p])
    res2 = check_delivery_package(disguised)
    assert res2["ok"] is False
    assert any("参考价格" in e and "受限内部文件" in e for e in res2["errors"])

    # 不是 ZIP / 不存在
    bad = tmp_path / "not.zip"
    bad.write_text("not a zip", encoding="utf-8")
    assert check_delivery_package(bad)["ok"] is False
    assert check_delivery_package(tmp_path / "missing.zip")["ok"] is False


def test_cli_package_and_package_check(tmp_path):
    bom = _write_bom(tmp_path)
    cpl = tmp_path / "cpl.csv"
    cpl.write_text(
        "Designator,Mid X,Mid Y,Layer,Rotation,Footprint\n"
        "R1,1,2,Top,0,0603\nR2,3,4,Top,0,0603\nC1,5,6,Top,0,0603\n",
        encoding="utf-8",
    )
    out_zip = tmp_path / "delivery.zip"
    proc = subprocess.run(
        [sys.executable, "-m", "easybom", "package", str(bom), "--cpl", str(cpl),
         "--profile", "smt", "--mode", "production", "--json", "-o", str(out_zip)],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    printed = json.loads(proc.stdout)
    assert printed["packageMode"] == "production"
    assert printed["status"] == "PASS"
    assert out_zip.exists() and out_zip.stat().st_size > 1000

    chk = subprocess.run(
        [sys.executable, "-m", "easybom", "package-check", str(out_zip), "--json"],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert chk.returncode == 0, chk.stderr
    chk_json = json.loads(chk.stdout)
    assert chk_json["ok"] is True and chk_json["checkedFiles"] >= 9

    # 篡改后 package-check 退出码应为 1
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(out_zip) as src, zipfile.ZipFile(tampered, "w") as dst:
        for name in src.namelist():
            blob = src.read(name)
            if name == "00_交付说明/README.html":
                blob = blob + b"tampered"
            dst.writestr(name, blob)
    chk2 = subprocess.run(
        [sys.executable, "-m", "easybom", "package-check", str(tampered)],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert chk2.returncode == 1

    # 严格场景缺参数目录/供应链 -> 仍生成交付包但记录 INCOMPLETE；--strict 返回 1
    out_strict = tmp_path / "strict.zip"
    proc2 = subprocess.run(
        [sys.executable, "-m", "easybom", "package", str(bom), "--profile", "strict",
         "--mode", "internal", "--json", "--strict", "-o", str(out_strict)],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc2.returncode == 1, proc2.stderr
    data2 = json.loads(proc2.stdout)
    assert data2["packageMode"] == "internal"
    assert data2["status"] == "INCOMPLETE"
    assert out_strict.exists()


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


def _post_json(url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_server_package_endpoint(tmp_path, base_url):
    audit = _post_json(base_url + "/api/audit", {"bomText": BOM_TEXT, "name": "交付板.csv"})
    assert audit["auditId"]
    caps = _get_json(base_url + "/api/health")["capabilities"]
    assert caps.get("package") is True
    assert caps.get("package_modes") == 2

    cpl_text = (
        "Designator,Mid X,Mid Y,Layer,Rotation,Footprint\n"
        "R1,1,2,Top,0,0603\nR2,3,4,Top,0,0603\nC1,5,6,Top,0,0603\n"
    )
    body = json.dumps({"profile": "smt", "cplText": cpl_text, "mode": "production"}).encode("utf-8")
    req = urllib.request.Request(
        base_url + "/api/package", data=body,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        assert resp.headers.get("Content-Type") == "application/zip"
        filename = resp.headers.get("X-EasyBOM-Filename") or ""
        blob = resp.read()
    assert filename.endswith(".zip") and "production" in filename
    prod = write_delivery_package(blob, tmp_path / "api_prod.zip")
    check = check_delivery_package(prod)
    assert check["ok"] is True, check["errors"]
    with zipfile.ZipFile(prod) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
    assert manifest["status"] == "PASS"
    assert "00_交付说明/README.html" in names
    assert "04_采购核对/参考价格明细.csv" not in names

    # 服务端打包同样更新了 latest preflight
    latest = _get_json(base_url + "/api/preflight/latest")
    assert latest["preflight"]["status"] == "PASS"

    # 内部完整包
    body2 = json.dumps({"profile": "smt", "cplText": cpl_text, "mode": "internal"}).encode("utf-8")
    req2 = urllib.request.Request(
        base_url + "/api/package", data=body2,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req2, timeout=30) as resp2:
        blob2 = resp2.read()
    internal = write_delivery_package(blob2, tmp_path / "api_internal.zip")
    with zipfile.ZipFile(internal) as zf2:
        assert "04_采购核对/参考价格明细.csv" in zf2.namelist()
        assert "00_交付说明/内部审核记录.json" in zf2.namelist()
    assert check_delivery_package(internal)["ok"] is True

    # 非法 mode 返回 400
    bad_req = urllib.request.Request(
        base_url + "/api/package",
        data=json.dumps({"mode": "public-all"}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(bad_req, timeout=20)
    assert excinfo.value.code == 400


def test_page_contains_v065_package_controls(base_url):
    with urllib.request.urlopen(base_url + "/", timeout=10) as resp:
        html = resp.read().decode("utf-8")
    for marker in ("导出生产交付包", "导出内部完整包", "downloadDeliveryPackage", "/api/package",
                   "preDlPkgProd", "preDlPkgInt", "v0.6.5"):
        assert marker in html