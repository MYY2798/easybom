"""模型接入回归：无配置回退、主备切换、双失败回退、厂商专有参数隔离。"""
from pathlib import Path
from urllib.error import URLError

import easybom.ai as ai_module
from easybom.ai import summarize_issues
from easybom.io import load_bom
from easybom.model import BomItem
from easybom.rules import AuditIssue, audit_items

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


def _board_items():
    return load_bom(ROOT / "cases" / "problem_board.csv")


def test_prompt_includes_related_material_rows(monkeypatch):
    """传入物料行后，问题相关行的字段进入提示词，并保留两段式复核与约束。"""
    _clear_env(monkeypatch)
    monkeypatch.setenv("EASYBOM_AI_BASE_URL", "https://primary.example.com/v1")
    monkeypatch.setenv("EASYBOM_AI_API_KEY", "sk-primary")
    monkeypatch.setenv("EASYBOM_AI_MODEL", "primary-model")

    captured = {}

    def fake_request(provider, payload):
        captured["content"] = payload["messages"][1]["content"]
        return _ok_body("复核输出")

    monkeypatch.setattr(ai_module, "_request_chat", fake_request)

    summarize_issues(_issue_list(), "测试工程", _board_items())

    content = captured["content"]
    assert "问题相关物料行字段" in content
    # 命中位号的物料行字段进入提示词
    assert "R1" in content and "0603" in content
    # 固定输出格式与保守约束保留
    assert "| 位号 | 类别 | 检查项 | 发现 | 证据 | 风险 | 建议动作 | 人工确认 |" in content
    assert "明确错误" in content and "风险疑点" in content and "信息不足" in content
    assert "无法判断" in content
    assert "不要推荐替代料" in content


def test_prompt_without_items_skips_material_table():
    """不传物料行时不附物料表段，行为与旧版一致。"""
    prompt = ai_module._build_prompt(_issue_list(), "测试工程")
    assert "问题相关物料行字段" not in prompt
    assert "| 位号 | 类别 |" in prompt


def test_related_items_filters_by_designator():
    """只保留规则命中位号对应的物料行。"""
    r1 = BomItem(designators=["R1"], value="10k", footprint="0603")
    c1 = BomItem(designators=["C1"], value="10uF", footprint="0805")
    issues = [AuditIssue(level="Warning", rule="demo", designators=["R1"], message="m", suggestion="s")]
    assert ai_module._related_items(issues, [r1, c1]) == [r1]


def test_related_items_falls_back_when_no_designator():
    """规则没定位到位号时，回退取前 50 行，避免上下文空表。"""
    items = [BomItem(designators=[f"R{i}"]) for i in range(60)]
    issues = [AuditIssue(level="Info", rule="demo", designators=[], message="m", suggestion="s")]
    assert len(ai_module._related_items(issues, items)) == 50