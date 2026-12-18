"""v0.6.7 第一阶段最终收尾（独立技术评审 A–E）回归测试。

A. CPL 坐标必须整串解析：``.5`` / ``-.5`` / ``−12.5`` 不能被读错，非法格式不能被截断成数字。
B. BOM 工作版本在核对计算期间变化（自动修复/撤销/重新导入）时，旧结果不得登记为新版本有效结果。
C. 参数核对结果读取必须按审计会话隔离，工程 B 不能拿到工程 A 的结果（即使 BOM 完全相同）。
D. 带 bomText 的预检/打包不得绕过工作版本绑定；无法确认版本关联的历史结果不算当前证据。
E. X/Y 两轴单位不一致时不做静默换算，一致性检查报 Error、交付包拒绝。
"""
from __future__ import annotations

import threading

import pytest

from easybom import server
from easybom.cpl import check_bom_cpl, parse_cpl
from easybom.delivery import build_delivery_zip
from easybom.model import BomItem

HEADER_MM = "Designator,Mid X (mm),Mid Y (mm),Layer,Rotation\n"

BOM = (
    "位号,值,封装,制造商,料号,供应商料号,数量,分类\n"
    "R1,10k,0603,YAGEO,RC0603-10K,C25804,2 个,电阻\n"
    "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻\n"
    "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容\n"
)

