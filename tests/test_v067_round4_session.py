"""v0.6.7 第四轮评审专项 任务 03/04 回归测试。

03：参数核对/一致性/预检/打包在并发修复或会话切换时只能使用同一份“会话+工作版本+快照”依据，
    verify_fresh 不得绕过 registeredAsCurrent=False；旧版本预检不得写入新会话 latest。
04：只改数量写法（2 个 → 2）后来源哈希可能相同，旧 bomText 不得借哈希被认作当前工作版本；
    旧文本核对结果不得登记为当前证据，也不得进入 latest / 预检采购证据 / 生产包 verification.json。
"""
from __future__ import annotations

import base64
import io
import json
import threading
import zipfile

import pytest

from easybom import server
from easybom.model import BomItem

BOM = (
    "位号,值,封装,制造商,料号,供应商料号,数量,分类\n"
    "R1,10k,0603,YAGEO,RC0603-10K,C25804,2 个,电阻\n"
    "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容\n"
)

CATALOG = {
    "name": "第四轮参数目录",
    "entries": {
        "C25804": {
            "mpn": "RC0603-10K",
            "manufacturer": "YAGEO",
            "category": "电阻",
            "package": "0603",
            "parameters": {"resistance": "10kΩ", "tolerance": "±1%", "power": "0.1W"},
        },
        "C14663": {
            "mpn": "CC0603-100N",
            "manufacturer": "YAGEO",
            "category": "电容",
            "package": "0603",
            "parameters": {
                "capacitance": "100nF", "voltage": "50V", "tolerance": "±10%",
                "dielectric": "X7R", "polarity": "nonpolarized",
            },
        },
    },
}

CATALOG_B64 = base64.b64encode(json.dumps(CATALOG, ensure_ascii=False).encode("utf-8")).decode("ascii")


def _reset_server_state() -> None:
    server._SESSIONS.clear()
    server._AUDIT_SESSIONS.clear()
    server._CURRENT["key"] = ""
    server._VERIFY_RESULTS.clear()
    server._VERIFY_LATEST.clear()
    server._REQ.audit_id = ""


def _procurement_check(preflight: dict) -> dict:
    return next(c for c in preflight["checklist"] if c["key"] == "procurement")


def _audit(text: str, name: str, project_id: str) -> dict:
    server.audit_text(text, name, context={"projectName": name, "projectId": project_id})
    return server._active_entry()


def _read_zip_json(data: bytes, suffix: str) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        name = next(n for n in zf.namelist() if n.endswith(suffix))
        return json.loads(zf.read(name).decode("utf-8"))


# ---------------------------------------------------------------------------
# 任务 03：并发版本/快照一致性
# ---------------------------------------------------------------------------

def test_consistency_verify_during_fix_not_registered_current(monkeypatch):
    _reset_server_state()
    entry = _audit(BOM, "cons-fix.csv", "PRJ-CONS-FIX")
    v0 = entry["workingVersion"]["versionId"]

    import easybom.verify as verify_mod
    real_verify_items = verify_mod.verify_items
    started = threading.Event()
    release = threading.Event()

    def slow_verify(*args, **kwargs):
        started.set()
        assert release.wait(15), "等待放行超时"
        return real_verify_items(*args, **kwargs)

    monkeypatch.setattr(verify_mod, "verify_items", slow_verify)
    captured = {}

    def worker():
        captured["result"] = server.run_consistency_check({"catalogFileBase64": CATALOG_B64})

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert started.wait(15)
    applied = server.apply_fix(None)
    assert applied["versionId"] != v0
    release.set()
    t.join(15)
    result = captured["result"]
    # 现场新算结果在计算期间版本已变化：不得当成当前证据，也不得写进 latest 一致性结果
    assert result.get("verificationId", "") == ""
    assert result.get("verificationStaleIgnored") is True
    assert result.get("staleDuringCheck") is True
    assert entry.get("consistencyResult") in (None, {})
    assert entry["lastVerificationId"] == ""
    assert server.latest_verification() is None
    # 新版本重新走一致性检查 + 参数核对能恢复正常绑定
    fresh = server.run_preflight_check({"catalogFileBase64": CATALOG_B64})
    proc = _procurement_check(fresh)
    assert fresh.get("verificationId", "") != ""
    assert proc["details"].get("verificationId") == fresh["verificationId"]
    assert entry["lastVerificationId"] == fresh["verificationId"]


