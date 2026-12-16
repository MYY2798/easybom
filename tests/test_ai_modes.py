"""三档审计模式的单元测试：表格解析、费用估算、分批调用。

模型调用一律用替身，不打真实网络。重点验证三件事：
1. 解析器只认八列表，其它文本一律返回空（不许把闲聊当结论）；
2. 分批时每条问题都被送进某一批，且拼出来的结果不丢批次；
3. 没有可用候选时回退本地摘要，绝不假装成功。
"""

from __future__ import annotations

from easybom import ai
from easybom.rules import AuditIssue

HEAD = "| 位号 | 类别 | 检查项 | 发现 | 证据 | 风险 | 建议动作 | 人工确认 |"
SEP = "|---|---|---|---|---|---|---|---|"


def _issue(ref: str = "R1", rule: str = "missing_mpn", level: str = "Warning") -> AuditIssue:
    return AuditIssue(level=level, rule=rule, designators=[ref],
                      message=f"{ref} 缺料号", suggestion="补制造商料号", row_number=2)


def test_parse_table_reads_rows_and_skips_header():
    text = "\n".join([
        "结论概览：明确错误 1 条，风险疑点 0 条，信息不足 0 条",
        HEAD, SEP,
        "| R3 | 明确错误 | 位号重复 | 两个阻值 | 10Ω / 1kΩ | 贴错料 | 改位号 | 需工程师核对 |",
    ])
    rows = ai.parse_audit_table(text)
    assert len(rows) == 1
    assert rows[0]["designator"] == "R3"
    assert rows[0]["category"] == "明确错误"
    assert rows[0]["confirm"] == "需工程师核对"


def test_parse_table_ignores_plain_chat_and_narrow_tables():
    assert ai.parse_audit_table("这块板没问题，可以下单。") == []
    # 五列表不是我们的格式，宁可返回空也不要错位填进八列
    assert ai.parse_audit_table("| R1 | x | y | z | w |") == []


def test_parse_table_supports_multiple_batches():
    one = "\n".join(["### 第 1/2 批", HEAD, SEP,
                     "| R1 | 明确错误 | 缺料号 | 空 | — | 无法下单 | 补料号 | 需核对 |"])
    two = "\n".join(["### 第 2/2 批", HEAD, SEP,
                     "| C2 | 风险疑点 | 封装 | 0603 用于电解 | 0603 | 贴不上 | 换封装 | 需核对 |"])
    rows = ai.parse_audit_table(one + "\n\n" + two)
    assert [r["designator"] for r in rows] == ["R1", "C2"]


def test_estimate_cost_scales_with_prompt_size():
    small = ai.estimate_cost(1500)
    big = ai.estimate_cost(150000)
    assert small["tokensIn"] < big["tokensIn"]
    assert small["yuan"] < big["yuan"]
    assert "DeepSeek" in big["baseline"]


def test_batched_without_provider_falls_back():
    result = ai.summarize_batched([_issue()], "demo")
    assert result.available is False
    assert "本地规则统计" in result.summary


def test_batched_splits_into_batches_and_merges(monkeypatch):
    sent: list[str] = []

    def fake_providers():
        return [ai._Provider(label="fake", base_url="http://x", api_key="k", model="m")]

    def fake_request(provider, payload):
        prompt = payload["messages"][1]["content"]
        sent.append(prompt)
        return {"choices": [{"message": {"content": HEAD + "\n" + SEP +
                                         "\nfake 行 | 明确错误 | 缺料号 | 空 | — | 无 | 补 | 需核对"}}]}

    monkeypatch.setattr(ai, "_providers", fake_providers)
    monkeypatch.setattr(ai, "_request_chat", fake_request)

    issues = [_issue(f"R{i}") for i in range(1, 8)]
    result = ai.summarize_batched(issues, "demo", batch_size=3)
    assert result.available is True
    # 7 条按 3 条一批 → 3 批；每条都要出现在某一批里
    assert len(sent) == 3
    joined = "\n".join(sent)
    assert all(f"R{i}" in joined for i in range(1, 8))
    assert result.summary.count("第 ") >= 2


