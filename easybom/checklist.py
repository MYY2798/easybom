"""采购核对表导出。

表格给采购/硬件同事看，不是给规则引擎看，所以：
- 规则名用中文（括号内附规则键，便于和审计报告对照）；
- 空单元格统一写“—”，避免留白被当成“没问题”；
- 列顺序按核对动作排：先看位号与数量，再看是什么料，最后看要确认什么。
"""
from __future__ import annotations

import csv
from io import StringIO
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .model import BomItem
from .rules import AuditIssue, rule_action, rule_title

CHECKLIST_HEADERS = [
    "序号",
    "位号",
    "数量",
    "分类",
    "参数值",
    "封装",
    "制造商",
    "制造商料号",
    "供应商料号",
    "最高等级",
    "待确认项",
    "建议动作",
    "原始行号",
    "来源文件",
]

# 等级排序与中文显示：核对表按可读性优先，平台内部仍用 Error/Warning/Info。
_LEVEL_ORDER = {"Error": 0, "Warning": 1, "Info": 2}
_LEVEL_LABEL = {"Error": "错误", "Warning": "警告", "Info": "提示"}

EMPTY = "—"


def _cell(value: object) -> str:
    """空值统一占位符，避免 Excel 里一片空白分不清“没填”和“不用填”。"""
    if value is None:
        return EMPTY
    text = str(value).strip()
    return text if text else EMPTY


def _row(index: int, item: BomItem, pending: str = EMPTY, level: str = EMPTY,
         actions: str = EMPTY) -> List[str]:
    return [
        str(index),
        ", ".join(item.designators) or EMPTY,
        EMPTY if item.quantity is None else f"{item.quantity:g}",
        _cell(item.category),
        _cell(item.value),
        _cell(item.footprint),
        _cell(item.manufacturer),
        _cell(item.mpn),
        _cell(item.supplier_pn),
        level,
        pending,
        actions,
        str(item.row_number) if item.row_number else EMPTY,
        _cell(item.source_file),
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


def _pending_text(rules: Set[str]) -> str:
    """待确认项写成「中文名（规则键）」并按中文名排序，便于阅读与筛选。"""
    if not rules:
        return EMPTY
    return "；".join(f"{rule_title(rule)}（{rule}）" for rule in sorted(rules, key=rule_title))


def _action_text(rules: Set[str]) -> str:
    """建议动作：只保留动作本身，不重复规则名；多条规则给出相同动作时去重。

    顺序跟待确认项一致（按中文规则名排序），读起来左边是问题、右边是动作，能一一对上。
    """
    if not rules:
        return EMPTY
    actions: List[str] = []
    for rule in sorted(rules, key=rule_title):
        action = rule_action(rule)
        if action and action not in actions:
            actions.append(action)
    return "；".join(actions) if actions else EMPTY


def build_checklist_csv(items: List[BomItem], issues: Optional[Sequence[AuditIssue]] = None) -> str:
    """生成 UTF-8 BOM 的采购核对表 CSV，便于 Excel 直接打开。

    传入 ``issues`` 时填写「最高等级 / 待确认项」；不传则两列写占位符，其余列一致。
    """
    rules_by_ref, level_by_ref = _issue_index(issues or [])
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CHECKLIST_HEADERS)
    for index, item in enumerate(items, start=1):
        rules: Set[str] = set()
        level = ""
        for ref in item.designators:
            rules |= rules_by_ref.get(ref, set())
            ref_level = level_by_ref.get(ref, "")
            if ref_level and (
                not level or _LEVEL_ORDER.get(ref_level, 9) < _LEVEL_ORDER.get(level, 9)
            ):
                level = ref_level
        writer.writerow(
            _row(index, item, _pending_text(rules), _LEVEL_LABEL.get(level, EMPTY),
                 _action_text(rules))
        )
    return "\ufeff" + buffer.getvalue()