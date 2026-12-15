"""中文报告生成。"""
from __future__ import annotations

from datetime import datetime
from typing import List

from . import ai as ai_adapter
from .diff import DiffResult
from .model import BomItem
from .rules import AuditIssue, group_issues, ruleset_info, summarize_issues
from .summary import MergedItem, category_statistics


def _format_quantity(quantity: object) -> str:
    if quantity is None:
        return "—"
    try:
        return f"{quantity:g}"
    except (TypeError, ValueError):
        return str(quantity)


def provenance_lines(input_desc: str, model_line: str = "", with_rules: bool = True) -> List[str]:
    """报告来源追踪：生成时间、规则集版本、输入文件、模型状态。

    目的是让读报告的人能回答“这份结论是怎么来的、能不能复现”，
    因此无论是否接入模型都照实记录，不省略。
    """
    lines = [f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"]
    if with_rules:
        lines.append(f"- 规则集：EasyBOM {ruleset_info()}")
    if input_desc:
        lines.append(f"- 输入：{input_desc}")
    if model_line:
        lines.append(f"- 模型：{model_line}")
    return lines


def audit_report(items: List[BomItem], issues: List[AuditIssue], source_name: str = "",
                 supply_status: str = "") -> str:
    counts = summarize_issues(issues)
    # 模型先调用一次：来源追踪段要写清这段解读出自哪家模型，正文再复用同一结果。
    ai_result = ai_adapter.summarize_issues(issues, source_name, items) if issues else None
    lines = ["# EasyBOM 物料审计报告", ""]
    if source_name:
        lines.append(f"- 工程/BOM：`{source_name}`")
    lines.extend([
        f"- 物料行数：{len(items)}",
        f"- Error：{counts['Error']}，Warning：{counts['Warning']}，Info：{counts['Info']}",
    ])
    # 如实标注供应链校验是否启用：未接入商城接口时明确写"未启用"，避免读者误以为已核对库存与停产。
    if supply_status:
        lines.append(f"- {supply_status}")
    if ai_result is not None:
        lines.extend(provenance_lines("", ai_result.provider))
    else:
        lines.extend(provenance_lines("", "未调用（无问题命中）"))
    lines.append("")

    if not issues:
        lines.append("## 审计结果")
        lines.append("未发现规则命中的问题，仍建议人工复核关键料号与封装。")
        return "\n".join(lines)

    lines.append("## 物料明细")
    lines.append("| 位号 | 分类 | 备注/型号 | 参数值 | 封装 | 制造商料号 | 供应商料号 | 数量 |")
    lines.append("|---|---|---|---|---|---|---|---:|")
    for item in items:
        lines.append(
            f"| {item.designator_text or '—'} | {item.category or '—'} | "
            f"{(item.comment or '—').replace('|', '/')} | {(item.value or '—').replace('|', '/')} | "
            f"{(item.footprint or '—').replace('|', '/')} | {item.mpn or '—'} | "
            f"{item.supplier_pn or '—'} | {_format_quantity(item.quantity)} |"
        )
    lines.append("")

    lines.append("## 问题清单")
    for group in group_issues(issues):
        refs = ", ".join(group.designators) or "—"
        location = (f"；行号 {', '.join(str(n) for n in group.row_numbers)}"
                    if group.row_numbers else "")
        lines.append(f"### [{group.level}] {group.rule}（{group.count} 条）")
        lines.append(f"- 位号：{refs}")
        lines.append(f"- 问题：{group.messages[0]}{location}")
        if len(group.messages) > 1:
            lines.append(f"- 另有 {len(group.messages) - 1} 条同类问题，具体参数/位号见物料明细。")
        lines.append(f"- 规则兜底建议：{group.suggestion}")
        lines.append("")

    # 可选模型解读：整改建议由接入的大模型（DeepSeek）归纳；未配置或调用失败时回退本地规则摘要，不阻断报告。
    if ai_result is not None and ai_result.available:
        lines.append("## AI 整改建议")
        lines.append(f"- 模型：{ai_result.provider}")
        # 主用失败切到备选时，把切换原因留在报告里，便于判断这段文字出自哪家模型。
        if ai_result.note:
            lines.append(f"- 说明：{ai_result.note}")
        lines.append(ai_result.summary)
    elif ai_result is not None:
        lines.append("## 本地规则摘要（模型未接入或调用失败）")
        lines.append(f"- 状态：{ai_result.provider}")
        if ai_result.error:
            lines.append(f"- 说明：{ai_result.error}")
        lines.append(ai_result.summary)
    return "\n".join(lines)


def merge_report(merged: List[MergedItem], source_files: List[str]) -> str:
    stats = category_statistics(merged)
    lines = ["# EasyBOM 多板汇总报告", ""]
    lines.append(f"- 来源工程：{', '.join(source_files) if source_files else '—'}")
    lines.append(f"- 归并后物料种类：{len(merged)}")
    # 归并不跑审计规则，因此只记生成时间与输入，不标规则集，避免误导。
    lines.extend(provenance_lines("、".join(source_files), with_rules=False))
    lines.append("")
    lines.append("## 分类统计")
    for category, stat in stats.items():
        cost = "—" if stat["cost"] == 0 else f"{stat['cost']:.2f}"
        lines.append(f"- {category}：{int(stat['lines'])} 类，用量 {stat['quantity']:.0f}，估算金额 {cost}")
    lines.append("")
    lines.append("## 归并清单")
    lines.append("| 分类 | 参数值 | 封装 | 料号 | 位号 | 数量 | 来源 |")
    lines.append("|---|---|---|---|---|---:|---|")
    for item in merged:
        lines.append(
            f"| {item.category or '—'} | {item.value or '—'} | {item.footprint or '—'} | "
            f"{item.mpn or '—'} | {', '.join(item.designators) or '—'} | {item.quantity:.0f} | "
            f"{', '.join(item.source_files) or '—'} |"
        )
    return "\n".join(lines)


def diff_report(result: DiffResult, old_name: str, new_name: str) -> str:
    counts = result.risk_counts()
    lines = ["# EasyBOM 改版对比报告", "", f"- 旧版本：`{old_name}`", f"- 新版本：`{new_name}`", ""]
    lines.append(f"- 新增物料：{len(result.added_items)}")
    lines.append(f"- 删除物料：{len(result.removed_items)}")
    lines.append(f"- 变更物料：{len(result.changed_items)}")
    lines.append(
        f"- 风险项：高风险 {counts['高风险']}，中风险 {counts['中风险']}，提示 {counts['提示']}"
    )
    lines.extend(provenance_lines(f"{old_name} → {new_name}", with_rules=False))
    lines.append("")

    # 高风险变化放在最前面：评审时先看这些，再看增删明细。
    lines.append("## 高风险变化")
    risky = [r for r in result.risks if r["level"] in ("高风险", "中风险")]
    if risky:
        for risk in risky:
            refs = ", ".join(risk["designators"]) or "—"
            lines.append(f"- **{risk['level']}** {refs}：{risk['reason']}")
    else:
        lines.append("- 无高风险或中风险变化")
    lines.append("")

    lines.append("## 新增")
    if result.added_items:
        for item in result.added_items:
            lines.append(f"- {', '.join(item.designators) or '—'}：{item.value} / {item.footprint or '无封装'} / {item.mpn or '无料号'}")
    else:
        lines.append("- 无")

    lines.append("")
    lines.append("## 删除")
    if result.removed_items:
        for item in result.removed_items:
            lines.append(f"- {', '.join(item.designators) or '—'}：{item.value} / {item.footprint or '无封装'} / {item.mpn or '无料号'}")
    else:
        lines.append("- 无")

    lines.append("")
    lines.append("## 变更")
    if result.changed_items:
        for change in result.changed_items:
            refs = ", ".join(change["designators"]) or "—"
            lines.append(f"### {refs}")
            for text in change["changes"]:
                lines.append(f"- {text}")
            if change["added_designators"]:
                lines.append(f"- 新增位号：{', '.join(change['added_designators'])}")
            if change["removed_designators"]:
                lines.append(f"- 删除位号：{', '.join(change['removed_designators'])}")
    else:
        lines.append("- 无")
    return "\n".join(lines)