def test_batched_reports_unfinished_batches(monkeypatch):
    calls = {"n": 0}

    def fake_providers():
        return [ai._Provider(label="fake", base_url="http://x", api_key="k", model="m")]

    def flaky_request(provider, payload):
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("慢")
        return {"choices": [{"message": {"content": HEAD + "\n" + SEP + "\nfake | 信息不足 | x | y | z | w | v | 需核对"}}]}

    monkeypatch.setattr(ai, "_providers", fake_providers)
    monkeypatch.setattr(ai, "_request_chat", flaky_request)

    result = ai.summarize_batched([_issue(f"R{i}") for i in range(1, 5)], "demo", batch_size=2)
    assert result.available is True
    assert "未包含" in result.note or "失败" in result.note


def test_prompt_pack_keeps_rule_constraints():
    pack = ai.build_prompt_pack([_issue()], "demo")
    assert "定级以规则引擎为准" in pack
    assert "不要推荐替代料" in pack
    assert "| 位号 | 类别 | 检查项 | 发现 | 证据 | 风险 | 建议动作 | 人工确认 |" in pack
def test_validate_audit_reply_checks_format_and_truncation():
    ok, reason = ai.validate_audit_reply(HEAD + "\n" + SEP + "\n| R1 | 明确错误 | 缺料号 | 空 | — | 无 | 补 | 需核对 |")
    assert ok and reason == ""
    bad, reason = ai.validate_audit_reply(HEAD + "\n" + SEP, finish_reason="length")
    assert not bad and "截断" in reason
    bad2, reason2 = ai.validate_audit_reply("这块板没问题")
    assert not bad2 and "八列表格" in reason2


def test_batched_retries_truncated_reply_with_larger_budget(monkeypatch):
    payloads = []

    def fake_providers():
        return [ai._Provider(label="fake", base_url="http://x", api_key="k", model="m")]

    def fake_request(provider, payload):
        payloads.append(payload)
        if len(payloads) == 1:
            return {"choices": [{"message": {"content": "| R1 | 明确错误 | x |"}, "finish_reason": "length"}]}
        return {"choices": [{"message": {"content": HEAD + "\n" + SEP +
                                         "\n| R1 | 明确错误 | 缺料号 | 空 | — | 无 | 补 | 需核对 |"},
                             "finish_reason": "stop"}]}

    monkeypatch.setattr(ai, "_providers", fake_providers)
    monkeypatch.setattr(ai, "_request_chat", fake_request)

    result = ai.summarize_batched([_issue()], "demo")
    assert result.available is True
    assert len(payloads) == 2
    assert payloads[0]["max_tokens"] == 4096
    assert payloads[1]["max_tokens"] > payloads[0]["max_tokens"]
    assert "R1" in result.summary


def test_batched_invalid_reply_falls_back_instead_of_fake_success(monkeypatch):
    calls = {"n": 0}

    def fake_providers():
        return [ai._Provider(label="fake", base_url="http://x", api_key="k", model="m")]

    def chatty_request(provider, payload):
        calls["n"] += 1
        return {"choices": [{"message": {"content": "看起来没问题，可以下单。"}, "finish_reason": "stop"}]}

    monkeypatch.setattr(ai, "_providers", fake_providers)
    monkeypatch.setattr(ai, "_request_chat", chatty_request)

    result = ai.summarize_batched([_issue()], "demo")
    assert result.available is False
    assert "输出格式" in result.error
    assert calls["n"] == 2  # 同厂商校验失败只重试一次，仍不合格就回退


def test_dynamic_batches_split_by_prompt_char_budget():
    issues = [
        AuditIssue(level="Warning", rule="missing_mpn", designators=[f"R{i}"],
                   message="很长的问题描述" * 80, suggestion="补料号", row_number=i + 2)
        for i in range(1, 16)
    ]
    batches = ai._split_batches(issues, "demo", None, batch_size=12, max_batches=30,
                                max_prompt_chars=2200)
    assert sum(len(b) for b in batches) == len(issues)
    assert len(batches) > 2
    assert [i for b in batches for i in b] == issues
