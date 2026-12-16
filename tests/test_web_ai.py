"""网页版一键 AI 分析的回归测试。

浏览器自动化链路用本地假页面模拟 DeepSeek：一个 textarea + 回车后追加一张
渲染成 HTML <table> 的回复，验证「发送→等待→把表格转回 Markdown→解析八列表」。
没有安装 Playwright 或没有系统浏览器的 CI 环境会自动跳过真实浏览器用例。
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from easybom import ai_web
from easybom.server import serve_in_thread

REPO = Path(__file__).resolve().parents[1]
HEAD = "| 位号 | 类别 | 检查项 | 发现 | 证据 | 风险 | 建议动作 | 人工确认 |"
SEP = "|---|---|---|---|---|---|---|---|"
ROW = "| R3 | 明确错误 | 位号重复 | 两个阻值 | 10Ω / 1kΩ | 贴错料 | 改位号 | 需工程师核对 |"


@pytest.fixture(autouse=True)
def _reset_server_state():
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
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _audit_paste(base_url: str):
    csv_text = (REPO / "cases" / "problem_board.csv").read_text(encoding="utf-8-sig")
    return _post(base_url + "/api/audit",
                 json.dumps({"bomText": csv_text, "name": "problem_board.csv", "mode": "paste"}).encode("utf-8"))


def test_page_has_one_click_ai_and_no_manual_paste_fields(base_url):
    with urllib.request.urlopen(base_url + "/", timeout=10) as resp:
        html = resp.read().decode("utf-8")
    assert "runWebAi" in html and "一键 AI 分析" in html
    assert "copyPrompt" not in html and "replyBox" not in html and "parseReply" not in html


def test_web_ai_endpoint_returns_parsed_table(base_url, monkeypatch):
    status, base = _audit_paste(base_url)
    assert status == 200 and base["ai"]["prompt"]

    def fake_analyze(prompt, progress=None, **_kwargs):
        assert "| 位号 | 类别 | 检查项 | 发现 | 证据 | 风险 | 建议动作 | 人工确认 |" in prompt
        return {"text": "\n".join(["结论概览：明确错误 1 条", HEAD, SEP, ROW]),
                "rows": ai_web.parse_audit_table("\n".join([HEAD, SEP, ROW])),
                "elapsed": 1.5}

    monkeypatch.setattr(ai_web, "analyze_with_deepseek_web", fake_analyze)
    status, data = _post(base_url + "/api/ai/web", b"{}")
    assert status == 200
    ai = data["ai"]
    assert ai["available"] is True
    assert ai["mode"] == "paste"
    assert "DeepSeek 网页版" in ai["provider"]
    assert len(ai["rows"]) == 1 and ai["rows"][0]["designator"] == "R3"
    assert ai["cost"]["yuan"] == 0.0
    # 写回当前会话：页面刷新后 /api/latest 仍能看到刚才生成的 AI 表
    with urllib.request.urlopen(base_url + "/api/latest", timeout=10) as resp:
        latest = json.loads(resp.read().decode("utf-8"))
    assert latest["ai"]["rows"][0]["designator"] == "R3"


def test_web_ai_endpoint_reports_login_needed(base_url, monkeypatch):
    _audit_paste(base_url)

    def fake_analyze(*_args, **_kwargs):
        raise ai_web.WebAIError("等待 DeepSeek 登录超时", need_login=True)

    monkeypatch.setattr(ai_web, "analyze_with_deepseek_web", fake_analyze)
    status, data = _post(base_url + "/api/ai/web", b"{}")
    assert status == 408
    assert data["need_login"] is True and "登录" in data["error"]


MOCK_HTML = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<div id="msgs"></div>
<textarea id="chat-input" placeholder="给 DeepSeek 发送消息"></textarea>
<script>
const ta = document.getElementById('chat-input');
ta.addEventListener('keydown', (e) => {
  if (e.key !== 'Enter') return;
  e.preventDefault();
  const prompt = ta.value;
  ta.value = '';
  if (!prompt) return;
  setTimeout(() => {
    const box = document.createElement('div');
    box.className = 'ds-markdown';
    box.innerHTML = '<p>结论概览：明确错误 1 条</p>' +
      '<table><thead><tr><th>位号</th><th>类别</th><th>检查项</th><th>发现</th>' +
      '<th>证据</th><th>风险</th><th>建议动作</th><th>人工确认</th></tr></thead>' +
      '<tbody><tr><td>R3</td><td>明确错误</td><td>位号重复</td><td>两个阻值</td>' +
      '<td>10Ω / 1kΩ</td><td>贴错料</td><td>改位号</td><td>需工程师核对</td></tr></tbody></table>';
    document.getElementById('msgs').appendChild(box);
  }, 250);
});
</script></body></html>"""


def test_browser_automation_against_mock_deepseek_page(monkeypatch, tmp_path):
    pytest.importorskip("playwright")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = MOCK_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("EASYBOM_WEB_URL", f"http://127.0.0.1:{httpd.server_address[1]}/")
        monkeypatch.setenv("EASYBOM_WEB_PROFILE", str(tmp_path / "profile"))
        monkeypatch.setenv("EASYBOM_WEB_HEADLESS", "1")
        monkeypatch.setenv("EASYBOM_WEB_OPEN_WAIT", "0.2")
        monkeypatch.setenv("EASYBOM_WEB_STABLE", "0.5")
        monkeypatch.setenv("EASYBOM_WEB_TIMEOUT", "30")
        monkeypatch.setenv("EASYBOM_WEB_LOGIN_WAIT", "2")
        try:
            result = ai_web.analyze_with_deepseek_web("测试提示词")
        except ai_web.WebAIError as exc:
            if "没找到可用浏览器" in str(exc) or "网页版自动分析组件" in str(exc):
                pytest.skip(str(exc))
            raise
        assert result["rows"] and result["rows"][0]["designator"] == "R3"
        assert "| R3 |" in result["text"]
    finally:
        httpd.shutdown()
        httpd.server_close()