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
import hashlib
import re
from datetime import datetime
from io import StringIO
from typing import Any, Dict, Iterable, List, Optional
from uuid import uuid4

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

    seq = 0
    for action in actions:
        if action.get("kind") == "auto":
            seq += 1
            action["changeId"] = f"CH-{seq:03d}"
            action["risk"] = "low"
            action["selected"] = True
    auto_count = sum(1 for a in actions if a["kind"] == "auto")
    manual_count = sum(1 for a in actions if a["kind"] == "manual")
    return {
        "autoFixable": auto_count,
        "manual": manual_count,
        "actions": actions,
        "summary": f"可自动修复 {auto_count} 项，需人工确认 {manual_count} 项" if actions else "没有需要修复的问题",
    }


def _selected_ids(selected_ids: Optional[Iterable[str]]) -> Optional[set]:
    if selected_ids is None:
        return None
    return {str(x).strip() for x in selected_ids if str(x).strip()}


def apply_fix_plan(items: List[BomItem], plan: Dict[str, Any],
                   selected_ids: Optional[Iterable[str]] = None) -> List[BomItem]:
    """按计划里的 ``auto`` 补丁返回修订后的 BOM 副本（不修改传入对象）。

    ``selected_ids`` 为 None 时应用全部自动修复；传入 changeId 集合时只应用勾选项。
    """
    wanted = _selected_ids(selected_ids)
    result = [copy.deepcopy(item) for item in items]
    for action in plan.get("actions") or []:
        if action.get("kind") != "auto":
            continue
        if wanted is not None and action.get("changeId") not in wanted:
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


def _items_to_csv(items: List[BomItem]) -> str:
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(FIXED_BOM_HEADERS)
    for item in items:
        # 保留原始数量文本（例如“2 个”“2pcs”）：撤销后要能原样写回，不能因为无法解析就丢成空。
        qty = (str(item.quantity_raw) if item.quantity_raw not in (None, "")
               else ("" if item.quantity is None else f"{item.quantity:g}"))
        writer.writerow([
            ", ".join(item.designators), item.comment, item.value, item.footprint,
            qty, item.manufacturer, item.mpn, item.supplier_pn, item.category,
            "dnp" if item.assembly_status == "dnp" else ("optional" if item.assembly_status == "optional" else ""),
            item.alternative,
        ])
    return "\ufeff" + buffer.getvalue()


def fixed_bom_csv(items: List[BomItem], plan: Dict[str, Any],
                  selected_ids: Optional[Iterable[str]] = None) -> str:
    """导出应用自动修订后的标准列 BOM（UTF-8 BOM，可被 EasyBOM 重新读取）。"""
    fixed = apply_fix_plan(items, plan, selected_ids=selected_ids)
    return _items_to_csv(fixed)


def _sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _actual_before(item: Optional[BomItem], action: Dict[str, Any]) -> str:
    """记录真实原值（区分空字符串/数量原文），避免把 UI 占位“（空）”写进记录。"""
    field = action.get("field")
    if item is not None:
        if field == "category":
            return item.category or ""
        if field == "quantity":
            if item.quantity_raw is not None:
                return str(item.quantity_raw)
            return "" if item.quantity is None else f"{item.quantity:g}"
    raw = str(action.get("from") or "")
    return "" if raw in ("（空）", "—") else raw


def _action_row(items: List[BomItem], action: Dict[str, Any]) -> int:
    idx = action.get("index")
    if isinstance(idx, int) and 0 <= idx < len(items):
        return items[idx].row_number
    try:
        return int(action.get("row") or 0)
    except (TypeError, ValueError):
        return 0


