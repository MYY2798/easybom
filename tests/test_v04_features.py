"""v0.4 新增能力回归：规则包、修复计划、整机 BOM、门禁/webhook、规则问答。"""
from __future__ import annotations

import csv
import io
import json
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import threading

import pytest

from easybom.ask import local_answer
from easybom.fixplan import apply_fix_plan, build_fix_plan, fix_change_record, fixed_bom_csv
from easybom.gate import evaluate_gate, gate_markdown
from easybom.io import load_bom
from easybom.model import BomItem
from easybom.notify import build_payload, post_webhook
from easybom.product import build_product_bom, load_manifest, product_csv
from easybom.rulepack import RulePackError, audit_with_pack, describe_pack, load_rule_pack
from easybom.rules import AuditIssue, audit_items

REPO = Path(__file__).resolve().parents[1]


def test_builtin_rule_pack_flags_chip_mpn_and_keeps_default_rules():
    items = [
        BomItem(designators=["U1"], comment="STM32F103", footprint="LQFP48", quantity=1, category="芯片"),
        BomItem(designators=["R1"], comment="10k", footprint="0603", quantity=1, category="电阻"),
    ]
    base = audit_items(items)
    packed = audit_items(items, rule_pack="strict")
    # 默认 25 条不因规则包改变；严格包追加 pack:* 规则
    assert len(packed) > len(base)
    pack_issues = [i for i in packed if i.rule.startswith("pack:strict:")]
    assert any("U1" in i.designators and "芯片" in i.rule for i in pack_issues)
    info = describe_pack("strict")
    assert info["name"] == "strict" and info["label"] and len(info["rules"]) >= 5


