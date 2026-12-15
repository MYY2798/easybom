"""本地审计服务的回归测试：健康检查、页面、按文本/按文件审计、错误分支。

服务只监听 127.0.0.1，端口由系统分配；`tests/conftest.py` 会清空模型配置，
因此这里不会真的调用 DeepSeek。
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from easybom import __version__
from easybom.server import serve_in_thread

REPO = Path(__file__).resolve().parents[1]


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
