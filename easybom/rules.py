"""BOM 审计规则。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Tuple

from .model import BomItem

DESIGNATOR_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
PLACEHOLDER_RE = re.compile(r"^\{.*!.*\}$|manufacturer\s*part\s*!", re.IGNORECASE)


@dataclass
class AuditIssue:
    level: str
    rule: str
    designators: List[str]
    message: str
    suggestion: str
    source_file: str = ""
    row_number: int = 0


def _designator_prefix(designator: str) -> Tuple[str, int] | None:
    match = DESIGNATOR_RE.match(designator)
    if not match:
        return None
    return match.group(1).upper(), int(match.group(2))


def _is_placeholder(text: str) -> bool:
    """识别 EDA 未回填的模板占位料号/参数。"""
    return bool(text and PLACEHOLDER_RE.search(text))


def _normalize_value(text: str) -> str:
    """用于 Comment/Value 粗比对的归一化文本。"""
    return re.sub(r"\s+", "", text.lower().replace("Ω", "ohm"))


def audit_items(items: List[BomItem]) -> List[AuditIssue]:
    """对 BOM 行执行规则审计，返回问题列表。"""
    issues: List[AuditIssue] = []
    seen_designators: Dict[str, BomItem] = {}
    prefix_numbers: Dict[str, List[int]] = {}

    for item in items:
        refs = item.designators

        if item.quantity is not None and item.quantity <= 0:
            issues.append(AuditIssue(
                level="Error",
                rule="quantity_invalid",
                designators=refs,
                message=f"数量为空或非正数：{item.quantity}",
                suggestion="检查 BOM 数量列，确认器件用量。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.mpn and not item.supplier_pn and not item.value and not item.comment:
            issues.append(AuditIssue(
                level="Error",
                rule="missing_purchase_info",
                designators=refs,
                message="缺少料号、供应商料号和参数值，可能无法采购核对。",
                suggestion="补充制造商料号、供应商料号或清晰参数值。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if _is_placeholder(item.mpn) or _is_placeholder(item.comment) or _is_placeholder(item.value):
            issues.append(AuditIssue(
                level="Warning",
                rule="unresolved_placeholder",
                designators=refs,
                message="字段中仍带有未回填的模板占位标记，不能作为有效料号或参数。",
                suggestion="在 EDA 中回填真实制造商料号/参数后再导出 BOM。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.mpn and (item.value or item.comment):
            issues.append(AuditIssue(
                level="Warning",
                rule="missing_manufacturer_pn",
                designators=refs,
                message="缺少制造商料号；当前只能按参数和封装核对。",
                suggestion="补充制造商料号，便于替代料和采购复核。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.supplier_pn and item.mpn:
            issues.append(AuditIssue(
                level="Info",
                rule="missing_supplier_pn",
                designators=refs,
                message="缺少供应商料号；采购下单前仍需核对商城编号。",
                suggestion="补充供应商料号或在采购清单中人工确认。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.footprint:
            issues.append(AuditIssue(
                level="Warning",
                rule="missing_footprint",
                designators=refs,
                message="缺少封装信息。",
                suggestion="补充封装，避免贴片焊接或装配核对出错。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.value and not item.comment:
            issues.append(AuditIssue(
                level="Warning",
                rule="missing_value",
                designators=refs,
                message="参数值为空。",
                suggestion="补充阻值、容值、型号或其他可识别参数。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if item.comment and item.value and _normalize_value(item.comment) != _normalize_value(item.value):
            issues.append(AuditIssue(
                level="Warning",
                rule="comment_value_mismatch",
                designators=refs,
                message=f"备注/型号为 `{item.comment}`，参数值为 `{item.value}`，两者不一致。",
                suggestion="确认哪一列是采购参数，避免电阻容值或型号填写错位。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.category:
            issues.append(AuditIssue(
                level="Info",
                rule="missing_category",
                designators=refs,
                message="未识别到器件分类。",
                suggestion="可补充分类，便于多板汇总统计。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        for designator in refs:
            if designator in seen_designators:
                previous = seen_designators[designator]
                issues.append(AuditIssue(
                    level="Error",
                    rule="duplicate_designator",
                    designators=[designator],
                    message=f"位号 {designator} 重复出现。",
                    suggestion="合并重复行或修正位号，避免贴片重复投料。",
                    source_file=item.source_file,
                    row_number=item.row_number,
                ))
            else:
                seen_designators[designator] = item

            parsed = _designator_prefix(designator)
            if parsed:
                prefix, number = parsed
                prefix_numbers.setdefault(prefix, []).append(number)

    for prefix, numbers in prefix_numbers.items():
        if len(numbers) < 3:
            continue
        missing = sorted(set(range(min(numbers), max(numbers) + 1)) - set(numbers))
        if missing:
            issues.append(AuditIssue(
                level="Warning",
                rule="designator_gap",
                designators=[f"{prefix}{n}" for n in missing[:10]],
                message=f"{prefix} 系列位号存在跳号：{', '.join(f'{prefix}{n}' for n in missing[:10])}。",
                suggestion="确认是删除器件后未改位号，还是 BOM 漏料。",
            ))

    issues.sort(key=lambda issue: ({"Error": 0, "Warning": 1, "Info": 2}.get(issue.level, 3), issue.rule))
    return issues


def summarize_issues(issues: List[AuditIssue]) -> Dict[str, int]:
    return {
        "Error": sum(i.level == "Error" for i in issues),
        "Warning": sum(i.level == "Warning" for i in issues),
        "Info": sum(i.level == "Info" for i in issues),
    }
