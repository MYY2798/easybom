"""采购核对表导出。"""
from __future__ import annotations

import csv
from io import StringIO
from typing import List

from .model import BomItem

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
]


def _row(item: BomItem) -> List[str]:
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
    ]


def build_checklist_csv(items: List[BomItem]) -> str:
    """生成 UTF-8 BOM 的采购核对表 CSV，便于 Excel 直接打开。"""
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CHECKLIST_HEADERS)
    for item in items:
        writer.writerow(_row(item))
    return "﻿" + buffer.getvalue()
