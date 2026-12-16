"""本地审计服务的回归测试：健康检查、页面、按文本/按文件审计、错误分支。

服务只监听 127.0.0.1，端口由系统分配；`tests/conftest.py` 会清空模型配置，
因此这里不会真的调用 DeepSeek。
"""

from __future__ import annotations

import csv
import io
import json
import socket
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from easybom import __version__
from easybom.server import serve_in_thread

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _reset_server_state():
    """会话与历史是模块级全局：每个用例前清空，避免上一个用例的审计结果串进来。"""
    from easybom import server as server_mod

    server_mod._SESSIONS.clear()
    server_mod._HISTORY.clear()
    server_mod._CURRENT["key"] = ""
    server_mod._ORDER_URL = ""
    yield


@pytest.fixture()
def base_url():
    httpd, url = serve_in_thread(port=0)
    try:
        yield url
    finally:
        httpd.shutdown()
        httpd.server_close()


def _post(url: str, body: bytes, content_type: str = "application/json"):
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": content_type})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_health_reports_version(base_url):
    with urllib.request.urlopen(base_url + "/api/health", timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    assert resp.status == 200
    assert data["ok"] is True
    assert data["version"] == __version__
    assert "离线" in data["ruleset"]


def test_page_is_served(base_url):
    with urllib.request.urlopen(base_url + "/", timeout=10) as resp:
        html = resp.read().decode("utf-8")
    assert resp.status == 200
    # 页面标题、统计卡与导出按钮必须都在，否则前端拿不到东西可点
    for needle in ("EasyBOM 审计台", "问题清单", "导出 CSV", "导出 Markdown"):
        assert needle in html
    assert "__VERSION__" not in html and "__RULESET__" not in html


def test_audit_text_returns_counts_and_issues(base_url):
    csv_text = (REPO / "cases" / "problem_board.csv").read_text(encoding="utf-8-sig")
    status, data = _post(base_url + "/api/audit",
                         json.dumps({"bomText": csv_text, "name": "problem_board.csv"}).encode("utf-8"))
    assert status == 200
    assert data["counts"]["items"] > 0
    # 问题板本来就埋了 Error，审计结果必须报出来
    assert data["counts"]["Error"] >= 1
    assert data["issues"] and {"level", "rule", "ruleTitle", "designators"} <= set(data["issues"][0])
    # 未勾选 AI 时不应带模型输出，避免误以为已经联网复核过
    assert data["ai"]["available"] is False


def test_audit_file_accepts_raw_bytes(base_url):
    payload = (REPO / "cases" / "problem_board.csv").read_bytes()
    status, data = _post(base_url + "/api/audit-file?name=problem_board.csv", payload,
                         content_type="text/csv")
    assert status == 200
    assert data["source"] == "problem_board.csv"
    assert data["counts"]["items"] > 0


def test_empty_body_is_rejected(base_url):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post(base_url + "/api/audit", json.dumps({"bomText": "  "}).encode("utf-8"))
    assert exc.value.code == 400


def test_unknown_path_returns_404(base_url):
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(base_url + "/api/nope", timeout=10)
    assert exc.value.code == 404


# ---- 三档模式、会话中转、下单导出 ----

def _audit_problem(base_url, mode: str = "offline"):
    csv_text = (REPO / "cases" / "problem_board.csv").read_text(encoding="utf-8-sig")
    return _post(base_url + "/api/audit",
                 json.dumps({"bomText": csv_text, "name": "problem_board.csv",
                             "mode": mode}).encode("utf-8"))


def test_health_lists_three_modes(base_url):
    with urllib.request.urlopen(base_url + "/api/health", timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    assert data["modes"] == ["offline", "paste", "api"]


def test_paste_mode_returns_prompt_without_calling_model(base_url):
    _, data = _audit_problem(base_url, "paste")
    ai = data["ai"]
    assert ai["mode"] == "paste"
    # 粘贴模式只生成提示词，本机不该产生调用；available 保持 False 表示没有拿到结论
    assert ai["available"] is False
    assert "位号" in ai["prompt"] and "人工确认" in ai["prompt"]
    assert ai["cost"]["yuan"] == 0


def test_api_mode_falls_back_when_no_key(base_url):
    # conftest 清空了模型配置，联网模式必须诚实回退，而不是假装有结论
    _, data = _audit_problem(base_url, "api")
    ai = data["ai"]
    assert ai["mode"] == "api"
    assert ai["available"] is False
    assert ai["rows"] == []


def test_unknown_mode_falls_back_to_offline(base_url):
    csv_text = (REPO / "cases" / "problem_board.csv").read_text(encoding="utf-8-sig")
    _, data = _post(base_url + "/api/audit",
                    json.dumps({"bomText": csv_text, "name": "x.csv",
                                "mode": "whatever"}).encode("utf-8"))
    assert data["ai"]["mode"] == "offline"


def test_latest_returns_last_audit(base_url):
    _audit_problem(base_url)
    with urllib.request.urlopen(base_url + "/api/latest", timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    assert data["source"] == "problem_board.csv"
    assert data["counts"]["items"] > 0


def test_parse_pasted_reply_builds_ai_rows(base_url):
    _audit_problem(base_url, "paste")
    reply = "\n".join([
        "结论概览：明确错误 1 条，风险疑点 0 条，信息不足 0 条",
        "",
        "| 位号 | 类别 | 检查项 | 发现 | 证据 | 风险 | 建议动作 | 人工确认 |",
        "|---|---|---|---|---|---|---|---|",
        "| R3 | 明确错误 | 位号重复 | 同一位号两个阻值 | 10Ω / 1kΩ | 贴错料 | 改其中一处位号 | 需工程师核对 |",
    ])
    _, data = _post(base_url + "/api/parse", json.dumps({"text": reply}).encode("utf-8"))
    assert data["ai"]["available"] is True
    assert data["ai"]["cost"]["yuan"] == 0
    assert data["ai"]["rows"][0]["designator"] == "R3"
    assert data["ai"]["rows"][0]["action"] == "改其中一处位号"


def test_parse_rejects_text_without_table(base_url):
    _audit_problem(base_url)
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post(base_url + "/api/parse", json.dumps({"text": "模型只说了句没问题"}).encode("utf-8"))
    assert exc.value.code == 400


def test_order_url_roundtrip_and_bom_export(base_url):
    _audit_problem(base_url)
    _post(base_url + "/api/order-url", json.dumps({"url": "https://example.invalid/order"}).encode("utf-8"))
    with urllib.request.urlopen(base_url + "/api/order-url", timeout=10) as resp:
        assert json.loads(resp.read().decode("utf-8"))["url"] == "https://example.invalid/order"

    with urllib.request.urlopen(base_url + "/api/export/bom.csv", timeout=10) as resp:
        csv_text = resp.read().decode("utf-8-sig")
    header = csv_text.splitlines()[0]
    assert header.startswith("Comment,Designator,Footprint,Quantity")
    assert len(csv_text.splitlines()) > 1


def test_order_plan_defaults_to_one_set_merges_same_part_and_drops_dnp(base_url):
    csv_text = (
        "位号,值,封装,数量,制造商,料号,供应商料号\n"
        "R1,10k,0603,1,UNI,RC0603,C25804\n"
        "R2,10k,0603,1,UNI,RC0603,C25804\n"
        "R3,1k,0603,2,UNI,RC0603-1K,C21190\n"
        "R4(NC),10k,0603,1,UNI,RC0603,C25804\n"
    )
    _, data = _post(base_url + "/api/audit",
                    json.dumps({"bomText": csv_text, "name": "demo.csv"}).encode("utf-8"))
    order = data["order"]
    assert order["boards"] == 1
    assert order["uniqueParts"] == 2 and order["skippedDnp"] == 1
    assert order["placementsPerBoard"] == 4 and order["totalPlacements"] == 4
    r10k = next(r for r in order["rows"] if r["supplier_pn"] == "C25804")
    assert r10k["designators"] == "R1 R2" and r10k["unitQty"] == 2 and r10k["needQty"] == 2
    assert "R4" not in r10k["designators"]

    # 打样套数只放大需求数量，不改变单套用量
    with urllib.request.urlopen(base_url + "/api/order-plan?boards=2", timeout=10) as resp:
        plan2 = json.loads(resp.read().decode("utf-8"))
    assert plan2["boards"] == 2 and plan2["totalPlacements"] == 8
    row2 = next(r for r in plan2["rows"] if r["supplier_pn"] == "C25804")
    assert row2["unitQty"] == 2 and row2["needQty"] == 4

    # 默认导出 1 套：同料合并、DNP 不进下单 BOM；boards=2 时数量翻倍
    with urllib.request.urlopen(base_url + "/api/export/bom.csv", timeout=10) as resp:
        one = list(csv.DictReader(io.StringIO(resp.read().decode("utf-8-sig"))))
    assert len(one) == 2
    assert any(r["Supplier Part"] == "C25804" and r["Designator"] == "R1 R2"
               and r["Quantity"] == "2" for r in one)
    assert not any("R4" in (r["Designator"] or "") for r in one)
    with urllib.request.urlopen(base_url + "/api/export/bom.csv?boards=2", timeout=10) as resp:
        two = list(csv.DictReader(io.StringIO(resp.read().decode("utf-8-sig"))))
    assert next(r for r in two if r["Supplier Part"] == "C25804")["Quantity"] == "4"
    assert next(r for r in two if r["Supplier Part"] == "C21190")["Quantity"] == "4"


def test_order_plan_uses_lcsc_quotes_and_drops_zero_quantity():
    """有立创报价时，下单清单带参考单价/起订量并算预估小计；数量 0 的行不进下单清单。"""
    from easybom.model import BomItem
    from easybom.server import order_plan

    items = [
        BomItem(designators=["R1"], comment="10k", footprint="0603", quantity=2, supplier_pn="C25804"),
        BomItem(designators=["C1"], comment="10uF", footprint="0805", quantity=0, supplier_pn="C19702"),
    ]
    quotes = {"C25804": {"price": 0.01, "moq": 100, "stock": 5000}}
    plan = order_plan(items, "demo.csv", 1, quotes)
    assert plan["uniqueParts"] == 1 and plan["skippedZero"] == 1
    assert plan["quotedParts"] == 1 and plan["estimatedTotal"] == 1.0
    row = plan["rows"][0]
    assert row["price"] == 0.01 and row["moq"] == 100 and row["buyQty"] == 100 and row["subtotal"] == 1.0
    # 2 套时需求 4 个仍受起订量 100 约束，参考小计不变
    plan2 = order_plan(items, "demo.csv", 2, quotes)
    assert plan2["rows"][0]["needQty"] == 4 and plan2["rows"][0]["buyQty"] == 100
    # 没有报价时价格字段留空，不编造价格
    bare = order_plan(items, "demo.csv", 1, {})
    assert bare["quotedParts"] == 0 and bare["estimatedTotal"] is None
    assert bare["rows"][0]["price"] is None and bare["rows"][0]["subtotal"] is None


def test_rerun_mode_switches_without_reparsing(base_url):
    _audit_problem(base_url, "offline")
    _, data = _post(base_url + "/api/mode", json.dumps({"mode": "paste"}).encode("utf-8"))
    assert data["ai"]["mode"] == "paste" and data["ai"]["prompt"]
    # 规则结论不该被模式切换改动
    _, again = _post(base_url + "/api/mode", json.dumps({"mode": "offline"}).encode("utf-8"))
    assert again["counts"] == data["counts"]


def test_audit_accepts_chunked_body(base_url):
    """EDA 扩展里的 fetch 上报大 BOM 时可能不带 Content-Length，走 chunked。

    之前只认 Content-Length，这种情况会读成空 body 直接 400，表现成「审计失败：请求体为空」。
    """
    csv_text = (REPO / "cases" / "problem_board.csv").read_text(encoding="utf-8-sig")
    payload = json.dumps({"bomText": csv_text, "name": "chunked.csv",
                          "mode": "offline"}).encode("utf-8")
    host, port = base_url.replace("http://", "").split(":")
    head = (
        f"POST /api/audit HTTP/1.1\r\nHost: {host}\r\n"
        "Content-Type: application/json\r\n"
        "Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
    ).encode("ascii")
    body = b"".join([f"{len(payload):x}\r\n".encode("ascii"), payload, b"\r\n0\r\n\r\n"])

    with socket.create_connection((host, int(port)), timeout=10) as sock:
        sock.sendall(head + body)
        raw = bytearray()
        while True:
            piece = sock.recv(65536)
            if not piece:
                break
            raw.extend(piece)

    text = bytes(raw).decode("utf-8", "replace")
    assert text.startswith("HTTP/1.") and " 200 " in text.splitlines()[0]
    assert '"items"' in text

def test_save_writes_into_download_dir(base_url, tmp_path, monkeypatch):
    """EDA 的 iframe 里 a.download 只会留下 .tmp，所以导出改由本机服务写盘。"""
    monkeypatch.setenv("EASYBOM_DOWNLOAD_DIR", str(tmp_path))
    status, data = _post(base_url + "/api/save",
                         json.dumps({"name": "easybom-issues.csv",
                                     "text": "a,b\r\n1,2\r\n"}).encode("utf-8"))
    assert status == 200
    saved = tmp_path / "easybom-issues.csv"
    assert saved.read_bytes() == "a,b\r\n1,2\r\n".encode("utf-8")
    assert data["path"].endswith("easybom-issues.csv")

    # 同名再导一次不覆盖上一次的结果
    _post(base_url + "/api/save", json.dumps({"name": "easybom-issues.csv", "text": "x"}).encode("utf-8"))
    assert (tmp_path / "easybom-issues-2.csv").read_text(encoding="utf-8") == "x"


def test_save_rejects_path_tricks(base_url, tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_DOWNLOAD_DIR", str(tmp_path))
    _post(base_url + "/api/save",
          json.dumps({"name": "..\\..\\evil.exe", "text": "x"}).encode("utf-8"))
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["evil.exe.txt"]  # 只取文件名，且不认识的类型补成 .txt



def _cors_probe(base_url: str, origin: str):
    req = urllib.request.Request(base_url + "/api/health", headers={"Origin": origin})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.headers.get("Access-Control-Allow-Origin")


def test_cors_only_allows_eda_and_local(base_url):
    """本机服务能被 EDA 读，但不能被随便一个网页读走 BOM。"""
    assert _cors_probe(base_url, "https://client") == "https://client"
    assert _cors_probe(base_url, "http://127.0.0.1:8787") == "http://127.0.0.1:8787"
    assert _cors_probe(base_url, "https://evil.example") is None


# ---------- 本轮新增：配置文件 / 规则开关 / 报告导出 / 改版对比 / 端口回退 ----------

BOM_CSV = (REPO / "cases" / "problem_board.csv").read_text(encoding="utf-8-sig")


def _audit(base_url: str, name: str = "改版测试板.csv"):
    status, data = _post(base_url + "/api/audit",
                         json.dumps({"bomText": BOM_CSV, "name": name, "mode": "offline"}).encode("utf-8"))
    assert status == 200 and data["counts"]["items"] > 0
    return data


def _get(url: str):
    with urllib.request.urlopen(url, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_config_hides_plain_key(base_url, tmp_path, monkeypatch):
    """页面拿到的配置里绝不能出现 Key 明文，只能有掩码。"""
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("EASYBOM_AI_API_KEY", raising=False)
    status, data = _get(base_url + "/api/config")
    assert status == 200 and data["ai"]["has_key"] is False

    status, data = _post(base_url + "/api/config",
                         json.dumps({"ai": {"provider": "deepseek", "model": "deepseek-chat",
                                            "base_url": "https://api.deepseek.com/v1",
                                            "api_key": "sk-test-1234567890abcd"}}).encode("utf-8"))
    assert status == 200
    assert data["ai"]["has_key"] is True
    assert "1234567890abcd" not in json.dumps(data)
    assert data["ai"]["masked"].startswith("sk-t")
    assert (tmp_path / "config.json").exists()

    # 再保存一次空 Key：不能把已存的 Key 抹掉
    _post(base_url + "/api/config", json.dumps({"ai": {"provider": "deepseek", "api_key": ""}}).encode("utf-8"))
    _, again = _get(base_url + "/api/config")
    assert again["ai"]["has_key"] is True


def test_rules_toggle_reruns_and_filters_issues(base_url, tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path))
    before = _audit(base_url)
    status, catalog = _get(base_url + "/api/rules")
    assert status == 200 and len(catalog["rules"]) >= 20
    assert all({"id", "title", "level", "disabled"} <= set(r) for r in catalog["rules"])

    # 找一条本次真的命中的规则关掉，重算后它的问题必须消失
    hit = before["issues"][0]["rule"]
    status, data = _post(base_url + "/api/rules", json.dumps({"disabled": [hit]}).encode("utf-8"))
    assert status == 200
    after = data["audit"]
    assert all(it["rule"] != hit for it in after["issues"])
    assert after["counts"]["items"] == before["counts"]["items"]

    # 关掉全部规则 → 零问题，但不能把物料也吃掉
    all_ids = [r["id"] for r in catalog["rules"]]
    _, data = _post(base_url + "/api/rules", json.dumps({"disabled": all_ids}).encode("utf-8"))
    assert data["audit"]["counts"]["Error"] == 0 and data["audit"]["counts"]["Info"] == 0

    # 恢复：问题回来
    _, data = _post(base_url + "/api/rules", json.dumps({"disabled": []}).encode("utf-8"))
    assert data["audit"]["counts"]["items"] == before["counts"]["items"]


def test_report_export_html_and_docx(base_url, tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("EASYBOM_DOWNLOAD_DIR", str(tmp_path))
    _audit(base_url)
    for fmt, suffix in (("html", ".html"), ("docx", ".docx")):
        status, data = _post(base_url + "/api/report", json.dumps({"format": fmt}).encode("utf-8"))
        assert status == 200
        path = Path(data["path"])
        assert path.exists() and path.suffix == suffix and path.stat().st_size > 0
    html = next(tmp_path.glob("*.html")).read_text(encoding="utf-8")
    assert "EasyBOM" in html
    # 导出报告不重新调模型：跳过 AI 段，避免再花一次钱
    assert "未调用" in html or "跳过" in html


def test_report_requires_audit(base_url, tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path))
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post(base_url + "/api/report", json.dumps({"format": "html"}).encode("utf-8"))
    assert exc.value.code == 400


def test_diff_needs_two_audits(base_url, tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path))
    _audit(base_url)
    with pytest.raises(urllib.error.HTTPError) as exc:
        _get(base_url + "/api/diff")
    assert exc.value.code == 400
    assert "两次" in exc.value.read().decode("utf-8")


def test_diff_reports_added_removed_changed(base_url, tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path))
    _audit(base_url)
    lines = BOM_CSV.strip().splitlines()
    head, rows = lines[0], lines[1:]
    edited = "\n".join([head] + rows[1:] + ["R9999,10k,1%,0402,UNI-ROYAL,RC0402FR-0710KL,1"])  # 删一行加一行
    status, data = _post(base_url + "/api/audit",
                         json.dumps({"bomText": edited, "name": "改版测试板.csv", "mode": "offline"}).encode("utf-8"))
    assert status == 200
    status, diff = _get(base_url + "/api/diff")
    assert status == 200
    assert diff["before"]["rows"] and diff["after"]["rows"]
    assert diff["removed"] and diff["added"]
    assert "riskCounts" in diff and sum(diff["riskCounts"].values()) == len(diff["risks"])


def test_bind_server_falls_back_when_port_busy():
    """8787 被别的程序占了要自动换端口，不然用户只看到「连不上」。"""
    from easybom import server as server_mod

    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen(1)
    port = busy.getsockname()[1]
    try:
        httpd = server_mod.bind_server(port=port)
        assert httpd.server_address[1] != port            # 换到了后面的端口
        assert httpd.server_address[1] in range(port + 1, port + 5)
        httpd.server_close()
    finally:
        busy.close()


# ---------- 审计台里的供应链校验开关（立创商城实时查询，免 Key） ----------

DEMO_CSV = (REPO / "cases" / "demo_all_v2.csv").read_text(encoding="utf-8-sig")


def _fake_lcsc(monkeypatch):
    """假的立创接口：除 C999 查无此料外都能搜到，替代料数统一给 5。"""
    from easybom import lcsc

    calls = []

    def fake(url, payload, referer, timeout=10.0, retries=2, backoff=0.7, **kwargs):
        if url == lcsc.SEARCH_URL:
            code = str(payload["keyword"]).upper()
            calls.append(code)
            records = [] if code == "C999" else [{
                "productVO": {
                    "productCode": code,
                    "productId": 1,
                    "productModel": "M-" + code,
                    "encapsulationModel": "0603",
                    "stockNumber": 5000,
                    "productCycle": "normal",
                    "minBuyNumber": 1,
                    "productPriceList": [
                        {"startPurchasedNumber": 1, "endPurchasedNumber": 9, "productPrice": 0.01}
                    ],
                    "rohsLabal": "",
                    "isMarkAutoOffShelves": None,
                    "deliveryTimeWayDays": 1,
                },
                "rohsLabal": "RoHS",
            }]
            return {"code": 200, "ok": True,
                    "result": {"totalCount": len(records),
                               "searchResult": {"productRecordList": records}}}
        return {"code": 200, "ok": True,
                "result": [{"productCode": c, "subNum": 5 if str(c).upper() != "C999" else 0}
                           for c in payload["productCodes"]]}

    monkeypatch.setattr(lcsc, "_post_json", fake)
    return calls


def test_page_exposes_supply_toggle_off_by_default(base_url):
    with urllib.request.urlopen(base_url + "/", timeout=10) as resp:
        html = resp.read().decode("utf-8")
    # 供应链开关默认不勾（离线、不联网），切换走 /api/supply
    assert 'id="lcscToggle"' in html and "/api/supply" in html
    assert "立创商城" in html and "id=\"supplyLine\"" in html


def test_audit_with_lcsc_enables_supply_and_reports_status(base_url, tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path / "cfg"))
    calls = _fake_lcsc(monkeypatch)

    # 默认（不传 lcsc）：纯离线，供应链关闭、无供应链规则命中、不联网
    _, off = _post(base_url + "/api/audit",
                   json.dumps({"bomText": DEMO_CSV, "name": "demo.csv", "mode": "offline"}).encode("utf-8"))
    assert off["supply"]["enabled"] is False
    assert off["supply"]["status"] == ""
    assert "part_not_found" not in {i["rule"] for i in off["issues"]}
    assert calls == []

    # 勾上开关：真实走立创数据源，状态行如实写料号数/已核对/查无此料
    status, on = _post(base_url + "/api/audit",
                       json.dumps({"bomText": DEMO_CSV, "name": "demo.csv",
                                   "mode": "offline", "lcsc": True}).encode("utf-8"))
    assert status == 200
    supply = on["supply"]
    assert supply["enabled"] is True
    assert supply["source"] == "立创商城"
    assert "立创商城实时查询" in supply["status"]
    assert "15 个料号" in supply["status"] and "查无此料 1" in supply["status"]
    assert "part_not_found" in {i["rule"] for i in on["issues"]}
    assert len(calls) == 15
    assert (tmp_path / "cfg" / "lcsc_cache.json").is_file()


def test_audit_file_query_flag_enables_supply(base_url, tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path / "cfg"))
    _fake_lcsc(monkeypatch)
    payload = DEMO_CSV.encode("utf-8")
    status, data = _post(base_url + "/api/audit-file?name=demo.csv&lcsc=1", payload,
                         content_type="text/csv")
    assert status == 200
    assert data["supply"]["enabled"] is True
    assert "立创商城实时查询" in data["supply"]["status"]


