"""两版 BOM 改版对比。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .model import BomItem

# 改版风险分级：改版评审时先看高风险项，避免淹没在“新增了几个电阻”这类无害变化里。
# 判定只看 BOM 里拿得到的事实，不推断电气影响。
RISK_HIGH = "高风险"
RISK_MEDIUM = "中风险"
RISK_LOW = "提示"


@dataclass
class DiffResult:
    added_items: List[BomItem] = field(default_factory=list)
    removed_items: List[BomItem] = field(default_factory=list)
    changed_items: List[Dict[str, object]] = field(default_factory=list)
    added_designators: Dict[str, List[str]] = field(default_factory=dict)
    removed_designators: Dict[str, List[str]] = field(default_factory=dict)
    # 风险项：{key, designators, level, reason, changes}，按 高 -> 中 -> 提示 排序后的结果
    risks: List[Dict[str, object]] = field(default_factory=list)

    def risk_counts(self) -> Dict[str, int]:
        """按级别统计风险条数，供报告头部展示。"""
        counts = {RISK_HIGH: 0, RISK_MEDIUM: 0, RISK_LOW: 0}
        for risk in self.risks:
            counts[str(risk["level"])] = counts.get(str(risk["level"]), 0) + 1
        return counts


def _by_key(items: List[BomItem]) -> Dict[str, BomItem]:
    return {item.line_key: item for item in items}


def _quantity_risk(old_item: BomItem, new_item: BomItem) -> Optional[Tuple[str, str]]:
    """数量突变判定：变化幅度 ≥50% 且绝对差 ≥2 才提示，避免 1→2 这类小改刷屏。"""
    old_q = old_item.quantity if isinstance(old_item.quantity, (int, float)) else None
    new_q = new_item.quantity if isinstance(new_item.quantity, (int, float)) else None
    if old_q is None or new_q is None or old_q == 0:
        return None
    diff = abs(new_q - old_q)
    ratio = diff / abs(old_q)
    if diff >= 2 and ratio >= 0.5:
        trend = "增加" if new_q > old_q else "减少"
        return (
            RISK_MEDIUM,
            f"数量{trend} {old_q:g} → {new_q:g}（幅度 {ratio:.0%}），需确认备料与成本",
        )
    return None


def _change_risks(old_item: BomItem, new_item: BomItem) -> List[Tuple[str, str]]:
    """把一个物料的字段变化翻译成风险条目；多项变化就产出多条。"""
    risks: List[Tuple[str, str]] = []
    if old_item.mpn != new_item.mpn:
        risks.append((
            RISK_HIGH,
            f"制造商料号变化：{old_item.mpn or '空'} → {new_item.mpn or '空'}，需重新核对规格书与封装",
        ))
    if old_item.footprint != new_item.footprint:
        risks.append((
            RISK_HIGH,
            f"封装变化：{old_item.footprint or '空'} → {new_item.footprint or '空'}，需重新确认焊盘、丝印与工艺",
        ))
    if old_item.value != new_item.value:
        risks.append((
            RISK_MEDIUM,
            f"参数值变化：{old_item.value or '空'} → {new_item.value or '空'}，需复核降额与工况",
        ))
    quantity = _quantity_risk(old_item, new_item)
    if quantity:
        risks.append(quantity)
    return risks


def diff_items(old_items: List[BomItem], new_items: List[BomItem]) -> DiffResult:
    old_map = _by_key(old_items)
    new_map = _by_key(new_items)
    result = DiffResult()

    for key, new_item in new_map.items():
        if key not in old_map:
            result.added_items.append(new_item)
            result.added_designators[key] = list(new_item.designators)
            # 新增物料不改动原有设计，只作提示，提醒采购与验证。
            result.risks.append({
                "key": key,
                "designators": list(new_item.designators),
                "level": RISK_LOW,
                "reason": "新增物料，需补齐料号与库存确认",
                "changes": [],
            })
            continue

        old_item = old_map[key]
        changes: List[str] = []
        if old_item.value != new_item.value:
            changes.append(f"值：{old_item.value or '空'} -> {new_item.value or '空'}")
        if old_item.footprint != new_item.footprint:
            changes.append(f"封装：{old_item.footprint or '空'} -> {new_item.footprint or '空'}")
        if old_item.mpn != new_item.mpn:
            changes.append(f"制造商料号：{old_item.mpn or '空'} -> {new_item.mpn or '空'}")
        if old_item.supplier_pn != new_item.supplier_pn:
            changes.append(f"供应商料号：{old_item.supplier_pn or '空'} -> {new_item.supplier_pn or '空'}")
        if old_item.quantity != new_item.quantity:
            changes.append(f"数量：{old_item.quantity} -> {new_item.quantity}")

        old_refs = set(old_item.designators)
        new_refs = set(new_item.designators)
        added_refs = sorted(new_refs - old_refs)
        removed_refs = sorted(old_refs - new_refs)
        if added_refs:
            result.added_designators[key] = added_refs
        if removed_refs:
            result.removed_designators[key] = removed_refs

        # 每个变化单独成条，报告里能逐条指出“哪一项要复核什么”。
        for level, reason in _change_risks(old_item, new_item):
            result.risks.append({
                "key": key,
                "designators": new_item.designators,
                "level": level,
                "reason": reason,
                "changes": changes,
            })

        if changes or added_refs or removed_refs:
            result.changed_items.append({
                "key": key,
                "designators": new_item.designators,
                "changes": changes,
                "added_designators": added_refs,
                "removed_designators": removed_refs,
            })

    for key, old_item in old_map.items():
        if key not in new_map:
            result.removed_items.append(old_item)
            result.removed_designators[key] = list(old_item.designators)
            result.risks.append({
                "key": key,
                "designators": list(old_item.designators),
                "level": RISK_HIGH,
                "reason": "物料被整体删除，需确认功能替代方案与库存处理",
                "changes": [],
            })

    # 排序只为阅读顺序：高 -> 中 -> 提示，同级保持出现顺序。
    order = {RISK_HIGH: 0, RISK_MEDIUM: 1, RISK_LOW: 2}
    result.risks.sort(key=lambda r: order.get(str(r["level"]), 9))
    return result
