"""HTML（.html）报告生成。

与 ``report.py`` 的 Markdown 文本、``report_docx.py`` 的 Word 文档并存：
- Markdown 用于终端预览和离线文本归档；
- Word 用于可编辑/可打印的表格交付；
- 本模块把审计 / 汇总 / 对比结果排版成自包含单文件 HTML，内联样式、无外部依赖，
  浏览器直接打开即可查看，表格与问题分级着色比竖线纯文本更清晰。

只依赖标准库 ``html``；未配置或调用模型失败时同样回退本地规则摘要，不阻断导出。
"""
from __future__ import annotations

import html as _html
from typing import List

from . import ai as ai_adapter
from .aitable import split_summary
from .diff import DiffResult
from .model import BomItem
from .report import provenance_lines
from .rules import AuditIssue, group_issues, summarize_issues
from .summary import MergedItem, category_statistics


# 自包含内联样式：不引用外部 CSS/字体，离线双击即可打开。
_STYLE = """
:root { color: #1f2933; }
body { margin: 0; padding: 24px; background: #f4f6f8;
       font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", sans-serif; }
.report { max-width: 1080px; margin: 0 auto; background: #fff; border-radius: 12px;
          padding: 28px 32px; box-shadow: 0 1px 4px rgba(0,0,0,.08); }
h1 { font-size: 22px; margin: 0 0 16px; color: #16324f; }
h2 { font-size: 16px; margin: 24px 0 12px; color: #16324f;
     border-left: 4px solid #2f6f9f; padding-left: 10px; }
.meta { color: #52606d; line-height: 1.8; }
table { width: 100%; border-collapse: collapse; margin: 8px 0 16px; font-size: 13px; }
th, td { border: 1px solid #d9dee5; padding: 7px 9px; text-align: left;
         vertical-align: top; }
th { background: #1f3a5f; color: #fff; font-weight: 600; }
tbody tr:nth-child(even) { background: #f7f9fb; }
.badge { display: inline-block; padding: 1px 8px; border-radius: 10px;
         font-size: 12px; font-weight: 600; color: #fff; }
.badge-Error { background: #c0392b; }
.badge-Warning { background: #e08a1e; }
.badge-Info { background: #2f6f9f; }
.issue { border: 1px solid #e4e7eb; border-radius: 8px; padding: 10px 14px;
         margin: 10px 0; }
.issue p { margin: 4px 0; }
.section-empty { color: #7b8794; }
.suggestion { color: #334e68; }
"""


def _esc(value: object) -> str:
    """转义并归一空值；空串/None 显示占位符，避免 HTML 注入与破版。"""
    if value is None:
        return "—"
    text = str(value).strip()
    return _html.escape(text) if text else "—"


def _format_quantity(quantity: object) -> str:
    """数量统一格式化；空值显示为占位符。"""
    if quantity is None:
        return "—"
    try:
        return f"{quantity:g}"
    except (TypeError, ValueError):
        return str(quantity)


def _table(headers: List[str], rows: List[List[object]]) -> str:
    """把表头与行数据拼成 HTML 表格字符串。"""
    head = "".join(f"<th>{_esc(h)}</th>" for h in headers)
    body_parts = []
    for row in rows:
        cells = "".join(f"<td>{_esc(v)}</td>" for v in row)
        body_parts.append(f"<tr>{cells}</tr>")
    body = "".join(body_parts)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _frame(title: str, body: str) -> str:
    """套统一 HTML 骨架（标题、编码、内联样式）。"""
    return (
        "<!doctype html><html lang=\"zh-CN\"><head>"
        "<meta charset=\"utf-8\">"
        f"<title>{_esc(title)}</title><style>{_STYLE}</style></head>"
        f"<body><div class=\"report\">{body}</div></body></html>"
    )


def _ai_section(issues: List[AuditIssue], source_name: str, ai_result) -> str:
    """追加 AI 整改建议段；模型不可用时回退本地规则摘要。

    ``ai_result`` 由调用方预先算好，来源追踪段需要标注模型，避免重复调用。
    """
    if ai_result.available:
        heading = "AI 整改建议"
        meta = f"模型：{_esc(ai_result.provider)}"
    else:
        heading = "本地规则摘要（模型未接入或调用失败）"
        meta = f"状态：{_esc(ai_result.provider)}"
    parts = [f"<h2>{_esc(heading)}</h2>", f"<p>{meta}</p>"]
    if ai_result.available and ai_result.note:
        # 主备切换说明：只在成功且发生切换时出现。
        parts.append(f"<p>说明：{_esc(ai_result.note)}</p>")
    if ai_result.error:
        parts.append(f"<p>说明：{_esc(ai_result.error)}</p>")
    # 模型按固定格式返回「结论概览 + Markdown 表格」：文字走段落，表格转成 <table>，
    # 让待确认清单在网页里保持列结构，便于逐列核对。
    for segment in split_summary(ai_result.summary or ""):
        if segment[0] == "table":
            parts.append(_table(segment[1], segment[2]))
        else:
            parts.append(f"<p>{_esc(segment[1])}</p>")
    return "".join(parts)


