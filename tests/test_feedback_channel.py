"""反馈渠道公开入口回归：GitHub Issues + 备用 Foxmail。"""

from pathlib import Path

from easybom.server_page import PAGE_HTML

ROOT = Path(__file__).resolve().parents[1]
FEEDBACK_EMAIL = "a124739760@foxmail.com"
ISSUES_URL = "https://github.com/MYY2798/easybom/issues/new/choose"


def test_extension_about_contains_feedback_channels():
    assert FEEDBACK_EMAIL in PAGE_HTML
    assert ISSUES_URL in PAGE_HTML
    assert "function extOpen(url)" in PAGE_HTML
    assert "onclick=\"return extOpen(this.href)\"" in PAGE_HTML


def test_public_docs_and_issue_config_contain_feedback_channels():
    for rel in ("README.md", "docs/快速安装.md", "docs/常见问题.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert FEEDBACK_EMAIL in text, rel
        assert ISSUES_URL in text, rel

    config_text = (ROOT / ".github/ISSUE_TEMPLATE/config.yml").read_text(encoding="utf-8")
    assert FEEDBACK_EMAIL in config_text
    assert "mailto:a124739760@foxmail.com" in config_text
    assert ISSUES_URL in config_text