"""v0.5.2 安全修复：部分选择、计划绑定源文件、撤销与冲突检测。"""
from __future__ import annotations

import json
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from easybom.cli import main as cli_main
from easybom.fixplan import (
    apply_fix_plan,
    build_fix_plan,
    fix_change_record,
    fixed_bom_csv,
    get_undo_status,
    undo_fix_items,
)
from easybom.io import load_bom
from easybom.model import BomItem
from easybom.rules import audit_items

ROOT = Path(__file__).resolve().parent.parent


def _fixture():
    items = [
        BomItem(designators=["R1"], comment="10k", footprint="0603", quantity=None,
                quantity_raw="2pcs", category=""),
        BomItem(designators=["C1"], comment="10uF", footprint="0805", quantity=1, category="电容"),
    ]
    plan = build_fix_plan(items, audit_items(items))
    return items, plan


def test_plan_change_ids_and_partial_selection():
    items, plan = _fixture()
    autos = [a for a in plan["actions"] if a["kind"] == "auto"]
    assert len(autos) >= 2
    assert all(a["changeId"].startswith("CH-") and a["risk"] == "low" for a in autos)
    first = autos[0]
    fixed = apply_fix_plan(items, plan, selected_ids=[first["changeId"]])
    # 只应用选中项；原对象仍不变
    assert items[0].quantity is None and items[0].category == ""
    applied_fields = {(a["field"]) for a in autos if a["changeId"] == first["changeId"]}
    if first["field"] == "quantity":
        assert fixed[0].quantity == 2 and fixed[0].category == ""
    else:
        assert fixed[0].category == "电阻" and fixed[0].quantity is None
    csv_text = fixed_bom_csv(items, plan, selected_ids=[first["changeId"]])
    rows = list(__import__("csv").DictReader(__import__("io").StringIO(csv_text.lstrip("\ufeff"))))
    r1 = next(r for r in rows if r["位号"] == "R1")
    if first["field"] == "quantity":
        assert r1["数量"] == "2" and r1["分类"] == ""
    else:
        assert r1["分类"] == "电阻" and r1["数量"] == ""


def test_change_record_v2_hashes_and_partial_metadata():
    items, plan = _fixture()
    auto_ids = [a["changeId"] for a in plan["actions"] if a["kind"] == "auto"]
    csv_text = fixed_bom_csv(items, plan, selected_ids=auto_ids[:1])
    record = fix_change_record(items, plan, source="demo.csv", selected_ids=auto_ids[:1], result_csv=csv_text)
    assert record["schema"] == 2 and record["schema_version"] == "2.0"
    assert record["transaction_id"].startswith("TX-")
    assert record["source_hash"].startswith("sha256:") and record["result_hash"].startswith("sha256:")
    assert record["source_hash"] != record["result_hash"]
    assert record["selectedCount"] == 1 and record["autoFixed"] == 1
    assert len(record["changes"]) == len(auto_ids)
    skipped = [c for c in record["changes"] if not c["selected"]]
    assert skipped and all(c["apply_status"] == "skipped" for c in skipped)
    selected = [c for c in record["changes"] if c["selected"]][0]
    assert selected["risk_level"] == "low" and selected["apply_status"] == "applied"


def test_undo_status_and_restore_no_conflict():
    items, plan = _fixture()
    record = fix_change_record(items, plan, source="demo.csv")
    assert get_undo_status("", "", "电阻") == "already_restored"
    assert get_undo_status("电阻", "", "电阻") == "can_restore"
    assert get_undo_status("电感", "", "电阻") == "conflict"
    csv_text = fixed_bom_csv(items, plan)
    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8", newline="") as f:
        f.write(csv_text); path = f.name
    fixed_items = load_bom(path)
    assert fixed_items[0].quantity == 2 and fixed_items[0].category == "电阻"
    result = undo_fix_items(fixed_items, record)
    assert result["restored"] == len(record["changes"])
    assert result["conflictCount"] == 0
    restored = result["items"][0]
    assert restored.category == "" and restored.quantity_raw == "2pcs"
    assert restored.quantity == 2.0  # "2pcs" 可被 parse_quantity 识别回 2；纯非法文本会恢复为 None
    # 重复执行撤销幂等
    again = undo_fix_items(result["items"], record)
    assert again["restored"] == 0 and again["alreadyRestored"] == len(record["changes"])
    assert again["conflictCount"] == 0


def test_undo_does_not_overwrite_manual_edit():
    items, plan = _fixture()
    record = fix_change_record(items, plan, source="demo.csv")
    fixed_items = apply_fix_plan(items, plan)
    # 工程师之后把数量从 2 手动改成 3
    fixed_items[0].quantity = 3
    fixed_items[0].quantity_raw = "3"
    result = undo_fix_items(fixed_items, record)
    assert result["restored"] == 1          # 分类仍可安全恢复
    assert result["conflictCount"] == 1     # 数量保留人工值
    r1 = result["items"][0]
    assert r1.quantity == 3 and r1.quantity_raw == "3"
    assert r1.category == ""
    conflict = result["conflicts"][0]
    assert conflict["field"] == "quantity" and conflict["current"] == "3"
    assert "人工修改" in conflict["reason"]