def build_audit_html(items: List[BomItem], issues: List[AuditIssue], source_name: str = "",
                     supply_status: str = "", skip_ai: bool = False) -> str:
    """生成单工程物料审计 HTML 报告。

    ``skip_ai=True`` 时不调用模型：页面里「导出报告」已经有一份现成的 AI 结论，
    再调一次既费钱又可能给出不一样的措辞，报告只保留规则部分更稳。
    """
    counts = summarize_issues(issues)
    # 模型只调用一次：来源追踪段与 AI 段共用同一结果。
    ai_result = None
    if issues and not skip_ai:
        ai_result = ai_adapter.summarize_issues(issues, source_name, items)
    body_parts = ["<h1>EasyBOM 物料审计报告</h1>", '<div class="meta">']
    if source_name:
        body_parts.append(f"<p>工程/BOM：{_esc(source_name)}</p>")
    body_parts.append(f"<p>物料行数：{len(items)}</p>")
    body_parts.append(
        f"<p>Error：{counts['Error']}，Warning：{counts['Warning']}，Info：{counts['Info']}</p>"
    )
    if supply_status:
        body_parts.append(f"<p>{_esc(supply_status)}</p>")
    if skip_ai:
        model_line = "未调用（导出报告时跳过，页面上已有 AI 结论）"
    else:
        model_line = ai_result.provider if ai_result is not None else "未调用（无问题命中）"
    for line in provenance_lines("", model_line):
        body_parts.append(f"<p>{_esc(line[2:] if line.startswith('- ') else line)}</p>")
    body_parts.append("</div>")

    if not issues:
        body_parts.append('<h2>审计结果</h2>')
        body_parts.append('<p class="section-empty">未发现规则命中的问题，仍建议人工复核关键料号与封装。</p>')
        return _frame("EasyBOM 物料审计报告", "".join(body_parts))

    # 物料明细表
    body_parts.append("<h2>物料明细</h2>")
    headers = ["位号", "分类", "备注/型号", "参数值", "封装", "制造商料号", "供应商料号", "数量"]
    rows: List[List[object]] = []
    for item in items:
        rows.append([
            item.designator_text,
            item.category,
            item.comment,
            item.value,
            item.footprint,
            item.mpn,
            item.supplier_pn,
            _format_quantity(item.quantity),
        ])
    body_parts.append(_table(headers, rows))

    # 问题清单：按规则分组聚合，级别徽章 + 位号汇总 / 代表问题 / 兜底建议
    body_parts.append("<h2>问题清单</h2>")
    for group in group_issues(issues):
        refs = ", ".join(group.designators) or "—"
        location = (f"；行号 {', '.join(str(n) for n in group.row_numbers)}"
                    if group.row_numbers else "")
        block = [
            '<div class="issue">',
            f'<p><span class="badge badge-{_esc(group.level)}">{_esc(group.level)}</span> '
            f"<strong>{_esc(group.rule)}</strong>（{group.count} 条）</p>",
            f"<p>位号：{_esc(refs)}</p>",
            f"<p>问题：{_esc(group.messages[0])}{_esc(location)}</p>",
        ]
        if len(group.messages) > 1:
            block.append(f"<p>另有 {len(group.messages) - 1} 条同类问题，参数/位号见物料明细。</p>")
        block.append(f'<p class="suggestion">规则兜底建议：{_esc(group.suggestion)}</p>')
        block.append("</div>")
        body_parts.append("".join(block))

    if not skip_ai:
        body_parts.append(_ai_section(issues, source_name, ai_result))
    return _frame("EasyBOM 物料审计报告", "".join(body_parts))


