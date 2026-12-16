"""一键修复建议与修订 BOM 导出。

设计原则：
- **可自动修的才自动**：只做确定性、可回滚的字段修正（如补推断出的分类、
  把 ``2pcs`` 这类数量规整成数字）；牵涉选型/重命名的只列为人工待办。
- **修订 BOM 不改动 EDA 工程**：导出一份标准列 CSV，用户核对后可重新拖回审计，
  或在 EDA 中按修订结果自行修改，避免工具偷偷改原理图。
"""
from __future__ import annotations

import copy
import csv
import re
from datetime import datetime
from io import StringIO
from typing import Any, Dict, List

from .model import BomItem, infer_category, parse_quantity
from .rules import rule_action, rule_title

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
FIXED_BOM_HEADERS = [
    "位号", "备注", "值", "封装", "数量", "制造商", "制造商料号",
    "供应商料号", "分类", "装配状态", "替代料",
]


def _loose_quantity(raw: str) -> float | None:
    """从 ``2pcs`` / ``10 个`` / ``1,000`` 之类文本里提取可用正数；做不到返回 None。"""
    text = (raw or "").replace(",", "").strip()
    if not text:
        return None
    parsed = parse_quantity(text)
    if parsed is not None and parsed >= 0:
        return parsed
    match = _NUM_RE.search(text)
    if not match:
        return None
    try:
        value = float(match.group(0))
    except ValueError:
        return None
    if value < 0 or value == 0:
        return None
    # 带小数但只有一个位号时通常不代表真实用量；只在结果是整数或 0.5 步进时接受
    if value != int(value) and abs(value * 2 - round(value * 2)) > 1e-9:
        return None
    return value


def build_fix_plan(items: List[BomItem], issues: List[Dict[str, Any]] | List[Any]) -> Dict[str, Any]:
    """根据审计问题生成修复计划。

    ``issues`` 可以是从 ``payload["issues"]`` 来的 dict 列表，也可以是 AuditIssue 列表。
    返回结构既给页面展示，也包含内部 ``index`` 供修订 BOM 应用补丁。
    """
    actions: List[Dict[str, Any]] = []
    seen_manual = set()
    for issue in issues:
        if isinstance(issue, dict):
            rule = str(issue.get("rule") or "")
            level = str(issue.get("level") or "Info")
            refs = list(issue.get("designators") or [])
            row = int(issue.get("row") or 0)
            message = str(issue.get("message") or "")
        else:
            rule = str(getattr(issue, "rule", "") or "")
            level = str(getattr(issue, "level", "Info") or "Info")
            refs = list(getattr(issue, "designators", None) or [])
            row = int(getattr(issue, "row_number", 0) or 0)
            message = str(getattr(issue, "message", "") or "")
        if rule.startswith("pack:"):
            # 规则包提示给建议，但文本类规范不自动改字段
            pass

        # 找到本问题对应的 BOM 行（按行号，其次按位号匹配）
        idx = None
        for j, item in enumerate(items):
            if row and item.row_number == row:
                # 位号有交集优先，避免同 row_number 多文件冲突
                if not refs or set(refs) & set(item.designators):
                    idx = j
                    break
        if idx is None and refs:
            for j, item in enumerate(items):
                if set(refs) & set(item.designators):
                    idx = j
                    break

        handled = False
        if idx is not None:
            item = items[idx]
            if rule == "missing_category":
                guess = infer_category(item.designators, item.comment, item.value, item.footprint)
                if guess:
                    actions.append({
                        "kind": "auto", "rule": rule, "ruleTitle": rule_title(rule), "level": level,
                        "index": idx, "row": item.row_number,
                        "designator": ", ".join(item.designators), "field": "category",
                        "from": item.category or "（空）", "to": guess,
                        "message": f"按位号/参数推断分类为「{guess}」，自动补上分类字段。",
                    })
                    handled = True
            elif rule in ("quantity_unparseable", "quantity_invalid"):
                raw = item.quantity_raw or ("" if item.quantity is None else f"{item.quantity:g}")
                loose = _loose_quantity(raw)
                if item.quantity is None and loose is not None:
                    actions.append({
                        "kind": "auto", "rule": rule, "ruleTitle": rule_title(rule), "level": level,
                        "index": idx, "row": item.row_number,
                        "designator": ", ".join(item.designators), "field": "quantity",
                        "from": raw or "（空）", "to": f"{loose:g}",
                        "message": f"从原数量文本「{raw}」中识别出数值 {loose:g}，自动规整为纯数字。",
                    })
                    handled = True

        if handled:
            continue
        # 其余问题归为人工待办（同一规则+同一位号/行只列一次，避免报告刷屏）
        key = (rule, tuple(sorted(refs)), row)
        if key in seen_manual:
            continue
        seen_manual.add(key)
        actions.append({
            "kind": "manual", "rule": rule, "ruleTitle": rule_title(rule), "level": level,
            "index": idx if idx is not None else None, "row": row,
            "designator": ", ".join(refs) if refs else "—",
            "field": "", "from": "", "to": "",
            "message": message,
            "suggestion": rule_action(rule),
        })

    auto_count = sum(1 for a in actions if a["kind"] == "auto")
    manual_count = sum(1 for a in actions if a["kind"] == "manual")
    return {
        "autoFixable": auto_count,
        "manual": manual_count,
        "actions": actions,
        "summary": f"可自动修复 {auto_count} 项，需人工确认 {manual_count} 项" if actions else "没有需要修复的问题",
    }


