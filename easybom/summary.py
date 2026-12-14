"""多板物料汇总。"""
from __future__ import annotations

import csv
from io import StringIO
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List

from .model import BomItem


@dataclass
class MergedItem:
    key: str
    value: str
    footprint: str
    manufacturer: str
    mpn: str
    supplier_pn: str
    category: str
    designators: List[str] = field(default_factory=list)
    quantity: float = 0.0
    unit_price: float | None = None
    source_files: List[str] = field(default_factory=list)

    @property
    def estimated_cost(self) -> float | None:
        if self.unit_price is None:
            return None
        return round(self.quantity * self.unit_price, 4)


def merge_items(items: List[BomItem]) -> List[MergedItem]:
    """按料号/参数+封装归并多行 BOM。"""
    grouped: Dict[str, List[BomItem]] = defaultdict(list)
    for item in items:
        grouped[item.line_key].append(item)

    merged: List[MergedItem] = []
    for key, group in grouped.items():
        first = group[0]
        designators: List[str] = []
        quantity = 0.0
        source_files: List[str] = []
        for item in group:
            designators.extend(item.designators)
            if item.quantity is not None:
                quantity += item.quantity
            if item.source_file and item.source_file not in source_files:
                source_files.append(item.source_file)

        merged.append(MergedItem(
            key=key,
            value=first.value,
            footprint=first.footprint,
            manufacturer=first.manufacturer,
            mpn=first.mpn,
            supplier_pn=first.supplier_pn,
            category=first.category,
            designators=sorted(set(designators)),
            quantity=quantity,
            unit_price=first.unit_price,
            source_files=source_files,
        ))
    merged.sort(key=lambda x: (x.category, x.mpn, x.value))
    return merged


def category_statistics(merged: List[MergedItem]) -> Dict[str, Dict[str, float]]:
    stats: Dict[str, Dict[str, float]] = defaultdict(lambda: {"lines": 0, "quantity": 0.0, "cost": 0.0})
    for item in merged:
        category = item.category or "未分类"
        stats[category]["lines"] += 1
        stats[category]["quantity"] += item.quantity
        if item.estimated_cost is not None:
            stats[category]["cost"] += item.estimated_cost
    return dict(stats)


MERGE_CSV_HEADERS = [
    "分类",
    "参数值",
    "封装",
    "制造商",
    "制造商料号",
    "供应商料号",
    "位号",
    "数量",
    "估算金额",
    "来源工程",
]


def _merge_row(item: MergedItem) -> List[str]:
    """把一行归并结果转成 CSV 文本行；金额缺失时留空。"""
    cost = "" if item.estimated_cost is None else f"{item.estimated_cost:.2f}"
    return [
        item.category or "未分类",
        item.value,
        item.footprint,
        item.manufacturer,
        item.mpn,
        item.supplier_pn,
        ", ".join(item.designators),
        f"{item.quantity:.0f}",
        cost,
        ", ".join(item.source_files),
    ]


def build_merge_csv(merged: List[MergedItem]) -> str:
    """生成 UTF-8 BOM 的多板归并清单 CSV，便于 Excel 直接打开。"""
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(MERGE_CSV_HEADERS)
    for item in merged:
        writer.writerow(_merge_row(item))
    # 带 BOM 前缀，保证 Excel 打开中文不乱码（与采购核对表一致）。
    return "﻿" + buffer.getvalue()