def build_merge_html(merged: List[MergedItem], source_files: List[str]) -> str:
    """生成多板归并汇总 HTML 报告。"""
    stats = category_statistics(merged)
    body_parts = ["<h1>EasyBOM 多板汇总报告</h1>", '<div class="meta">']
    body_parts.append(f"<p>来源工程：{_esc(', '.join(source_files) if source_files else '—')}</p>")
    body_parts.append(f"<p>归并后物料种类：{len(merged)}</p>")
    for line in provenance_lines("、".join(source_files), with_rules=False):
        body_parts.append(f"<p>{_esc(line[2:] if line.startswith('- ') else line)}</p>")
    body_parts.append("</div>")

    body_parts.append("<h2>分类统计</h2><ul>")
    for category, stat in stats.items():
        cost = "—" if stat["cost"] == 0 else f"{stat['cost']:.2f}"
        body_parts.append(
            f"<li>{_esc(category)}：{int(stat['lines'])} 类，"
            f"用量 {stat['quantity']:.0f}，估算金额 {_esc(cost)}</li>"
        )
    body_parts.append("</ul>")

    body_parts.append("<h2>归并清单</h2>")
    headers = ["分类", "参数值", "封装", "料号", "位号", "数量", "来源"]
    rows: List[List[object]] = []
    for item in merged:
        rows.append([
            item.category,
            item.value,
            item.footprint,
            item.mpn,
            ", ".join(item.designators),
            f"{item.quantity:.0f}",
            ", ".join(item.source_files),
        ])
    body_parts.append(_table(headers, rows))
    return _frame("EasyBOM 多板汇总报告", "".join(body_parts))


def _diff_item_line(item: BomItem) -> str:
    """新增/删除条目统一描述行。"""
    refs = ", ".join(item.designators) or "—"
    return f"{refs}：{item.value or '—'} / {item.footprint or '无封装'} / {item.mpn or '无料号'}"


def build_diff_html(result: DiffResult, old_name: str, new_name: str) -> str:
    """生成两版 BOM 改版对比 HTML 报告。"""
    body_parts = ["<h1>EasyBOM 改版对比报告</h1>", '<div class="meta">']
    body_parts.append(f"<p>旧版本：{_esc(old_name)}</p>")
    body_parts.append(f"<p>新版本：{_esc(new_name)}</p>")
    body_parts.append(f"<p>新增物料：{len(result.added_items)}</p>")
    body_parts.append(f"<p>删除物料：{len(result.removed_items)}</p>")
    body_parts.append(f"<p>变更物料：{len(result.changed_items)}</p>")
    risk_counts = result.risk_counts()
    body_parts.append(
        f"<p>风险项：高风险 {risk_counts['高风险']}，中风险 {risk_counts['中风险']}，"
        f"提示 {risk_counts['提示']}</p>"
    )
    for line in provenance_lines(f"{old_name} → {new_name}", with_rules=False):
        body_parts.append(f"<p>{_esc(line[2:] if line.startswith('- ') else line)}</p>")
    body_parts.append("</div>")

    # 高风险变化前置：评审先看需人工复核的项，再看增删明细。
    body_parts.append("<h2>高风险变化</h2>")
    risky = [r for r in result.risks if r["level"] in ("高风险", "中风险")]
    if risky:
        body_parts.append("<ul>")
        for risk in risky:
            refs = ", ".join(risk["designators"]) or "—"
            body_parts.append(
                f"<li><strong>{_esc(risk['level'])}</strong> {_esc(refs)}：{_esc(risk['reason'])}</li>"
            )
        body_parts.append("</ul>")
    else:
        body_parts.append('<p class="section-empty">无高风险或中风险变化</p>')

    body_parts.append("<h2>新增</h2>")
    if result.added_items:
        body_parts.append("<ul>")
        for item in result.added_items:
            body_parts.append(f"<li>{_esc(_diff_item_line(item))}</li>")
        body_parts.append("</ul>")
    else:
        body_parts.append('<p class="section-empty">无</p>')

    body_parts.append("<h2>删除</h2>")
    if result.removed_items:
        body_parts.append("<ul>")
        for item in result.removed_items:
            body_parts.append(f"<li>{_esc(_diff_item_line(item))}</li>")
        body_parts.append("</ul>")
    else:
        body_parts.append('<p class="section-empty">无</p>')

    body_parts.append("<h2>变更</h2>")
    if result.changed_items:
        for change in result.changed_items:
            refs = ", ".join(change["designators"]) or "—"
            body_parts.append(f'<div class="issue"><p><strong>{_esc(refs)}</strong></p>')
            for text in change["changes"]:
                body_parts.append(f"<p>{_esc(text)}</p>")
            if change["added_designators"]:
                body_parts.append(f"<p>新增位号：{_esc(', '.join(change['added_designators']))}</p>")
            if change["removed_designators"]:
                body_parts.append(f"<p>删除位号：{_esc(', '.join(change['removed_designators']))}</p>")
            body_parts.append("</div>")
    else:
        body_parts.append('<p class="section-empty">无</p>')

    return _frame("EasyBOM 改版对比报告", "".join(body_parts))
