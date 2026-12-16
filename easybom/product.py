"""整机 BOM：把主板 + 子板 + 结构件/线材/包装按产品清单合成一张物料表。

产品清单是一个 JSON 文件，路径相对清单所在目录解析::

    {
      "name": "浇花整机",
      "boards": [
        {"id": "main", "name": "主控板", "bom": "cases/problem_board.csv", "quantity": 1,
         "variants": ["standard", "lite"]},
        {"id": "sensor", "bom": "cases/clean_minimal_board.csv", "quantity": 2}
      ],
      "extras": [
        {"name": "M3×8 螺丝", "category": "结构件", "quantity": 4, "unit": "颗"},
        {"name": "USB-C 线", "category": "线材", "quantity": 1, "unit_price": 8.5}
      ]
    }

``variants`` 省略表示所有配置都包含；传了 ``variants`` 的条目只在指定配置下加入。
DNP/禁贴行不进入整机采购表，并单独统计跳过行数。
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List

from .io import load_bom
from .model import BomItem

PRODUCT_CSV_HEADERS = [
    "分类", "参数值", "封装", "制造商", "制造商料号", "供应商料号",
    "位号", "数量", "单价", "小计", "来源", "备注",
]


def load_manifest(path: str | Path) -> Dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise ValueError(f"找不到产品清单：{p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"产品清单不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("产品清单顶层应为 JSON 对象")
    if not isinstance(data.get("boards"), list) and not isinstance(data.get("extras"), list):
        raise ValueError("产品清单至少需要 boards 或 extras")
    data["_dir"] = str(p.parent)
    data["_path"] = str(p)
    return data


def _selected(entry: Dict[str, Any], variant: str) -> bool:
    variants = entry.get("variants")
    if not variants:
        return True
    if not variant:
        return True
    values = variants if isinstance(variants, list) else [variants]
    return variant in [str(v) for v in values]


@dataclass
class ProductRow:
    category: str = ""
    value: str = ""
    footprint: str = ""
    manufacturer: str = ""
    mpn: str = ""
    supplier_pn: str = ""
    designators: List[str] = field(default_factory=list)
    quantity: float = 0.0
    unit_price: float | None = None
    sources: List[str] = field(default_factory=list)
    note: str = ""

    @property
    def subtotal(self) -> float | None:
        if self.unit_price is None:
            return None
        return round(self.quantity * self.unit_price, 4)

    @property
    def key(self) -> str:
        spn = (self.supplier_pn or "").strip().upper()
        if spn:
            return "spn:" + spn
        mpn = (self.mpn or "").strip().upper()
        if mpn:
            return "mpn:" + mpn
        return "desc:" + (self.value or "").lower() + "|" + self.footprint.lower() + "|" + self.category


def build_product_bom(manifest: Dict[str, Any], variant: str = "") -> Dict[str, Any]:
    """返回整机归并结果：``rows``、分类统计、跳过的 DNP 行与数据缺失说明。"""
    base = Path(manifest.get("_dir") or ".")
    merged: Dict[str, ProductRow] = {}
    skipped_dnp = 0
    skipped_variant = 0
    loaded_boards = 0
    missing_files: List[str] = []

    def add(item: ProductRow) -> None:
        existing = merged.get(item.key)
        if existing is None:
            merged[item.key] = item
            return
        existing.quantity += item.quantity
        for ref in item.designators:
            if ref not in existing.designators:
                existing.designators.append(ref)
        for src in item.sources:
            if src not in existing.sources:
                existing.sources.append(src)
        if existing.unit_price is None and item.unit_price is not None:
            existing.unit_price = item.unit_price
        if not existing.note and item.note:
            existing.note = item.note

    for board in manifest.get("boards") or []:
        if not isinstance(board, dict):
            continue
        if not _selected(board, variant):
            skipped_variant += 1
            continue
        bom_rel = str(board.get("bom") or "")
        if not bom_rel:
            continue
        bom_path = (base / bom_rel).resolve()
        if not bom_path.exists():
            missing_files.append(str(bom_rel))
            continue
        try:
            board_items: List[BomItem] = load_bom(bom_path)
        except Exception as exc:  # 单板读不了不阻断整机，但要如实记录
            missing_files.append(f"{bom_rel}（{exc}）")
            continue
        loaded_boards += 1
        board_name = str(board.get("name") or board.get("id") or bom_path.stem)
        board_qty = float(board.get("quantity") or 1)
        for item in board_items:
            if item.assembly_status == "dnp":
                skipped_dnp += 1
                continue
            unit_qty = item.quantity if item.quantity is not None else len(item.designators or [])
            refs = [f"{board_name}:{ref}" for ref in (item.designators or [])]
            add(ProductRow(
                category=item.category or "未分类",
                value=item.value or item.comment,
                footprint=item.footprint,
                manufacturer=item.manufacturer,
                mpn=item.mpn,
                supplier_pn=item.supplier_pn,
                designators=refs,
                quantity=float(unit_qty or 0) * board_qty,
                unit_price=item.unit_price,
                sources=[board_name],
                note=(f"选装/不贴以外的行；x{board_qty:g} 板" if board_qty != 1 else ""),
            ))

    for extra in manifest.get("extras") or []:
        if not isinstance(extra, dict) or not _selected(extra, variant):
            if isinstance(extra, dict):
                skipped_variant += 1
            continue
        name = str(extra.get("name") or extra.get("value") or extra.get("part") or "").strip()
        if not name:
            continue
        try:
            qty = float(extra.get("quantity") or 1)
        except (TypeError, ValueError):
            qty = 1.0
        price = extra.get("unit_price")
        try:
            price = float(price) if price is not None and str(price) != "" else None
        except (TypeError, ValueError):
            price = None
        add(ProductRow(
            category=str(extra.get("category") or "其他/外购件"),
            value=name,
            footprint=str(extra.get("footprint") or ""),
            manufacturer=str(extra.get("manufacturer") or ""),
            mpn=str(extra.get("mpn") or ""),
            supplier_pn=str(extra.get("supplier_pn") or ""),
            designators=[],
            quantity=qty,
            unit_price=price,
            sources=["外购/结构件"],
            note=str(extra.get("note") or extra.get("unit") or ""),
        ))

    rows = sorted(merged.values(), key=lambda r: (r.category, r.value, r.mpn))
    category_stats: Dict[str, Dict[str, float]] = {}
    estimated = 0.0
    priced = 0
    for row in rows:
        stat = category_stats.setdefault(row.category or "未分类", {"lines": 0, "quantity": 0.0, "cost": 0.0})
        stat["lines"] += 1
        stat["quantity"] += row.quantity
        if row.subtotal is not None:
            stat["cost"] += row.subtotal
            estimated += row.subtotal
            priced += 1
    return {
        "name": str(manifest.get("name") or "整机"),
        "variant": variant,
        "boards": loaded_boards,
        "rows": rows,
        "categoryStats": category_stats,
        "estimatedTotal": round(estimated, 2) if priced else None,
        "pricedRows": priced,
        "skippedDnp": skipped_dnp,
        "skippedVariant": skipped_variant,
        "missingFiles": missing_files,
    }


def product_csv(result: Dict[str, Any]) -> str:
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(PRODUCT_CSV_HEADERS)
    for row in result.get("rows") or []:
        writer.writerow([
            row.category, row.value, row.footprint, row.manufacturer, row.mpn, row.supplier_pn,
            ", ".join(row.designators), f"{row.quantity:g}",
            "" if row.unit_price is None else f"{row.unit_price:.4f}".rstrip("0").rstrip("."),
            "" if row.subtotal is None else f"{row.subtotal:.2f}",
            ", ".join(row.sources), row.note,
        ])
    return "\ufeff" + buffer.getvalue()


def product_markdown(result: Dict[str, Any]) -> str:
    lines = [
        f"# 整机 BOM 汇总：{result.get('name')}",
        "",
        f"- 配置：{result.get('variant') or '全部配置'}；读取板卡 {result.get('boards', 0)} 块；"
        f"归并后 {len(result.get('rows') or [])} 种物料",
        f"- 预估金额：{'¥%.2f（%d/%d 行有单价）' % (result['estimatedTotal'], result['pricedRows'], len(result.get('rows') or [])) if result.get('estimatedTotal') is not None else '无单价，未估算'}",
        f"- 已跳过不贴(DNP) {result.get('skippedDnp', 0)} 行；因配置跳过 {result.get('skippedVariant', 0)} 项",
    ]
    if result.get("missingFiles"):
        lines.append("- 未读取成功：" + "；".join(result["missingFiles"]))
    lines.extend(["", "| 分类 | 种数 | 数量 | 估算金额 |", "| --- | --- | --- | --- |"])
    for cat, stat in sorted((result.get("categoryStats") or {}).items()):
        cost = f"¥{stat['cost']:.2f}" if stat["cost"] else "—"
        lines.append(f"| {cat} | {int(stat['lines'])} | {stat['quantity']:g} | {cost} |")
    return "\n".join(lines) + "\n"