def test_preflight_verify_during_fix_not_registered_current(monkeypatch):
    _reset_server_state()
    entry = _audit(BOM, "pre-fix.csv", "PRJ-PRE-FIX")
    v0 = entry["workingVersion"]["versionId"]

    import easybom.verify as verify_mod
    real_verify_items = verify_mod.verify_items
    started = threading.Event()
    release = threading.Event()

    def slow_verify(*args, **kwargs):
        started.set()
        assert release.wait(15)
        return real_verify_items(*args, **kwargs)

    monkeypatch.setattr(verify_mod, "verify_items", slow_verify)
    captured = {}

    def worker():
        captured["result"] = server.run_preflight_check({"catalogFileBase64": CATALOG_B64})

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert started.wait(15)
    assert server.apply_fix(None)["versionId"] != v0
    release.set()
    t.join(15)
    result = captured["result"]
    assert result.get("verificationId", "") == ""
    assert result.get("verificationStaleIgnored") is True
    assert result.get("staleDuringCheck") is True
    assert _procurement_check(result)["details"].get("verificationId", "") == ""
    assert entry.get("preflightResult") is None
    assert entry["lastVerificationId"] == ""
    assert server.latest_verification() is None


def test_preflight_changed_after_verify_registered_not_saved(monkeypatch):
    """核对已成功登记后、预检结果计算完之前发生修复：旧版本预检不得写入 latest。"""
    _reset_server_state()
    entry = _audit(BOM, "pre-late-fix.csv", "PRJ-PRE-LATE")
    v0 = entry["workingVersion"]["versionId"]

    real_preflight = server.preflight_bom
    started = threading.Event()
    release = threading.Event()

    def slow_preflight(*args, **kwargs):
        started.set()
        assert release.wait(15)
        return real_preflight(*args, **kwargs)

    monkeypatch.setattr(server, "preflight_bom", slow_preflight)
    captured = {}

    def worker():
        captured["result"] = server.run_preflight_check({"catalogFileBase64": CATALOG_B64})

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert started.wait(15)
    assert server.apply_fix(None)["versionId"] != v0
    release.set()
    t.join(15)
    result = captured["result"]
    assert result.get("staleDuringCheck") is True
    assert entry.get("preflightResult") is None
    # 已登记的旧版本核对随修复失效，latest 不再返回
    assert server.latest_verification() is None


def test_preflight_snapshot_change_during_check_not_saved(monkeypatch):
    _reset_server_state()
    entry = _audit(BOM, "pre-snap.csv", "PRJ-PRE-SNAP")

    real_preflight = server.preflight_bom
    started = threading.Event()
    release = threading.Event()

    def slow_preflight(*args, **kwargs):
        started.set()
        assert release.wait(15)
        return real_preflight(*args, **kwargs)

    monkeypatch.setattr(server, "preflight_bom", slow_preflight)
    captured = {}

    def worker():
        captured["result"] = server.run_preflight_check({})

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert started.wait(15)
    # 检查期间工程快照被同步为新对象
    server.sync_project_snapshot({
        "snapshot": {"projectName": "pre-snap.csv", "boards": [{"name": "Board1", "components": []}]},
        "source": "test",
    })
    release.set()
    t.join(15)
    result = captured["result"]
    assert result.get("staleDuringCheck") is True
    assert "快照" in str(result.get("staleDuringCheckReason") or "")
    assert entry.get("preflightResult") is None


