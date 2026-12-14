"""BOM 审计规则。"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Tuple

from .model import PREFIX_CATEGORY, BomItem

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


def _prefix_category(designator: str) -> str:
    """按位号字母前缀推断分类；前缀未登记时返回空串。"""
    match = re.match(r"^([A-Za-z]+)", designator)
    if not match:
        return ""
    return PREFIX_CATEGORY.get(match.group(1).upper(), "")


def _normalize_footprint(footprint: str) -> str:
    """封装归一化：去空白小写，并去掉平台给同封装追加的 `_序号` 后缀。"""
    base = _normalize_value(footprint)
    return re.sub(r"_\d+$", "", base)


def _footprint_family(footprint: str) -> str:
    """取封装主类型（按 -/_ 切分的首段），忽略长宽尺寸与平台序号后缀。"""
    base = _normalize_footprint(footprint)
    return re.split(r"[-_]", base)[0]


def _keyword_category(comment: str, value: str) -> str:
    """按名称/参数里的关键词和单位推断分类；推断不出返回空串。"""
    text = f"{comment} {value}".lower()
    # 先剔除频率单位（MHz/kHz/GHz），避免 MHz 里的 mH 被误判为电感。
    text = re.sub(r"\d\s*(m|k|g)\s*hz", " ", text)
    if "buzzer" in text or "蜂鸣" in text:
        return "蜂鸣器"
    if "led" in text or "发光" in text:
        return "发光二极管"
    if "switch" in text or "按键" in text or "开关" in text:
        return "按键/开关"
    if "connector" in text or "排针" in text or "header" in text:
        return "连接器/排针"
    if re.search(r"\d\s*(k|m|u|µ)?\s*Ω", text) or "电阻" in text:
        return "电阻"
    if re.search(r"\d\s*(u|µ|n|p)\s*f", text) or "电容" in text:
        return "电容"
    if re.search(r"\d\s*(u|n|m)\s*h", text) or "电感" in text:
        return "电感"
    return ""


def audit_items(items: List[BomItem]) -> List[AuditIssue]:
    """对 BOM 行执行规则审计，返回问题列表。"""
    issues: List[AuditIssue] = []
    seen_designators: Dict[str, BomItem] = {}
    prefix_numbers: Dict[str, List[int]] = {}
    mpn_groups: Dict[str, List[BomItem]] = defaultdict(list)

    for item in items:
        refs = item.designators

        if item.mpn:
            mpn_groups[item.mpn.strip().upper()].append(item)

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

        # 数量列填了内容但解析不出数字（区别于真正留空），避免被静默当成空数量。
        if item.quantity is None and item.quantity_raw:
            issues.append(AuditIssue(
                level="Warning",
                rule="quantity_unparseable",
                designators=refs,
                message=f"数量列填写为 `{item.quantity_raw}`，无法识别为数字。",
                suggestion="把数量改为纯数字（如 3），去掉文字或异常后缀后再导出 BOM。",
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

        if (item.quantity is not None and refs
                and float(item.quantity).is_integer()
                and int(item.quantity) != len(refs)):
            issues.append(AuditIssue(
                level="Warning",
                rule="quantity_ref_mismatch",
                designators=list(refs),
                message=f"数量 {int(item.quantity)} 与位号个数 {len(refs)} 不一致。",
                suggestion="核对采购数量与位号清单：补齐遗漏位号或修正数量；多位号物料的数量应等于位号数。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if refs:
            prefix_cat = _prefix_category(refs[0])
            keyword_cat = _keyword_category(item.comment, item.value)
            if prefix_cat and keyword_cat and prefix_cat != keyword_cat:
                issues.append(AuditIssue(
                    level="Info",
                    rule="designator_prefix_mismatch",
                    designators=list(refs),
                    message=f"位号前缀归入「{prefix_cat}」，但参数/名称指向「{keyword_cat}」。",
                    suggestion="核对器件类别与位号前缀是否用错（例如电感误用 U 前缀），必要时在 EDA 中改位号。",
                    source_file=item.source_file,
                    row_number=item.row_number,
                ))

        for designator in refs:
            if designator and (designator.isdigit() or re.search(r"[^A-Za-z0-9_]", designator)):
                issues.append(AuditIssue(
                    level="Warning",
                    rule="invalid_designator",
                    designators=[designator],
                    message=f"位号 `{designator}` 格式不规范（应为字母前缀加数字，如 R1；允许下划线接口标识）。",
                    suggestion="按位号规范重命名器件，避免导出后无法与位号清单匹配。",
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
            missing_refs = [f"{prefix}{n}" for n in missing]
            issues.append(AuditIssue(
                level="Warning",
                rule="designator_gap",
                designators=missing_refs,
                message=f"{prefix} 系列位号存在跳号：{', '.join(missing_refs)}。",
                suggestion="确认是删除器件后未改位号，还是 BOM 漏料。",
            ))

    for mpn, group in mpn_groups.items():
        if len(group) < 2:
            continue
        designators = sorted({d for g in group for d in g.designators})
        families = {_footprint_family(g.footprint) for g in group}
        if len(families) == 1:
            issues.append(AuditIssue(
                level="Info",
                rule="duplicate_part_row",
                designators=designators,
                message=f"料号 {mpn} 拆成 {len(group)} 行，参数与封装相同，可合并。",
                suggestion="将相同料号、参数、封装的多行位号合并到一行，便于多板汇总与采购。",
                source_file=group[0].source_file,
                row_number=group[0].row_number,
            ))
        else:
            issues.append(AuditIssue(
                level="Warning",
                rule="mpn_conflict",
                designators=designators,
                message=f"料号 {mpn} 出现在参数或封装不同的多行中，存在料号/参数冲突。",
                suggestion="逐行核对该料号对应的参数与封装，排除料号填错或重复挂料。",
                source_file=group[0].source_file,
                row_number=group[0].row_number,
            ))

    issues.sort(key=lambda issue: ({"Error": 0, "Warning": 1, "Info": 2}.get(issue.level, 3), issue.rule))
    return issues


def summarize_issues(issues: List[AuditIssue]) -> Dict[str, int]:
    return {
        "Error": sum(i.level == "Error" for i in issues),
        "Warning": sum(i.level == "Warning" for i in issues),
        "Info": sum(i.level == "Info" for i in issues),
    }


@dataclass
class IssueGroup:
    """同一规则命中的多条问题聚合后的展示单元。"""

    rule: str
    level: str
    count: int
    designators: List[str]
    messages: List[str]
    suggestion: str
    row_numbers: List[int]


def _natural_ref_key(ref: str) -> Tuple[str, int, str]:
    """位号自然排序键：按字母前缀、数字数值、余下后缀排序，避免 R11 排在 R2 前。"""
    match = re.match(r"^([A-Za-z]+)(\d+)(.*)$", ref)
    if match:
        return match.group(1).upper(), int(match.group(2)), match.group(3)
    return ref.upper(), 0, ""


def group_issues(issues: List[AuditIssue]) -> List[IssueGroup]:
    """按规则分组聚合问题：位号、行号去重汇总，消息去重保留代表项，顺序沿用级别/规则排序。"""
    groups: List[IssueGroup] = []
    index: Dict[str, IssueGroup] = {}
    for issue in issues:
        group = index.get(issue.rule)
        if group is None:
            group = IssueGroup(
                rule=issue.rule,
                level=issue.level,
                count=0,
                designators=[],
                messages=[],
                suggestion=issue.suggestion,
                row_numbers=[],
            )
            index[issue.rule] = group
            groups.append(group)
        group.count += 1
        for ref in issue.designators:
            if ref not in group.designators:
                group.designators.append(ref)
        if issue.message not in group.messages:
            group.messages.append(issue.message)
        if issue.row_number and issue.row_number not in group.row_numbers:
            group.row_numbers.append(issue.row_number)

    for group in groups:
        group.designators.sort(key=_natural_ref_key)
        group.row_numbers.sort()
    return groups