def test_custom_rule_pack_json(tmp_path):
    pack_file = tmp_path / "team.json"
    pack_file.write_text(json.dumps({
        "name": "team",
        "label": "课题组规范",
        "rules": [
            {"id": "no_old_mpn", "title": "禁用旧料号前缀", "level": "Error",
             "forbid_field": "mpn", "forbid_regex": "^OLD-", "message": "{designator} 用了旧料号 {mpn}"},
            {"id": "connector_mpn", "title": "连接器需料号", "level": "Warning",
             "category": ["连接器"], "require": ["mpn"]},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    pack = load_rule_pack(str(pack_file))
    assert pack["name"] == "team" and len(pack["rules"]) == 2
    items = [
        BomItem(designators=["U1"], mpn="OLD-123", category="芯片", quantity=1),
        BomItem(designators=["J1"], category="连接器", quantity=1),
    ]
    issues = audit_with_pack(items, str(pack_file))
    assert {i.level for i in issues} == {"Error", "Warning"}
    assert any("旧料号" in i.message for i in issues)
    assert any(i.rule == "pack:team:连接器需料号" for i in issues)
    with pytest.raises(RulePackError):
        load_rule_pack(str(tmp_path / "missing.json"))
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"name": "bad", "rules": [{"id": "x", "level": "Fatal"}]}), encoding="utf-8")
    with pytest.raises(RulePackError):
        load_rule_pack(str(bad))


def test_fix_plan_auto_fixes_quantity_and_category_and_exports_bom():
    items = [
        BomItem(designators=["R1"], comment="10k", footprint="0603", quantity=None,
                quantity_raw="2pcs", category=""),
        BomItem(designators=["C1"], comment="10uF", footprint="0805", quantity=1, category="电容"),
    ]
    issues = audit_items(items)
    plan = build_fix_plan(items, issues)
    assert plan["autoFixable"] >= 2
    auto_fields = {(a["designator"], a["field"], a["to"]) for a in plan["actions"] if a["kind"] == "auto"}
    assert ("R1", "quantity", "2") in auto_fields
    assert ("R1", "category", "电阻") in auto_fields
    fixed = apply_fix_plan(items, plan)
    assert fixed[0].quantity == 2 and fixed[0].category == "电阻"
    # 原对象不被修改
    assert items[0].quantity is None and items[0].category == ""
    text = fixed_bom_csv(items, plan)
    rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    r1 = next(r for r in rows if r["位号"] == "R1")
    assert r1["数量"] == "2" and r1["分类"] == "电阻"
    record = fix_change_record(items, plan, source="demo.csv")
    assert record["source"] == "demo.csv" and record["autoFixed"] == plan["autoFixable"]
    assert any(f["designator"] == "R1" and f["field"] == "quantity"
               and f["before"] == "2pcs" and f["after"] == "2" for f in record["autoFixes"])
    assert "原 BOM" in record["note"] and "恢复" in record["note"]


def test_product_bom_merges_boards_extras_and_variants(tmp_path):
    manifest_file = tmp_path / "product.json"
    manifest_file.write_text(json.dumps({
        "name": "测试整机",
        "boards": [
            {"id": "main", "name": "主控板", "bom": str(REPO / "cases" / "clean_minimal_board.csv"), "quantity": 1,
             "variants": ["standard"]},
            {"id": "sensor", "name": "传感器板", "bom": str(REPO / "cases" / "clean_minimal_board.csv"), "quantity": 2,
             "variants": ["standard", "lite"]},
        ],
        "extras": [
            {"name": "M3×8 螺丝", "category": "结构件", "quantity": 4, "unit_price": 0.1},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    manifest = load_manifest(manifest_file)
    result = build_product_bom(manifest, variant="standard")
    assert result["boards"] == 2
    rows = result["rows"]
    assert any(r.category == "结构件" and r.quantity == 4 for r in rows)
    # 同一料在两块板出现时归并数量（主控板 1 + 传感器板 x2）
    boards_rows = [r for r in rows if r.category != "结构件"]
    assert boards_rows and all(r.quantity >= 3 for r in boards_rows)
    csv_text = product_csv(result)
    assert "M3×8 螺丝" in csv_text and "主控板:" in csv_text
    # 只属于 standard 的主控板在 lite 配置下被跳过
    lite = build_product_bom(manifest, variant="lite")
    assert lite["boards"] == 1 and lite["skippedVariant"] == 1


def test_gate_threshold_ignore_and_markdown():
    issues = [
        AuditIssue(level="Error", rule="duplicate_designator", designators=["R1"], message="重复", suggestion="改名"),
        AuditIssue(level="Warning", rule="missing_footprint", designators=["R2"], message="缺封装", suggestion="补封装"),
    ]
    strict = evaluate_gate(issues, "error")
    assert strict["passed"] is False and strict["blocking"] == 1
    ignored = evaluate_gate(issues, "error", ["duplicate_designator"])
    assert ignored["passed"] is True and ignored["waived"] == 1
    assert evaluate_gate(issues, "none")["passed"] is True
    assert evaluate_gate(issues, "warning")["blocking"] == 2
    md = gate_markdown("demo.csv", issues, strict)
    assert "未通过" in md and "duplicate_designator" not in md and "位号重复" in md


def test_webhook_payload_and_post_local_server():
    assert build_payload("https://open.feishu.cn/x", "t", "m")["msg_type"] == "text"
    assert build_payload("https://oapi.dingtalk.com/robot/send", "t", "m")["msgtype"] == "markdown"
    assert build_payload("https://qyapi.weixin.qq.com/cgi-bin/webhook/send", "t", "m")["msgtype"] == "markdown"
    received = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            received["body"] = json.loads(self.rfile.read(length).decode("utf-8"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/hook"
        out = post_webhook(url, "标题", "正文", meta={"passed": True})
        assert out["ok"] is True and received["body"]["title"] == "标题"
    finally:
        srv.shutdown()
        srv.server_close()


def test_ask_local_answers_designator_counts_and_order():
    items = load_bom(REPO / "cases" / "problem_board.csv")
    issues = audit_items(items)
    ans = local_answer("R1 为什么报错？", items, issues, None)
    assert "R1" in ans["answer"] and ("Error" in ans["answer"] or "Warning" in ans["answer"])
    ans2 = local_answer("有哪些 Error？", items, issues, None)
    assert "Error" in ans2["answer"] and "重复" in ans2["answer"]
    ans3 = local_answer("怎么改？", items, issues, None)
    assert "优先" in ans3["answer"] or "建议" in ans3["answer"]
    order = {"boards": 1, "uniqueParts": 2, "placementsPerBoard": 4, "totalPlacements": 4,
             "estimatedTotal": 3.5,
             "rows": [{"designators": "R1", "comment": "10k", "value": "10k", "unitQty": 2,
                       "needQty": 2, "price": 0.01, "buyQty": 100, "subtotal": 1.0}]}
    ans4 = local_answer("这套要多少钱？", items, issues, order)
    assert "3.50" in ans4["answer"] and "R1" in ans4["answer"]


@pytest.fixture(autouse=True)
def _reset_server_state():
    from easybom import server as server_mod

    server_mod._SESSIONS.clear()
    server_mod._HISTORY.clear()
    server_mod._CURRENT["key"] = ""
    server_mod._ORDER_URL = ""
    yield


def test_server_rule_pack_fix_export_and_ask_endpoints():
    from easybom.server import serve_in_thread

    httpd, base = serve_in_thread(port=0)
    try:
        csv_text = (
            "位号,备注,封装,数量,制造商料号,分类\n"
            "U1,STM32F103C8T6,LQFP48,1,,芯片\n"
            "R1,10k,0603,2 个,,\n"
        )
        req = urllib.request.Request(base + "/api/audit",
                                     data=json.dumps({"bomText": csv_text, "name": "new.csv", "rulePack": "strict"}).encode(),
                                     headers={"Content-Type": "application/json"})
        payload = json.loads(urllib.request.urlopen(req, timeout=15).read())
        assert payload["rulePack"]["name"] == "strict"
        assert any(i["rule"].startswith("pack:strict:") for i in payload["issues"])
        assert payload["fix"]["autoFixable"] >= 1

        with urllib.request.urlopen(base + "/api/export/fixed.csv", timeout=10) as resp:
            fixed = list(csv.DictReader(io.StringIO(resp.read().decode("utf-8-sig"))))
        assert next(r for r in fixed if r["位号"] == "R1")["数量"] == "2"
        with urllib.request.urlopen(base + "/api/export/fix-record.json", timeout=10) as resp:
            record = json.loads(resp.read().decode("utf-8"))
        assert record["autoFixed"] >= 1
        assert any(f["designator"] == "R1" and f["field"] == "quantity" for f in record["autoFixes"])

        ask_req = urllib.request.Request(base + "/api/ask",
                                         data=json.dumps({"question": "U1 有什么问题？"}).encode(),
                                         headers={"Content-Type": "application/json"})
        answer = json.loads(urllib.request.urlopen(ask_req, timeout=10).read())
        assert "U1" in answer["answer"] and answer["engine"] == "rules"

        # 页面导入自定义规则包（直接传 JSON 对象），立即按原 BOM 重算
        import_req = urllib.request.Request(base + "/api/rule-pack",
                                            data=json.dumps({"pack": {"name": "team", "label": "团队包", "rules": [
                                                {"id": "need_mpn", "title": "必须有制造商料号", "level": "Warning",
                                                 "require": ["mpn"]}]}}).encode(),
                                            headers={"Content-Type": "application/json"})
        imported = json.loads(urllib.request.urlopen(import_req, timeout=15).read())
        assert imported["rulePack"]["name"] == "team"
        assert any(i["rule"].startswith("pack:team:") for i in imported["issues"])

        # 切回默认规则包
        off_req = urllib.request.Request(base + "/api/rule-pack",
                                         data=json.dumps({"name": ""}).encode(),
                                         headers={"Content-Type": "application/json"})
        off = json.loads(urllib.request.urlopen(off_req, timeout=15).read())
        assert off["rulePack"]["name"] == "" and not any(i["rule"].startswith("pack:") for i in off["issues"])
        with urllib.request.urlopen(base + "/", timeout=10) as resp:
            page = resp.read().decode("utf-8")
        assert 'id="askInput"' in page and 'id="expFixed"' in page and 'id="expFixRecord"' in page and 'id="rulePack"' in page and 'id="writeEda"' in page and 'id="importPack"' in page
    finally:
        httpd.shutdown()
        httpd.server_close()

def test_page_script_has_valid_javascript(tmp_path):
    """页面脚本是 Python 字符串拼出来的，用 node --check 防住裸换行等语法错误。"""
    import shutil
    import subprocess
    from easybom.server_page import PAGE_HTML
    node = shutil.which("node")
    if not node:
        pytest.skip("node 未安装，跳过 JS 语法静态检查")
    start = PAGE_HTML.index("<script>") + len("<script>")
    end = PAGE_HTML.rindex("</script>")
    js_file = tmp_path / "page.js"
    js_file.write_text(PAGE_HTML[start:end], encoding="utf-8")
    proc = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, proc.stderr[-800:]