def test_supply_endpoint_toggles_and_reuses_cache(base_url, tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("EASYBOM_DOWNLOAD_DIR", str(tmp_path / "dl"))
    calls = _fake_lcsc(monkeypatch)

    _post(base_url + "/api/audit",
          json.dumps({"bomText": DEMO_CSV, "name": "demo.csv", "mode": "offline"}).encode("utf-8"))
    status, on = _post(base_url + "/api/supply", json.dumps({"enabled": True}).encode("utf-8"))
    assert status == 200 and on["supply"]["enabled"] is True
    assert "part_not_found" in {i["rule"] for i in on["issues"]}
    first_calls = len(calls)

    # 关闭：回到纯离线，供应链问题消失，但物料数不变
    _, off = _post(base_url + "/api/supply", json.dumps({"enabled": False}).encode("utf-8"))
    assert off["supply"]["enabled"] is False
    assert "part_not_found" not in {i["rule"] for i in off["issues"]}
    assert off["counts"]["items"] == on["counts"]["items"]

    # 再开启：15 个料号全走本机缓存，不再联网
    _, again = _post(base_url + "/api/supply", json.dumps({"enabled": True}).encode("utf-8"))
    assert again["supply"]["enabled"] is True
    assert len(calls) == first_calls
    assert "缓存 15" in again["supply"]["status"]

    # 开着供应链时切规则开关重算，供应链设置不能丢
    _, rules = _post(base_url + "/api/rules", json.dumps({"disabled": []}).encode("utf-8"))
    assert rules["audit"]["supply"]["enabled"] is True
    assert "part_not_found" in {i["rule"] for i in rules["audit"]["issues"]}

    # 导出 HTML 报告要带上供应链状态行
    _, rep = _post(base_url + "/api/report", json.dumps({"format": "html"}).encode("utf-8"))
    html = Path(rep["path"]).read_text(encoding="utf-8")
    assert "供应链校验：已启用（来源 立创商城实时查询" in html


def test_supply_toggle_requires_stored_bom_text(base_url, tmp_path, monkeypatch):
    """XLSX 等没有留下文本原文的会话：明确报错让用户重新上传，不静默成功。"""
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path / "cfg"))
    from easybom import server as server_mod
    from easybom.model import BomItem

    item = BomItem(designators=["R1"], comment="10k", value="10k", footprint="0603",
                   mpn="", supplier_pn="C123", quantity=1, category="电阻",
                   quantity_raw="1")
    with server_mod._LOCK:
        server_mod._SESSIONS["x.xlsx"] = {"name": "x.xlsx", "items": [item], "issues": [],
                                          "payload": {"ai": {"mode": "offline"}}, "text": ""}
        server_mod._CURRENT["key"] = "x.xlsx"
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post(base_url + "/api/supply", json.dumps({"enabled": True}).encode("utf-8"))
    assert exc.value.code == 400
    assert "重新拖一次文件" in exc.value.read().decode("utf-8")


