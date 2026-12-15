"""本地审计服务的回归测试：健康检查、页面、按文本/按文件审计、错误分支。

服务只监听 127.0.0.1，端口由系统分配；`tests/conftest.py` 会清空模型配置，
因此这里不会真的调用 DeepSeek。
"""

from __future__ import annotations

import json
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