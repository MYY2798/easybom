"""两版 BOM 改版对比。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List

from .model import BomItem


@dataclass
class DiffResult:
    added_items: List[BomItem] = field(default_factory=list)
    removed_items: List[BomItem] = field(default_factory=list)
    changed_items: List[Dict[str, object]] = field(default_factory=list)
    added_designators: Dict[str, List[str]] = field(default_factory=dict)
    removed_designators: Dict[str, List[str]] = field(default_factory=dict)


def _by_key(items: List[BomItem]) -> Dict[str, BomItem]:
    return {item.line_key: item for item in items}


def diff_items(old_items: List[BomItem], new_items: List[BomItem]) -> DiffResult:
    old_map = _by_key(old_items)
    new_map = _by_key(new_items)
    result = DiffResult()

    for key, new_item in new_map.items():
        if key not in old_map:
            result.added_items.append(new_item)
            result.added_designators[key] = list(new_item.designators)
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

    return result