def fix_change_record(items: List[BomItem], plan: Dict[str, Any], source: str = "",
                      selected_ids: Optional[Iterable[str]] = None,
                      result_csv: Optional[str] = None,
                      transaction_id: Optional[str] = None,
                      audit_id: str = "") -> Dict[str, Any]:
    """生成修复修改记录（schema 2.0，可追溯、可部分应用、可冲突检测撤销）。

    只记录动作与前后值，不改原 BOM；保留旧字段 ``autoFixes`` 兼容 v0.5.0 调用方。
    """
    wanted = _selected_ids(selected_ids)
    changes: List[Dict[str, Any]] = []
    auto_fixes: List[Dict[str, Any]] = []
    for action in plan.get("actions") or []:
        if action.get("kind") != "auto":
            continue
        cid = str(action.get("changeId") or "")
        selected = True if wanted is None else cid in wanted
        idx = action.get("index")
        item = items[idx] if isinstance(idx, int) and 0 <= idx < len(items) else None
        row = _action_row(items, action)
        before = _actual_before(item, action)
        after = str(action.get("to") or "")
        change = {
            "change_id": cid or "CH-???",
            "object_id": f"row-{row or idx or 0}",
            "board": "main",
            "designator": action.get("designator") or "",
            "row": row or 0,
            "field": action.get("field") or "",
            "before": before,
            "after": after,
            "rule_id": action.get("rule") or "",
            "rule_title": action.get("ruleTitle") or "",
            "risk_level": action.get("risk") or "low",
            "selected": selected,
            "apply_status": "applied" if selected else "skipped",
            "message": action.get("message") or "",
        }
        changes.append(change)
        if selected:
            auto_fixes.append({
                "changeId": change["change_id"],
                "designator": change["designator"],
                "row": change["row"],
                "rule": change["rule_id"],
                "ruleTitle": change["rule_title"],
                "field": change["field"],
                "before": change["before"],
                "after": change["after"],
                "message": change["message"],
                "risk_level": change["risk_level"],
                "selected": True,
                "apply_status": "applied",
            })
    original_csv = _items_to_csv(items)
    if result_csv is None:
        result_csv = fixed_bom_csv(items, plan, selected_ids=selected_ids)
    tx = transaction_id or ("TX-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid4().hex[:6].upper())
    source_type = "bom_xlsx" if str(source).lower().endswith((".xlsx", ".xls")) else "bom_csv"
    return {
        "schema": 2,
        "schema_version": "2.0",
        "transaction_id": tx,
        "audit_id": str(audit_id or ""),
        "auditId": str(audit_id or ""),
        "source": source,
        "source_type": source_type,
        "source_hash": _sha256_text(original_csv),
        "result_hash": _sha256_text(result_csv),
        "status": "applied" if auto_fixes else "preview",
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "totalRows": len(items),
        "autoFixed": len(auto_fixes),
        "selectedCount": len(auto_fixes),
        "manualRemaining": int(plan.get("manual") or 0),
        "summary": plan.get("summary") or "",
        "changes": changes,
        "autoFixes": auto_fixes,
        "note": "原 BOM 与 EDA 工程不会被修改；修订 CSV 是独立导出文件。"
                "撤销只恢复当前值仍等于修订后值的项，不会覆盖后续人工修改；"
                "也可继续使用原 BOM 或重新从 EDA 导出恢复。",
    }


# ---------------------------------------------------------------------------
# 撤销 / 冲突检测（v0.5.2）
# ---------------------------------------------------------------------------
def get_undo_status(current: str, before: str, after: str) -> str:
    """判断单项能否安全恢复：不覆盖工程师后来做的人工修改。"""
    cur, old, new = str(current or "").strip(), str(before or "").strip(), str(after or "").strip()
    if cur == old:
        return "already_restored"
    if cur == new:
        return "can_restore"
    return "conflict"


def _current_field(item: BomItem, field: str) -> str:
    if field == "category":
        return item.category or ""
    if field == "quantity":
        if item.quantity_raw is not None:
            return str(item.quantity_raw)
        return "" if item.quantity is None else f"{item.quantity:g}"
    return ""


def _restore_field(item: BomItem, field: str, before: str) -> None:
    if field == "category":
        item.category = str(before or "")
        item.raw["分类"] = item.category
    elif field == "quantity":
        item.quantity_raw = str(before or "")
        item.quantity = parse_quantity(before) if before not in (None, "") else None
        item.raw["数量"] = item.quantity_raw


def _designator_set(text: Any) -> set:
    return {part.strip().upper() for part in re.split(r"[,，\s]+", str(text or "")) if part.strip()}


def _find_item_for_change(items: List[BomItem], change: Dict[str, Any]) -> Optional[BomItem]:
    refs = _designator_set(change.get("designator") or "")
    if not refs:
        return None
    row = int(change.get("row") or 0)
    matches = [it for it in items if _designator_set(",".join(it.designators)) & refs]
    if row:
        for it in matches:
            if it.row_number == row:
                return it
    if matches:
        return matches[0]
    # 修订 CSV 重新读取后行号可能变化：若恰好只有一个位号匹配也允许
    return None


def undo_fix_items(items: List[BomItem], record: Dict[str, Any]) -> Dict[str, Any]:
    """按修改记录恢复 BOM 字段；返回新 items 与恢复/已恢复/冲突统计。

    只改当前值仍等于 ``after`` 的项；若工程师后来手动改过（current 既不是 before
    也不是 after），记为冲突并保留现值，绝不覆盖人工修改。
    """
    result = [copy.deepcopy(item) for item in items]
    changes = record.get("changes")
    if not changes:
        # 兼容 v0.5.0 的 autoFixes 记录
        changes = [
            {
                "change_id": f.get("changeId") or f"CH-{i:03d}",
                "designator": f.get("designator") or "",
                "row": f.get("row") or 0,
                "field": f.get("field") or "",
                "before": f.get("before") or "",
                "after": f.get("after") or "",
                "selected": True,
                "apply_status": "applied",
            }
            for i, f in enumerate(record.get("autoFixes") or [], 1)
        ]
    restored = 0
    already = 0
    conflicts: List[Dict[str, Any]] = []
    details: List[Dict[str, Any]] = []
    for change in changes:
        # v0.5.2：用户只勾选部分自动修复时，未应用的记录项本来就没有改过 BOM，
        # 撤销时必须忽略它们，否则会和“当前值仍为原值”误判冲突。
        if change.get("selected") is False or change.get("apply_status") == "skipped":
            continue
        field_name = change.get("field") or ""
        before = str(change.get("before") or "")
        after = str(change.get("after") or "")
        item = _find_item_for_change(result, change)
        if item is None:
            conflicts.append({
                "change_id": change.get("change_id") or "",
                "designator": change.get("designator") or "",
                "field": field_name,
                "before": before, "after": after, "current": None,
                "reason": "修订 BOM 中找不到对应位号，可能已重命名或删除",
            })
            details.append({"change_id": change.get("change_id") or "", "status": "conflict", "reason": "not_found"})
            continue
        current = _current_field(item, field_name)
        status = get_undo_status(current, before, after)
        if status == "can_restore":
            _restore_field(item, field_name, before)
            restored += 1
        elif status == "already_restored":
            already += 1
        else:
            conflicts.append({
                "change_id": change.get("change_id") or "",
                "designator": change.get("designator") or "",
                "field": field_name,
                "before": before, "after": after, "current": current,
                "reason": "当前值已被人工修改，保留现值",
            })
        details.append({
            "change_id": change.get("change_id") or "",
            "designator": change.get("designator") or "",
            "field": field_name,
            "status": status,
            "current": current, "before": before, "after": after,
        })
    applied_changes = [
        c for c in changes
        if not (c.get("selected") is False or c.get("apply_status") == "skipped")
    ]
    total = len(applied_changes)
    return {
        "items": result,
        "total": total,
        "restored": restored,
        "alreadyRestored": already,
        "conflictCount": len(conflicts),
        "conflicts": conflicts,
        "details": details,
        "summary": f"共 {total} 项已应用修改：可安全恢复 {restored} 项，已恢复 {already} 项，人工修改冲突 {len(conflicts)} 项",
    }


def undo_preview(items: List[BomItem], record: Dict[str, Any]) -> Dict[str, Any]:
    """只预览恢复影响（不返回/修改数据）：供 API `undo-preview` 使用。"""
    result = undo_fix_items(items, record)
    result.pop("items", None)
    return result


def undo_fix_csv(items: List[BomItem], record: Dict[str, Any]) -> str:
    """生成恢复后的标准列 BOM CSV（原文件永不覆盖）。"""
    result = undo_fix_items(items, record)
    return _items_to_csv(result["items"])