def test_cli_preview_plan_apply_select_and_undo(tmp_path):
    bom = tmp_path / "board.csv"
    # 用无法被 parse_quantity 解析、但能从文本里提取数字的数量写法触发自动修复
    bom.write_text(
        "位号,备注,值,封装,数量,制造商料号,供应商料号,分类\n"
        "R1,10k,10k,0603,2 个,MPN-R1,S1,电阻\n"
        "C1,100nF,100nF,0603,3 个,MPN-C1,S2,电容\n",
        encoding="utf-8-sig",
    )
    plan_path = tmp_path / "fix-plan.json"
    assert cli_main(["fix", str(bom), "--preview", "--plan", str(plan_path)]) == 0
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    autos = [a for a in plan["actions"] if a["kind"] == "auto"]
    assert autos and plan["sourceHash"]
    # 部分选择仅应用第一个自动项
    out = tmp_path / "fixed.csv"
    rec_path = tmp_path / "record.json"
    assert cli_main(["fix", str(bom), "--apply-plan", str(plan_path), "--select", autos[0]["changeId"],
                     "-o", str(out), "--record", str(rec_path)]) == 0
    record = json.loads(rec_path.read_text(encoding="utf-8"))
    assert record["schema_version"] == "2.0" and record["selectedCount"] == 1
    assert record["autoFixed"] == 1
    # 撤销：恢复后的数量回到原始不可解析文本
    restored = tmp_path / "restored.csv"
    assert cli_main(["undo", "--record", str(rec_path), "--input", str(out),
                     "-o", str(restored), "--json"]) == 0
    text = restored.read_text(encoding="utf-8-sig")
    assert "2 个" in text
    assert "3 个" in text
    # 源 BOM 改变后按旧计划应用应被拒绝
    bom.write_text(bom.read_text(encoding="utf-8-sig") + "R2,1k,1k,0603,1,MPN-R2,S3,电阻\n", encoding="utf-8-sig")
    assert cli_main(["fix", str(bom), "--apply-plan", str(plan_path), "-o", str(tmp_path / "x.csv")]) == 2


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


def test_server_fix_preview_apply_undo_conflict():
    from easybom import server
    server._SESSIONS.clear(); server._HISTORY.clear(); server._CURRENT.clear()
    httpd, base = server.serve_in_thread(port=0)
    try:
        text = (
            "位号,备注,值,封装,数量,制造商料号,供应商料号,分类\n"
            "R1,10k,10k,0603,2pcs,MPN-R1,S1,\n"
            "C1,100nF,100nF,0603,1,MPN-C1,S2,电容\n"
        )
        # 2pcs 在 CSV 中可能已可解析；直接用 BomItem 更可控的 fixtures 通过 audit API 不行，
        # 因此这里用问题板验证接口形状，并直接检查 plan 的 changeId 选择路径。
        status, payload = _post_json(base + "/api/audit", {"bomText": text, "name": "b.csv", "mode": "offline"})
        assert status == 200
        status, preview = _post_json(base + "/api/fix/preview", {})
        assert status == 200 and preview["plan"]["actions"]
        autos = [a for a in preview["plan"]["actions"] if a["kind"] == "auto" and a.get("changeId")]
        # 构造一个会触发自动修复的 BOM（数量为带单位文本）
        text2 = (
            "位号,备注,值,封装,数量,制造商料号,供应商料号,分类\n"
            "R1,10k,10k,0603,2 个,MPN-R1,S1,电阻\n"
            "C1,100nF,100nF,0603,3 个,MPN-C1,S2,电容\n"
        )
        status, payload = _post_json(base + "/api/audit", {"bomText": text2, "name": "b2.csv", "mode": "offline"})
        assert status == 200
        status, preview = _post_json(base + "/api/fix/preview", {})
        autos = [a for a in preview["plan"]["actions"] if a["kind"] == "auto" and a.get("changeId")]
        assert len(autos) >= 2
        cid = autos[0]["changeId"]
        status, applied = _post_json(base + "/api/fix/apply", {"changeIds": [cid]})
        assert status == 200 and applied["applied"] == 1 and applied["record"]["schema_version"] == "2.0"
        assert cid in applied["csv"] or "\ufeff" in applied["csv"]
        with urllib.request.urlopen(base + "/api/fix/history", timeout=10) as resp:
            history = json.loads(resp.read().decode("utf-8"))
        assert history["lastFix"]["transaction_id"] == applied["transactionId"]
        assert history["items"][-1]["action"] == "apply"
        status, preview_undo = _post_json(base + "/api/fix/undo-preview", {"bomText": applied["csv"]})
        assert status == 200 and preview_undo["total"] == applied["record"]["selectedCount"] == 1
        status, undone = _post_json(base + "/api/fix/undo", {"bomText": applied["csv"]})
        assert status == 200 and undone["restored"] == 1 and undone["csv"]
        with urllib.request.urlopen(base + "/api/fix-plan", timeout=10) as resp:
            assert resp.status == 200
    finally:
        httpd.shutdown(); httpd.server_close()


def test_page_contains_fix_selection_and_undo_controls():
    from easybom.server_page import PAGE_HTML
    assert 'id="pickUndo"' in PAGE_HTML and 'id="undoFile"' in PAGE_HTML
    assert "fixSelected" in PAGE_HTML and "/api/fix/apply" in PAGE_HTML
    assert "/api/fix/undo-preview" in PAGE_HTML and "/api/fix/undo" in PAGE_HTML