def test_preflight_session_switch_during_check_not_saved(monkeypatch):
    _reset_server_state()
    entry_a = _audit(BOM, "switch-a.csv", "PRJ-SW-A")

    real_preflight = server.preflight_bom
    started = threading.Event()
    release = threading.Event()

    def slow_preflight(*args, **kwargs):
        started.set()
        assert release.wait(15)
        return real_preflight(*args, **kwargs)

    monkeypatch.setattr(server, "preflight_bom", slow_preflight)
    captured = {}

    def worker():
        captured["result"] = server.run_preflight_check({})

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert started.wait(15)
    entry_b = _audit(BOM, "switch-b.csv", "PRJ-SW-B")
    release.set()
    t.join(15)
    result = captured["result"]
    assert result.get("staleDuringCheck") is True
    assert "会话" in str(result.get("staleDuringCheckReason") or "")
    assert entry_a.get("preflightResult") is None
    assert entry_b.get("preflightResult") is None


def test_package_cancelled_when_fix_happens_during_build(monkeypatch):
    _reset_server_state()
    entry = _audit(BOM, "pkg-race.csv", "PRJ-PKG-RACE")
    v0 = entry["workingVersion"]["versionId"]

    import easybom.delivery as delivery_mod
    real_build = delivery_mod.build_delivery_zip
    started = threading.Event()
    release = threading.Event()

    def slow_build(*args, **kwargs):
        started.set()
        assert release.wait(15)
        return real_build(*args, **kwargs)

    monkeypatch.setattr(delivery_mod, "build_delivery_zip", slow_build)
    captured = {}

    def worker():
        try:
            captured["result"] = server.run_package_request({"mode": "production"})
        except Exception as exc:  # noqa: BLE001
            captured["error"] = exc

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert started.wait(15)
    assert server.apply_fix(None)["versionId"] != v0
    release.set()
    t.join(15)
    assert "error" in captured and not captured.get("result")
    # 第五轮 P0-02：若预检本身为 BLOCKED，会先被统一生产资格拒绝；否则由打包期间状态变化守卫拒绝
    err = str(captured["error"])
    assert ("生成交付包期间项目状态已变化" in err) or ("不满足正式生产交付条件" in err)
    assert entry.get("preflightResult") is None


def test_package_blocks_preflight_that_became_stale(monkeypatch):
    _reset_server_state()
    entry = _audit(BOM, "pkg-stale.csv", "PRJ-PKG-STALE")
    v0 = entry["workingVersion"]["versionId"]

    real_preflight = server.preflight_bom
    started = threading.Event()
    release = threading.Event()

    def slow_preflight(*args, **kwargs):
        started.set()
        assert release.wait(15)
        return real_preflight(*args, **kwargs)

    monkeypatch.setattr(server, "preflight_bom", slow_preflight)
    captured = {}

    def worker():
        try:
            captured["result"] = server.run_package_request({"mode": "production"})
        except Exception as exc:  # noqa: BLE001
            captured["error"] = exc

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert started.wait(15)
    assert server.apply_fix(None)["versionId"] != v0
    release.set()
    t.join(15)
    assert "error" in captured and not captured.get("result")
    assert "不能生成交付包" in str(captured["error"])
    assert entry.get("preflightResult") is None


# ---------------------------------------------------------------------------
# 任务 04：数量写法修复后来源哈希相同的旧 bomText
# ---------------------------------------------------------------------------

