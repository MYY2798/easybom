"""采购核对表导出。"""
from __future__ import annotations

import csv
from io import StringIO
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .model import BomItem
from .rules import AuditIssue

CHECKLIST_HEADERS = [
    "位号",
    "分类",
    "备注/型号",
    "参数值",
    "封装",
    "制造商",
    "制造商料号",
    "供应商料号",
    "数量",
    "来源文件",
    # 以下三列给出审计结论，让核对表同时作为“待办清单”使用：
    "待确认项",
    "最高等级",
    "行号",
]

# 等级排序：核对表只显示该行最严重的一级，避免采购同事逐条读规则。
_LEVEL_ORDER = {"Error": 0, "Warning": 1, "Info": 2}


def _row(item: BomItem, pending: str = "", level: str = "") -> List[str]:
    return [
        ", ".join(item.designators),
        item.category,
        item.comment,
        item.value,
        item.footprint,
        item.manufacturer,
        item.mpn,
        item.supplier_pn,
        "" if item.quantity is None else f"{item.quantity:g}",
        item.source_file,
        pending,
        level,
        "" if not item.row_number else str(item.row_number),
    ]


def _issue_index(issues: Sequence[AuditIssue]) -> Tuple[Dict[str, Set[str]], Dict[str, str]]:
    """把问题按位号索引成 (位号 -> 规则名集合, 位号 -> 最高等级)。

    没有位号的问题（如整表级统计）不落到具体行上，避免误导。
    """
    rules_by_ref: Dict[str, Set[str]] = {}
    level_by_ref: Dict[str, str] = {}
    for issue in issues:
        for ref in issue.designators or []:
            rules_by_ref.setdefault(ref, set()).add(issue.rule)
            current = level_by_ref.get(ref)
            if current is None or _LEVEL_ORDER.get(issue.level, 9) < _LEVEL_ORDER.get(current, 9):
                level_by_ref[ref] = issue.level
    return rules_by_ref, level_by_ref


def build_checklist_csv(items: List[BomItem], issues: Optional[Sequence[AuditIssue]] = None) -> str:
    """生成 UTF-8 BOM 的采购核对表 CSV，便于 Excel 直接打开。

    传入 ``issues`` 时追加待确认项与最高等级两列；不传则与旧版列一致（多一列空行号）。
    """
    rules_by_ref, level_by_ref = _issue_index(issues or [])
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CHECKLIST_HEADERS)
    for item in items:
        rules: Set[str] = set()
        level = ""
        for ref in item.designators:
            rules |= rules_by_ref.get(ref, set())
            ref_level = level_by_ref.get(ref, "")
            if ref_level and (
                not level or _LEVEL_ORDER.get(ref_level, 9) < _LEVEL_ORDER.get(level, 9)
            ):
                level = ref_level
        writer.writerow(_row(item, "、".join(sorted(rules)), level))
    return "\ufeff" + buffer.getvalue()