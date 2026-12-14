"""模型接入回归：无配置回退、主备切换、双失败回退、厂商专有参数隔离。"""
from pathlib import Path
from urllib.error import URLError

import easybom.ai as ai_module
from easybom.ai import summarize_issues
from easybom.io import load_bom
from easybom.rules import audit_items

ROOT = Path(__file__).resolve().parent.parent
ENV_KEYS = (
    "EASYBOM_AI_BASE_URL", "EASYBOM_AI_API_KEY", "EASYBOM_AI_MODEL",
    "EASYBOM_AI_THINKING", "EASYBOM_AI_PROVIDER",
    "EASYBOM_AI_BACKUP_BASE_URL", "EASYBOM_AI_BACKUP_API_KEY", "EASYBOM_AI_BACKUP_MODEL",
    "EASYBOM_AI_BACKUP_THINKING", "EASYBOM_AI_BACKUP_PROVIDER",
)


def _clear_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _issue_list():
    return audit_items(load_bom(ROOT / "cases" / "problem_board.csv"))


def _ok_body(text: str):
    return {"choices": [{"message": {"content": text}}]}


def test_ai_fallback_without_config(monkeypatch):
    _clear_env(monkeypatch)
    result = summarize_issues(_issue_list(), "测试工程")

    assert result.available is False
    assert result.provider == "offline-rules"
    assert "Error" in result.summary


def test_primary_success_without_failover_note(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("EASYBOM_AI_BASE_URL", "https://primary.example.com/v1")
    monkeypatch.setenv("EASYBOM_AI_API_KEY", "sk-primary")
    monkeypatch.setenv("EASYBOM_AI_MODEL", "primary-model")
    monkeypatch.setattr(ai_module, "_request_chat", lambda p, payload: _ok_body("主用输出"))

    result = summarize_issues(_issue_list(), "测试工程")

    assert result.available is True
    assert result.provider == "deepseek/primary-model"
    assert result.note == ""
    assert result.summary == "主用输出"


def test_primary_failure_switches_to_backup(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("EASYBOM_AI_BASE_URL", "https://primary.example.com/v1")
    monkeypatch.setenv("EASYBOM_AI_API_KEY", "sk-primary")
    monkeypatch.setenv("EASYBOM_AI_MODEL", "primary-model")
    monkeypatch.setenv("EASYBOM_AI_BACKUP_PROVIDER", "glm")
    monkeypatch.setenv("EASYBOM_AI_BACKUP_BASE_URL", "https://backup.example.com/v4")
    monkeypatch.setenv("EASYBOM_AI_BACKUP_API_KEY", "sk-backup")
    monkeypatch.setenv("EASYBOM_AI_BACKUP_MODEL", "glm-4-flash")

    calls = []

    def fake_request(provider, payload):
        calls.append(provider.display)
        if provider.label == "deepseek":
            raise URLError("connection refused")
        return _ok_body("备选输出")

    monkeypatch.setattr(ai_module, "_request_chat", fake_request)

    result = summarize_issues(_issue_list(), "测试工程")

    # 先试主用、失败后自动切备选，且切换原因写进 note
    assert calls == ["deepseek/primary-model", "glm/glm-4-flash"]
    assert result.available is True
    assert result.provider == "glm/glm-4-flash"
    assert result.summary == "备选输出"
    assert "已自动切换到备选" in result.note
    assert "deepseek/primary-model" in result.note


def test_both_failing_falls_back_to_rules(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("EASYBOM_AI_BASE_URL", "https://primary.example.com/v1")
    monkeypatch.setenv("EASYBOM_AI_API_KEY", "sk-primary")
    monkeypatch.setenv("EASYBOM_AI_MODEL", "primary-model")
    monkeypatch.setenv("EASYBOM_AI_BACKUP_BASE_URL", "https://backup.example.com/v4")
    monkeypatch.setenv("EASYBOM_AI_BACKUP_API_KEY", "sk-backup")
    monkeypatch.setenv("EASYBOM_AI_BACKUP_MODEL", "glm-4-flash")

    def always_fail(provider, payload):
        raise URLError("down")

    monkeypatch.setattr(ai_module, "_request_chat", always_fail)

    result = summarize_issues(_issue_list(), "测试工程")

    assert result.available is False
    assert "Error" in result.summary  # 回退到本地规则统计
    assert "deepseek/primary-model" in result.error
    assert "backup/glm-4-flash" in result.error


def test_thinking_param_only_sent_to_deepseek(monkeypatch):
    _clear_env(monkeypatch)
    issues = _issue_list()

    deepseek = ai_module._Provider("deepseek", "https://api.deepseek.com", "k", "deepseek-flash")
    other = ai_module._Provider("glm", "https://open.bigmodel.cn/api/paas/v4", "k", "glm-4-flash")

    # auto 模式下，DeepSeek 专有参数只对 deepseek 端点下发，避免别家按未知字段报 400
    assert "thinking" in ai_module._payload(deepseek, issues, "")
    assert "thinking" not in ai_module._payload(other, issues, "")


def test_thinking_can_be_forced_off_on_other_providers(monkeypatch):
    _clear_env(monkeypatch)
    issues = _issue_list()

    # GLM 的 4.5/4.7 默认开思考，会挤掉正文额度，需要能显式关闭
    glm_off = ai_module._Provider(
        "glm", "https://open.bigmodel.cn/api/paas/v4", "k", "glm-4.5-flash", thinking="off"
    )
    assert ai_module._payload(glm_off, issues, "")["thinking"] == {"type": "disabled"}

    # glm-5.4 这类“始终思考”的模型不支持关闭，下发会被 400 拒绝，必须不下发
    glm_on = ai_module._Provider(
        "glm", "https://open.bigmodel.cn/api/paas/v4", "k", "glm-5.4", thinking="on"
    )
    assert "thinking" not in ai_module._payload(glm_on, issues, "")


def test_duplicate_provider_config_collapses(monkeypatch):
    _clear_env(monkeypatch)
    # 主备填成同一家同一模型时只保留一个候选，避免重复计费
    monkeypatch.setenv("EASYBOM_AI_BASE_URL", "https://same.example.com/v1")
    monkeypatch.setenv("EASYBOM_AI_API_KEY", "sk-same")
    monkeypatch.setenv("EASYBOM_AI_MODEL", "same-model")
    monkeypatch.setenv("EASYBOM_AI_BACKUP_BASE_URL", "https://same.example.com/v1")
    monkeypatch.setenv("EASYBOM_AI_BACKUP_API_KEY", "sk-same")
    monkeypatch.setenv("EASYBOM_AI_BACKUP_MODEL", "same-model")

    assert len(ai_module._providers()) == 1