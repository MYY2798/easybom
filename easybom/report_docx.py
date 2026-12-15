"""Word（.docx）报告生成。

与 ``report.py`` 的 Markdown 文本报告并存：
- Markdown 用于终端预览和离线文本归档；
- 本模块把审计 / 汇总 / 对比结果排版成 Word 表格文档，避免竖线纯文本杂乱。

只依赖 ``python-docx``；未配置或调用模型失败时同样回退本地规则摘要，不阻断导出。
"""
from __future__ import annotations

from typing import List

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt

from . import ai as ai_adapter
from .aitable import split_summary
from .diff import DiffResult
from .model import BomItem
from .report import provenance_lines
from .rules import AuditIssue, group_issues, summarize_issues
from .summary import MergedItem, category_statistics

# 中文字体：正文宋体、标题微软雅黑；西文沿用 Word 默认 Calibri。
BODY_FONT = "宋体"
HEAD_FONT = "微软雅黑"


def _format_quantity(quantity: object) -> str:
    """数量统一格式化；空值显示为占位符。"""
    if quantity is None:
        return "—"
    try:
        return f"{quantity:g}"
    except (TypeError, ValueError):
        return str(quantity)


def _text(value: object) -> str:
    """把空串/None 归一为占位符，便于表格阅读。"""
    if value is None:
        return "—"
    text = str(value).strip()
    return text if text else "—"


def _apply_font(run, font_name: str, size: float = 10.5, bold: bool = False) -> None:
    """设置一段文字的中英文字体、字号与加粗。"""
    run.font.name = "Calibri"
    run.font.size = Pt(size)
    run.font.bold = bold
    run._element.rPr.rFonts.set(qn("w:eastAsia"), font_name)


def _new_document() -> Document:
    """新建文档并统一正文默认字体。"""
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    return doc


def _add_title(doc: Document, text: str) -> None:
    """一级标题。"""
    paragraph = doc.add_heading(level=1)
    run = paragraph.add_run(text)
    _apply_font(run, HEAD_FONT, size=16, bold=True)


def _add_heading(doc: Document, text: str) -> None:
    """二级小节标题。"""
    paragraph = doc.add_heading(level=2)
    run = paragraph.add_run(text)
    _apply_font(run, HEAD_FONT, size=13, bold=True)


def _add_paragraph(doc: Document, text: str, bold: bool = False) -> None:
    """普通正文段落。"""
    paragraph = doc.add_paragraph()
    run = paragraph.add_run(text)
    _apply_font(run, BODY_FONT, size=10.5, bold=bold)


def _add_table(doc: Document, headers: List[str], rows: List[List[str]]) -> None:
    """带网格线的表格；表头加粗居中，内容逐格写入。"""
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    header_cells = table.rows[0].cells
    for index, header in enumerate(headers):
        header_cells[index].text = ""
        run = header_cells[index].paragraphs[0].add_run(header)
        _apply_font(run, HEAD_FONT, size=10, bold=True)
    for row in rows:
        cells = table.add_row().cells
        for index, value in enumerate(row):
            cells[index].text = ""
            run = cells[index].paragraphs[0].add_run(_text(value))
            _apply_font(run, BODY_FONT, size=10)


def _add_ai_section(doc: Document, issues: List[AuditIssue], source_name: str, ai_result) -> None:
    """追加 AI 整改建议段；模型不可用时回退本地规则摘要。

    ``ai_result`` 由调用方预先算好：来源追踪段也要标注模型，避免重复请求同一家模型。
    """
    if ai_result.available:
        _add_heading(doc, "AI 整改建议")
        _add_paragraph(doc, f"模型：{ai_result.provider}")
        # 主用失败切到备选时，把切换原因留在报告里，便于判断这段文字出自哪家模型。
        if ai_result.note:
            _add_paragraph(doc, f"说明：{ai_result.note}")
    else:
        _add_heading(doc, "本地规则摘要（模型未接入或调用失败）")
        _add_paragraph(doc, f"状态：{ai_result.provider}")
        if ai_result.error:
            _add_paragraph(doc, f"说明：{ai_result.error}")
    # 模型按固定格式返回「结论概览 + Markdown 表格」：文字走段落，表格转成真实表格，
    # 这样待确认清单在 Word 里能按列读，不必把表格挤成一行行文字。
    for segment in split_summary(ai_result.summary or ""):
        if segment[0] == "table":
            _add_table(doc, segment[1], segment[2])
        else:
            _add_paragraph(doc, segment[1])