CATALOG = {
    "name": "最终收尾参数目录",
    "entries": {
        "C25804": {
            "mpn": "RC0603FR-0710KL",
            "manufacturer": "YAGEO",
            "category": "电阻",
            "package": "0603",
            "parameters": {"resistance": "10kΩ", "tolerance": "±1%", "power": "0.1W"},
        },
        "C14663": {
            "mpn": "CC0603KRX7R9BB104",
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

ITEMS = [
    BomItem(designators=["R1"], value="10k", footprint="0603", quantity=2),
    BomItem(designators=["R2"], value="10k", footprint="0603", quantity=1),
    BomItem(designators=["C1"], value="100nF", footprint="0603", quantity=1),
]


def _parse(tmp_path, text: str, name: str = "cpl.csv"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return parse_cpl(path)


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


# ---------------------------------------------------------------------------
# A. CPL 完整字符串解析
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cell,expected", [
    (".5", 0.5),
    ("-.5", -0.5),
    ("−12.5", -12.5),   # U+2212 负号
    ("+3.", 3.0),
    ("-0.0", 0.0),
    ("60.706mm", 60.706),
])
def test_coordinate_parsed_as_whole_string(tmp_path, cell, expected):
    parsed = _parse(tmp_path, HEADER_MM + f"R1,{cell},1.25,Top,0\n")
    row = parsed.rows[0]
    assert row.coord_error == ""
    assert row.x == pytest.approx(expected)


@pytest.mark.parametrize("cell", [
    "12.3.4", "12/34", "1,25", "--10", "NaN", "Infinity", "1e3", "10厘米", "10μm", "abc", "1 2",
])
def test_malformed_coordinate_is_never_silently_parsed(tmp_path, cell):
    # 统一给单元格加引号：像 1,25 这种带逗号的值在 CSV 里必须是一个字段
    parsed = _parse(tmp_path, HEADER_MM + f'"R1","{cell}","1.25","Top","0"\n')
    row = parsed.rows[0]
    # 不能猜出任何数值
    assert row.x is None
    message = row.coord_error
    assert message, f"{cell} 必须给出错误说明"
    # 错误信息必须含行号、位号、坐标轴与原始值
    assert "第 2 行" in message
    assert "R1" in message
    assert "X 坐标" in message
    assert cell in message
    # 一致性检查必须按 Error 报告，而不是当作通过
    result = check_bom_cpl(ITEMS, parsed)
    errors = [i for i in result["issues"] if i.rule == "invalid_coordinate"]
    assert errors and errors[0].level == "Error"
    assert cell in errors[0].message
    # 交付包必须拒绝这份坐标
    with pytest.raises(ValueError, match="坐标不完整"):
        build_delivery_zip({}, ITEMS, cpl=parsed)


def test_unknown_ascii_unit_still_rejected(tmp_path):
    with pytest.raises(ValueError, match="无法识别"):
        _parse(tmp_path, HEADER_MM + "R1,60cm,2mm,Top,0\n")


def test_real_eda_tsv_cell_units_and_values_preserved(tmp_path):
    tsv = (
        "Designator\tDevice\tFootprint\tMid X\tMid Y\tLayer\tRotation\n"
        "R1\t10k\t0603\t60.706mm\t-61.849mm\tTop\t0\n"
        "R2\t10k\t0603\t0mm\t2.5mm\tBottom\t90\n"
        "C1\t100nF\t0603\t-1.25mm\t0.5mm\tTop\t180\n"
    )
    parsed = _parse(tmp_path, tsv, "PickAndPlace.txt")
    assert [(r.designator, r.x, r.y) for r in parsed.rows] == [
        ("R1", 60.706, -61.849),
        ("R2", 0.0, 2.5),
        ("C1", -1.25, 0.5),
    ]
    assert parsed.x_unit == "mm" and parsed.y_unit == "mm"
    assert parsed.axis_unit_conflict is False


def test_real_eda_tsv_mil_cells_parsed(tmp_path):
    tsv = (
        "Designator\tFootprint\tMid X\tMid Y\tLayer\tRotation\n"
        "R1\t0603\t2390mil\t-2435mil\tTop\t0\n"
    )
    parsed = _parse(tmp_path, tsv, "PickAndPlace_mil.txt")
    assert parsed.x_unit == "mil" and parsed.y_unit == "mil"
    assert parsed.rows[0].x == 2390.0 and parsed.rows[0].y == -2435.0


def test_empty_coordinate_still_reported_as_invalid(tmp_path):
    parsed = _parse(tmp_path, HEADER_MM + "R1,,2,Top,0\n")
    row = parsed.rows[0]
    assert row.x is None and row.coord_error == ""
    result = check_bom_cpl(ITEMS, parsed)
    assert any(i.rule == "invalid_coordinate" and i.level == "Error" for i in result["issues"])


# ---------------------------------------------------------------------------
# E. X/Y 跨轴单位一致性
# ---------------------------------------------------------------------------

def test_cross_axis_header_units_conflict_flagged(tmp_path):
    parsed = _parse(tmp_path, "Designator,Mid X (mm),Mid Y (mil),Layer,Rotation\nR1,1.5,-2,Top,0\n")
    assert parsed.x_unit == "mm" and parsed.y_unit == "mil"
    assert parsed.axis_unit_conflict is True
    assert "不一致" in parsed.unit_message
    result = check_bom_cpl(ITEMS, parsed)
    assert any(i.rule == "cpl_axis_unit_mismatch" and i.level == "Error" for i in result["issues"])
    with pytest.raises(ValueError, match="单位不一致"):
        build_delivery_zip({}, ITEMS, cpl=parsed)


def test_cross_axis_cell_units_conflict_flagged(tmp_path):
    tsv = (
        "Designator\tMid X\tMid Y\tLayer\tRotation\n"
        "R1\t1mm\t2mil\tTop\t0\n"
        "R2\t3mm\t4mil\tTop\t0\n"
    )
    parsed = _parse(tmp_path, tsv, "cpl.tsv")
    assert parsed.x_unit == "mm" and parsed.y_unit == "mil"
    assert parsed.axis_unit_conflict is True
    assert parsed.rows[0].x == 1.0 and parsed.rows[0].y == 2.0


def test_same_axis_mixed_units_still_rejected(tmp_path):
    with pytest.raises(ValueError, match="混用单位"):
        _parse(tmp_path, "Designator,Mid X,Mid Y\nR1,1mm,2mm\nR2,3mil,4mm\n")


# ---------------------------------------------------------------------------
# B. 核对期间工作版本变化
# ---------------------------------------------------------------------------

def test_verification_started_before_fix_is_not_registered_as_current(monkeypatch):
    _reset_server_state()
    entry = _audit(BOM, "concurrent-fix.csv", "PRJ-CONCURRENT")
    v0 = entry["workingVersion"]["versionId"]

    import easybom.verify as verify_mod

    real_verify_items = verify_mod.verify_items
    started = threading.Event()
    release = threading.Event()

    def slow_verify(*args, **kwargs):
        started.set()
        assert release.wait(15), "测试等待核对释放超时"
        return real_verify_items(*args, **kwargs)

    monkeypatch.setattr(verify_mod, "verify_items", slow_verify)
    captured = {}

    def worker():
        captured["result"] = server.run_parameter_verification({"catalog": CATALOG})

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    assert started.wait(15), "核对线程未开始"

    # 核对计算期间执行自动修复，工作版本从 v0 变成 v1
    applied = server.apply_fix(None)
    assert applied["versionId"] != v0
    assert entry["lastVerificationId"] == ""

    release.set()
    thread.join(15)
    result = captured["result"]
    # 结果仍然保留可追溯，但被明确标记为过期，且不登记为当前有效结果
    assert result.get("stale") is True
    assert result.get("registeredAsCurrent") is False
    assert result["workingVersionId"] == v0
    assert result.get("staleReasons")
    assert entry["lastVerificationId"] == ""
    assert server.latest_verification() is None
    assert result["verificationId"] not in server._VERIFY_LATEST.values()
    assert _procurement_check(server.run_preflight_check({}))["details"].get("verificationId", "") == ""
    # 当前版本重新核对后可正常取回
    fresh = server.run_parameter_verification({"catalog": CATALOG})
    assert entry["lastVerificationId"] == fresh["verificationId"]
    assert server.latest_verification()["verificationId"] == fresh["verificationId"]


def test_verification_started_before_new_audit_is_not_registered(monkeypatch):
    _reset_server_state()
    entry_a = _audit(BOM, "project-a.csv", "PRJ-A")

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
        captured["result"] = server.run_parameter_verification({"catalog": CATALOG})

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    assert started.wait(15)
    # 核对期间导入另一个工程的 BOM：当前会话已切换
    entry_b = _audit(BOM, "project-b.csv", "PRJ-B")
    release.set()
    thread.join(15)
    result = captured["result"]
    assert result.get("stale") is True
    assert result.get("registeredAsCurrent") is False
    assert entry_a["lastVerificationId"] == ""
    assert entry_b["lastVerificationId"] == ""
    assert server.latest_verification() is None


def test_two_concurrent_verifications_on_same_version_both_usable():
    _reset_server_state()
    entry = _audit(BOM, "concurrent-ok.csv", "PRJ-OK")
    started = threading.Barrier(2)
    results = []

    def worker():
        started.wait(10)
        results.append(server.run_parameter_verification({"catalog": CATALOG}))

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert len(results) == 2
    ids = {r["verificationId"] for r in results}
    assert len(ids) == 2
    # 同一版本上两次核对都有效，会话指向最后一次，不能出现互相破坏
    assert entry["lastVerificationId"] in ids
    assert server.latest_verification()["verificationId"] == entry["lastVerificationId"]
    for vid in ids:
        assert server.get_verification(vid) is not None


# ---------------------------------------------------------------------------
# C. 跨会话读取隔离
# ---------------------------------------------------------------------------

def test_other_project_without_verification_sees_nothing():
    _reset_server_state()
    _audit(BOM, "iso-a.csv", "PRJ-ISO-A")
    verified = server.run_parameter_verification({"catalog": CATALOG})
    vid_a = verified["verificationId"]

    # 工程 B 还没有核对过
    _audit(BOM, "iso-b.csv", "PRJ-ISO-B")
    assert server.latest_verification() is None
    assert _procurement_check(server.run_preflight_check({}))["details"].get("verificationId", "") == ""
    # 但 A 的结果仍然可以通过显式 ID 检索（审计留痕）
    assert server.get_verification(vid_a) is not None


def test_identical_bom_across_projects_not_reused():
    _reset_server_state()
    _audit(BOM, "same-a.csv", "PRJ-SAME-A")
    vid_a = server.run_parameter_verification({"catalog": CATALOG})["verificationId"]

    entry_b = _audit(BOM, "same-b.csv", "PRJ-SAME-B")
    assert server.latest_verification() is None
    # 显式带上别的工程的 verificationId 也不能作为 B 的证据
    preflight_b = server.run_preflight_check({"verificationId": vid_a})
    procurement = _procurement_check(preflight_b)
    assert procurement["details"].get("verificationId", "") == ""
    assert preflight_b.get("verificationStaleIgnored") is True
    assert entry_b["lastVerificationId"] == ""


def test_switching_back_to_original_audit_returns_its_own_result():
    _reset_server_state()
    entry_a = _audit(BOM, "switch-a.csv", "PRJ-SWITCH-A")
    vid_a = server.run_parameter_verification({"catalog": CATALOG})["verificationId"]
    audit_a = entry_a["auditId"]

    entry_b = _audit(BOM, "switch-b.csv", "PRJ-SWITCH-B")
    vid_b = server.run_parameter_verification({"catalog": CATALOG})["verificationId"]
    audit_b = entry_b["auditId"]

    # 模拟前端按标签页回传 auditId：A/B 各自取回自己的结果
    server._REQ.audit_id = audit_a
    assert server.latest_verification()["verificationId"] == vid_a
    server._REQ.audit_id = audit_b
    assert server.latest_verification()["verificationId"] == vid_b
    server._REQ.audit_id = ""


def test_explicit_other_project_verification_id_rejected_in_package():
    _reset_server_state()
    _audit(BOM, "pkg-a.csv", "PRJ-PKG-A")
    vid_a = server.run_parameter_verification({"catalog": CATALOG})["verificationId"]

    _audit(BOM, "pkg-b.csv", "PRJ-PKG-B")
    # 打包链路会先跑预检；若旧证据被静默复用，这里就会把 A 的 ID 写进交付包
    # 原 BOM 的“2 个”数量写法预检为 BLOCKED，正式包按新政策被拒；改用内部审计包验证跨项目证据不泄漏
    data, manifest, _ = server.run_package_request({"mode": "internal", "verificationId": vid_a})
    assert vid_a not in str(manifest.get("files") or "")
    import io
    import json
    import zipfile
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        evidence = json.loads(zf.read(next(n for n in zf.namelist() if n.endswith("06_证据/verification.json"))).decode("utf-8"))
        status = json.loads(zf.read(next(n for n in zf.namelist() if n.endswith("00_交付说明/检查状态.json"))).decode("utf-8"))
    assert evidence.get("verificationId", "") == ""
    assert status["procurement"]["verificationId"] == ""
    assert vid_a not in json.dumps(status, ensure_ascii=False)


# ---------------------------------------------------------------------------
# D. bomText 与历史结果
# ---------------------------------------------------------------------------

def test_bom_text_matching_working_version_is_bound():
    _reset_server_state()
    entry = _audit(BOM, "bomtext-match.csv", "PRJ-TEXT")
    verified = server.run_parameter_verification({"catalog": CATALOG, "bomText": BOM})
    assert verified["workingVersionId"] == entry["workingVersion"]["versionId"]
    assert entry["lastVerificationId"] == verified["verificationId"]
    preflight = server.run_preflight_check({"bomText": BOM})
    assert _procurement_check(preflight)["details"].get("verificationId", "") == verified["verificationId"]


def test_bom_text_not_matching_working_version_is_not_current_evidence():
    _reset_server_state()
    entry = _audit(BOM, "bomtext-other.csv", "PRJ-TEXT-OTHER")
    old_text = (
        "位号,值,封装,数量\n"
        "R1,10k,0603,1\n"
    )
    verified = server.run_parameter_verification({"catalog": CATALOG, "bomText": old_text})
    # 独立文本核对：不绑定当前工作版本，也不覆盖会话当前证据
    assert "workingVersionId" not in verified or not verified["workingVersionId"]
    assert entry["lastVerificationId"] == ""
    preflight = server.run_preflight_check({"bomText": old_text})
    assert _procurement_check(preflight)["details"].get("verificationId", "") == ""
    # 旧文本的核对结果只作为独立证据，不能被当成当前版本的有效核对
    assert preflight.get("verificationId", "") == ""


def test_legacy_result_without_version_binding_not_used_for_session():
    _reset_server_state()
    entry = _audit(BOM, "legacy.csv", "PRJ-LEGACY")
    legacy = {
        "verificationId": "VF-LEGACY",
        "sourceBomHash": server._items_source_hash(entry["items"]),
    }
    server._VERIFY_RESULTS["VF-LEGACY"] = legacy
    entry["lastVerificationId"] = "VF-LEGACY"
    entry["verificationInvalidated"] = False
    preflight = server.run_preflight_check({})
    assert _procurement_check(preflight)["details"].get("verificationId", "") == ""
    assert preflight.get("verificationStaleIgnored") is True
    # 无会话的 CLI 兼容路径仍可用来源哈希判断（不改变既有行为）
    assert server._verify_matches_current(legacy, entry["items"], "") is True