def test_old_bom_text_with_same_source_hash_not_bound_after_quantity_fix():
    _reset_server_state()
    entry = _audit(BOM, "same-hash.csv", "PRJ-SAME-HASH")
    verified = server.run_parameter_verification({"catalog": CATALOG})
    old_vid = verified["verificationId"]
    old_hash = verified["sourceBomHash"]
    assert entry["lastVerificationId"] == old_vid

    applied = server.apply_fix(None)
    assert applied["applied"] >= 1
    # 关键复现场景：只改数量写法，raw 未变，来源哈希保持不变
    assert server._items_source_hash(entry["items"]) == old_hash
    assert entry["lastVerificationId"] == ""

    # 任务 04：旧 bomText 与当前工作版本的有效内容摘要（含 quantity_raw）不同，
    # 即使 raw 来源哈希相同也不能被认作当前工作版本
    ctx = server._verification_session_ctx()
    assert server._text_matches_session(ctx, BOM, "same-hash.csv") is False
    assert server._items_content_hash(server._parse_items_from_text(BOM)) != server._items_content_hash(ctx["items"])

    # 旧 bomText 与当前工作版本文本不同：不绑定 workingVersionId、不登记当前证据
    old_text_result = server.run_parameter_verification({"catalog": CATALOG, "bomText": BOM})
    assert old_text_result.get("registeredAsCurrent") is False
    assert not old_text_result.get("workingVersionId")
    assert old_text_result["verificationId"] != old_vid
    assert entry["lastVerificationId"] == ""
    assert server.latest_verification() is None

    # /api/verification/latest 对应函数：仍为空
    assert server.latest_verification() is None

    # 预检采购证据不携带旧文本的核对结果
    pf_old = server.run_preflight_check({"bomText": BOM})
    assert _procurement_check(pf_old)["details"].get("verificationId", "") == ""
    assert pf_old.get("verificationId", "") == ""
    assert entry.get("preflightResult") is None

    pf_default = server.run_preflight_check({})
    assert _procurement_check(pf_default)["details"].get("verificationId", "") == ""

    # 第六轮保守政策：修复后存在 REVIEW 时仅内部审计包；验证 06_证据/检查状态都不携带旧结果
    with pytest.raises(ValueError, match="REVIEW|内部审计包"):
        server.run_package_request({"mode": "production", "manualReviewApproved": True})
    data, manifest, _ = server.run_package_request({"mode": "internal"})
    evidence = _read_zip_json(data, "06_证据/verification.json")
    status = _read_zip_json(data, "00_交付说明/检查状态.json")
    assert evidence.get("verificationId", "") == ""
    assert status["procurement"]["verificationId"] == ""
    assert old_text_result["verificationId"] not in json.dumps(manifest, ensure_ascii=False)
    assert old_vid not in json.dumps(manifest, ensure_ascii=False)

    # 当前工作版本重新核对后正常绑定并可复现
    fresh = server.run_parameter_verification({"catalog": CATALOG, "bomText": entry["text"]})
    assert fresh.get("registeredAsCurrent") is True
    assert fresh["workingVersionId"] == entry["workingVersion"]["versionId"]
    assert entry["lastVerificationId"] == fresh["verificationId"]
    assert server.latest_verification()["verificationId"] == fresh["verificationId"]
    pf_new = server.run_preflight_check({"bomText": entry["text"]})
    assert _procurement_check(pf_new)["details"].get("verificationId") == fresh["verificationId"]
    data2, manifest2, _ = server.run_package_request({"mode": "internal"})
    assert _read_zip_json(data2, "06_证据/verification.json")["verificationId"] == fresh["verificationId"]


def test_old_bom_text_not_used_even_if_only_quantity_representation_differs():
    """不依赖 apply_fix：手工构造只差数量写法的两份 BOM，确认不会只凭 raw 来源哈希放行。"""
    _reset_server_state()
    v1 = BOM
    v2 = BOM.replace("2 个", "2")
    entry = _audit(v1, "repr.csv", "PRJ-REPR")
    server.audit_text(v2, "repr.csv", context={"projectName": "repr.csv", "projectId": "PRJ-REPR"})
    entry = server._active_entry()
    assert server._items_content_hash(server._parse_items_from_text(v1)) != server._items_content_hash(entry["items"])
    ctx = server._verification_session_ctx()
    assert server._text_matches_session(ctx, v1, "repr.csv") is False
    # 当前版本文本可以被识别为同一工作版本
    assert server._text_matches_session(ctx, v2, "repr.csv") is True
    res = server.run_parameter_verification({"catalog": CATALOG, "bomText": v1})
    assert res.get("registeredAsCurrent") is False
    assert not res.get("workingVersionId")
    assert entry["lastVerificationId"] == ""
    assert server.latest_verification() is None