def test_page_has_cpl_consistency_panel(base_url):
    with urllib.request.urlopen(base_url + "/", timeout=10) as resp:
        html = resp.read().decode("utf-8")
    assert "生产文件一致性" in html
    assert "选择坐标文件" in html
    assert "/api/cpl-check" in html


def test_cpl_check_requires_current_bom_then_returns_consistency(base_url):
    cpl_text = "Designator,Mid X,Mid Y,Layer,Rotation,Footprint\nR1,1,2,Top,0,R0402\n"
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post(base_url + "/api/cpl-check?name=cpl.csv", cpl_text.encode("utf-8"), content_type="text/csv")
    assert exc.value.code == 400

    bom_text = "位号,备注,值,封装,数量,分类\nR1,10kΩ,10kΩ,R0402,1,电阻\nR2,10kΩ,10kΩ,R0402,1,电阻\n"
    _post(base_url + "/api/audit", json.dumps({"bomText": bom_text, "name": "demo.csv"}).encode("utf-8"))
    status, data = _post(base_url + "/api/cpl-check?name=cpl.csv", cpl_text.encode("utf-8"),
                         content_type="text/csv")
    assert status == 200
    assert data["ok"] is False
    assert data["smtExpected"] == 2 and data["matched"] == 1
    assert any(i["rule"] == "bom_missing_in_cpl" and "R2" in i["designators"] for i in data["issues"])