def apply_fix_plan(items: List[BomItem], plan: Dict[str, Any]) -> List[BomItem]:
    """按计划里的 ``auto`` 补丁返回修订后的 BOM 副本（不修改传入对象）。"""
    result = [copy.deepcopy(item) for item in items]
    for action in plan.get("actions") or []:
        if action.get("kind") != "auto":
            continue
        idx = action.get("index")
        if not isinstance(idx, int) or idx < 0 or idx >= len(result):
            continue
        item = result[idx]
        field = action.get("field")
        new_value = action.get("to")
        if field == "category":
            item.category = str(new_value or "")
            # 分类来自推断时同步写入 raw，便于导出/复核看到差异
            item.raw["分类"] = item.category
        elif field == "quantity":
            qty = parse_quantity(new_value)
            if qty is not None:
                item.quantity = qty
                item.quantity_raw = str(new_value)
    return result


def fixed_bom_csv(items: List[BomItem], plan: Dict[str, Any]) -> str:
    """导出应用自动修订后的标准列 BOM（UTF-8 BOM，可被 EasyBOM 重新读取）。"""
    fixed = apply_fix_plan(items, plan)
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(FIXED_BOM_HEADERS)
    for item in fixed:
        qty = "" if item.quantity is None else f"{item.quantity:g}"
        writer.writerow([
            ", ".join(item.designators), item.comment, item.value, item.footprint,
            qty, item.manufacturer, item.mpn, item.supplier_pn, item.category,
            "dnp" if item.assembly_status == "dnp" else ("optional" if item.assembly_status == "optional" else ""),
            item.alternative,
        ])
    return "\ufeff" + buffer.getvalue()


def fix_change_record(items: List[BomItem], plan: Dict[str, Any], source: str = "") -> Dict[str, Any]:
    """生成修复修改记录（可追溯、可回退）：只记录动作与前后值，不改原 BOM。

    EasyBOM 的修订始终导出为独立 CSV，原 BOM/EDA 工程不被写回；
    因此“恢复”就是继续使用原 BOM 或重新从 EDA 导出，本记录用于交接与复核。
    """
    auto_fixes: List[Dict[str, Any]] = []
    for action in plan.get("actions") or []:
        if action.get("kind") != "auto":
            continue
        idx = action.get("index")
        row = action.get("row")
        if row in (None, "", 0) and isinstance(idx, int) and 0 <= idx < len(items):
            row = items[idx].row_number
        auto_fixes.append({
            "designator": action.get("designator") or "",
            "row": row or 0,
            "rule": action.get("rule") or "",
            "ruleTitle": action.get("ruleTitle") or "",
            "field": action.get("field") or "",
            "before": action.get("from") or "",
            "after": action.get("to") or "",
            "message": action.get("message") or "",
        })
    return {
        "schema": 1,
        "source": source,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "totalRows": len(items),
        "autoFixed": len(auto_fixes),
        "manualRemaining": int(plan.get("manual") or 0),
        "summary": plan.get("summary") or "",
        "autoFixes": auto_fixes,
        "note": "原 BOM 与 EDA 工程不会被修改；修订 CSV 是独立导出文件。"
                "放弃修订时继续使用原 BOM 即可恢复，本记录保留修改前后值便于复核。",
    }