"""结构化 AI 输出的解析与渲染回归。

模型按固定格式返回「结论概览 + Markdown 表格」；这里校验解析器切分正确，
并确认 Word / HTML 报告把表格渲染成真实表格而不是一串竖线文字。
"""
from pathlib import Path

import easybom.ai as ai_module
from easybom.aitable import split_summary
from easybom.io import load_bom
from easybom.report_docx import build_audit_docx
from easybom.report_html import build_audit_html
from easybom.rules import audit_items

ROOT = Path(__file__).resolve().parent.parent
ENV_KEYS = (
    "EASYBOM_AI_BASE_URL", "EASYBOM_AI_API_KEY", "EASYBOM_AI_MODEL",
    "EASYBOM_AI_THINKING", "EASYBOM_AI_PROVIDER",
    "EASYBOM_AI_BACKUP_BASE_URL", "EASYBOM_AI_BACKUP_API_KEY", "EASYBOM_AI_BACKUP_MODEL",
    "EASYBOM_AI_BACKUP_THINKING", "EASYBOM_AI_BACKUP_PROVIDER",
)

# 一段贴近真实模型输出的固定格式文本：结论概览 + 八列表格 + 表格后的补充说明。
SAMPLE = """结论概览：明确错误 1 条，风险疑点 1 条，信息不足 1 条。
| 位号 | 类别 | 检查项 | 发现 | 证据 | 风险 | 建议动作 | 人工确认 |
|---|---|---|---|---|---|---|---|
| R1 | 明确错误 | duplicate_designator | R1 出现两行 | 位号 R1 重复 | 采购重复下单 | 合并为一行并保留正确阻值 | 否 |
| R3 | 风险疑点 | 备注一致性 | 备注为空且无料号 | 制造商料号为空 | 无法下单 | 回填完整料号 | 是 |
| U1 | 信息不足 | 参数 | 无法判断 | 值字段为空 | 选型不确定 | 需工程师核对 | 需工程师核对 |
以上均以规则引擎定级为准。
"""


def test_split_summary_separates_text_and_table():
    segments = split_summary(SAMPLE)

    assert [seg[0] for seg in segments] == ["text", "table", "text"]
    assert segments[0][1].startswith("结论概览")
    header, rows = segments[1][1], segments[1][2]
    assert header[0] == "位号" and header[-1] == "人工确认"
    # 分隔行不产出数据行，剩三条真实发现
    assert len(rows) == 3
    assert rows[0][0] == "R1" and rows[0][1] == "明确错误"
    assert segments[2][1] == "以上均以规则引擎定级为准。"


def test_split_summary_keeps_plain_text_when_no_table():
    """模型没按格式出表时，退回纯文字段落，不丢内容。"""
    segments = split_summary("只有一段说明，没有表格。")
    assert segments == [("text", "只有一段说明，没有表格。")]


def test_split_summary_table_without_rows_falls_back_to_text():
    """只有表头没有数据行时按文字输出，避免生成空表。"""
    segments = split_summary("| 位号 | 类别 |\n|---|---|")
    assert all(seg[0] == "text" for seg in segments)


def _stub_ai(monkeypatch):
    """固定返回样本表格，避免测试触碰真实模型。"""
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EASYBOM_AI_BASE_URL", "https://primary.example.com/v1")
    monkeypatch.setenv("EASYBOM_AI_API_KEY", "sk-primary")
    monkeypatch.setenv("EASYBOM_AI_MODEL", "primary-model")
    monkeypatch.setattr(
        ai_module, "_request_chat",
        lambda provider, payload: {"choices": [{"message": {"content": SAMPLE}}]},
    )


def _board():
    items = load_bom(ROOT / "cases" / "problem_board.csv")
    return items, audit_items(items)


def test_html_report_renders_ai_table(monkeypatch):
    _stub_ai(monkeypatch)
    items, issues = _board()
    html = build_audit_html(items, issues, "测试工程")

    # AI 段应出现真实表格结构，且表格里的位号进了单元格
    assert "AI 整改建议" in html
    assert "<table>" in html
    assert "<th>检查项</th>" in html
    assert "<td>R1</td>" in html
    assert "明确错误" in html


def test_docx_report_renders_ai_table(monkeypatch):
    _stub_ai(monkeypatch)
    items, issues = _board()
    doc = build_audit_docx(items, issues, "测试工程")

    # 找出含「检查项」表头的那张表，确认是 Word 原生表格且写入了数据行
    ai_tables = [t for t in doc.tables if any(c.text.strip() == "检查项" for c in t.rows[0].cells)]
    assert ai_tables, "Word 报告中未生成 AI 表格"
    table = ai_tables[0]
    assert len(table.columns) == 8
    assert [c.text.strip() for c in table.rows[0].cells][0] == "位号"
    assert table.rows[1].cells[0].text.strip() == "R1"