def build_audit_docx(items: List[BomItem], issues: List[AuditIssue], source_name: str = "",
                     supply_status: str = "") -> Document:
    """生成单工程物料审计 Word 文档。"""
    counts = summarize_issues(issues)
    # 模型只调用一次：来源追踪段与 AI 段共用同一结果，不做重复计费。
    ai_result = ai_adapter.summarize_issues(issues, source_name, items) if issues else None
    doc = _new_document()
    _add_title(doc, "EasyBOM 物料审计报告")

    if source_name:
        _add_paragraph(doc, f"工程/BOM：{_text(source_name)}")
    _add_paragraph(doc, f"物料行数：{len(items)}")
    _add_paragraph(
        doc,
        f"Error：{counts['Error']}，Warning：{counts['Warning']}，Info：{counts['Info']}",
    )
    if supply_status:
        _add_paragraph(doc, _text(supply_status))
    model_line = ai_result.provider if ai_result is not None else "未调用（无问题命中）"
    for line in provenance_lines("", model_line):
        _add_paragraph(doc, line[2:] if line.startswith("- ") else line)

    if not issues:
        _add_heading(doc, "审计结果")
        _add_paragraph(doc, "未发现规则命中的问题，仍建议人工复核关键料号与封装。")
        return doc

    # 物料明细表
    _add_heading(doc, "物料明细")
    headers = ["位号", "分类", "备注/型号", "参数值", "封装", "制造商料号", "供应商料号", "数量"]
    rows: List[List[str]] = []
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
    _add_table(doc, headers, rows)

    # 问题清单：按规则分组聚合，级别、位号汇总、代表问题、兜底建议分行排版
    _add_heading(doc, "问题清单")
    for group in group_issues(issues):
        refs = ", ".join(group.designators) or "—"
        location = (f"；行号 {', '.join(str(n) for n in group.row_numbers)}"
                    if group.row_numbers else "")
        _add_paragraph(doc, f"[{group.level}] {group.rule}（{group.count} 条）", bold=True)
        _add_paragraph(doc, f"位号：{refs}")
        _add_paragraph(doc, f"问题：{group.messages[0]}{location}")
        if len(group.messages) > 1:
            _add_paragraph(doc, f"另有 {len(group.messages) - 1} 条同类问题，参数/位号见物料明细。")
        _add_paragraph(doc, f"规则兜底建议：{group.suggestion}")

    _add_ai_section(doc, issues, source_name, ai_result)
    return doc


def build_merge_docx(merged: List[MergedItem], source_files: List[str]) -> Document:
    """生成多板归并汇总 Word 文档。"""
    stats = category_statistics(merged)
    doc = _new_document()
    _add_title(doc, "EasyBOM 多板汇总报告")
    _add_paragraph(doc, f"来源工程：{', '.join(source_files) if source_files else '—'}")
    _add_paragraph(doc, f"归并后物料种类：{len(merged)}")
    for line in provenance_lines("、".join(source_files), with_rules=False):
        _add_paragraph(doc, line[2:] if line.startswith("- ") else line)

    _add_heading(doc, "分类统计")
    for category, stat in stats.items():
        cost = "—" if stat["cost"] == 0 else f"{stat['cost']:.2f}"
        _add_paragraph(
            doc,
            f"{category}：{int(stat['lines'])} 类，用量 {stat['quantity']:.0f}，估算金额 {cost}",
        )

    _add_heading(doc, "归并清单")
    headers = ["分类", "参数值", "封装", "料号", "位号", "数量", "来源"]
    rows: List[List[str]] = []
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
    _add_table(doc, headers, rows)
    return doc


def _diff_item_line(item: BomItem) -> str:
    """新增/删除条目统一描述行。"""
    refs = ", ".join(item.designators) or "—"
    return f"{refs}：{item.value or '—'} / {item.footprint or '无封装'} / {item.mpn or '无料号'}"


def build_diff_docx(result: DiffResult, old_name: str, new_name: str) -> Document:
    """生成两版 BOM 改版对比 Word 文档。"""
    doc = _new_document()
    _add_title(doc, "EasyBOM 改版对比报告")
    _add_paragraph(doc, f"旧版本：{_text(old_name)}")
    _add_paragraph(doc, f"新版本：{_text(new_name)}")
    _add_paragraph(doc, f"新增物料：{len(result.added_items)}")
    _add_paragraph(doc, f"删除物料：{len(result.removed_items)}")
    _add_paragraph(doc, f"变更物料：{len(result.changed_items)}")
    risk_counts = result.risk_counts()
    _add_paragraph(
        doc,
        f"风险项：高风险 {risk_counts['高风险']}，中风险 {risk_counts['中风险']}，提示 {risk_counts['提示']}",
    )
    for line in provenance_lines(f"{old_name} → {new_name}", with_rules=False):
        _add_paragraph(doc, line[2:] if line.startswith("- ") else line)

    # 高风险变化前置：评审先看需要人工复核的项，再看增删明细。
    _add_heading(doc, "高风险变化")
    risky = [r for r in result.risks if r["level"] in ("高风险", "中风险")]
    if risky:
        for risk in risky:
            refs = ", ".join(risk["designators"]) or "—"
            _add_paragraph(doc, f"[{risk['level']}] {refs}：{risk['reason']}")
    else:
        _add_paragraph(doc, "无高风险或中风险变化")

    _add_heading(doc, "新增")
    if result.added_items:
        for item in result.added_items:
            _add_paragraph(doc, _diff_item_line(item))
    else:
        _add_paragraph(doc, "无")

    _add_heading(doc, "删除")
    if result.removed_items:
        for item in result.removed_items:
            _add_paragraph(doc, _diff_item_line(item))
    else:
        _add_paragraph(doc, "无")

    _add_heading(doc, "变更")
    if result.changed_items:
        for change in result.changed_items:
            refs = ", ".join(change["designators"]) or "—"
            _add_paragraph(doc, refs, bold=True)
            for text in change["changes"]:
                _add_paragraph(doc, text)
            if change["added_designators"]:
                _add_paragraph(doc, f"新增位号：{', '.join(change['added_designators'])}")
            if change["removed_designators"]:
                _add_paragraph(doc, f"删除位号：{', '.join(change['removed_designators'])}")
    else:
        _add_paragraph(doc, "无")
    return doc
