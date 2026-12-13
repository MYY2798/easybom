from easybom.ai import summarize_issues
from easybom.rules import audit_items
from easybom.io import load_bom
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_ai_fallback_without_config(monkeypatch):
    monkeypatch.delenv("EASYBOM_AI_BASE_URL", raising=False)
    monkeypatch.delenv("EASYBOM_AI_API_KEY", raising=False)
    monkeypatch.delenv("EASYBOM_AI_MODEL", raising=False)

    items = load_bom(ROOT / "cases" / "problem_board.csv")
    issues = audit_items(items)
    result = summarize_issues(issues, "测试工程")

    assert result.available is False
    assert result.provider == "offline-rules"
    assert "Error" in result.summary
