"""BOM 文件读取与表头识别。"""
from __future__ import annotations

import csv
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List

from .model import BomItem, _clean_text, infer_category, parse_quantity, split_designators

HEADER_ALIASES: Dict[str, List[str]] = {
    "designator": ["位号", "位号标识", "designator", "designators", "reference", "refs", "comment 旁位号"],
    "comment": ["comment", "备注", "注释", "name"],
    "value": ["值", "参数", "型号", "value", "part value", "description"],
    "footprint": ["封装", "footprint", "package", "pcb footprint"],
    "manufacturer": ["制造商", "品牌", "manufacturer", "brand", "vendor"],
    "mpn": ["料号", "物料编号", "制造商料号", "manufacturer part", "manufacturer part number", "mpn", "part number", "partnumber", "sku"],
    "supplier_pn": ["供应商料号", "采购料号", "supplier part", "supplier part number", "supplier pn", "lcsc", "sku"],
    "quantity": ["数量", "用量", "quantity", "qty", "qty."],
    "category": ["分类", "类别", "category", "type"],
    "unit_price": ["单价", "unit price", "price", "unit_price"],
}


def _normalize_header(name: str) -> str:
    return _clean_text(name).lower().replace("_", " ").replace("-", " ")


def map_headers(headers: List[str]) -> Dict[str, str]:
    """把原始表头映射到内部字段名。"""
    mapping: Dict[str, str] = {}
    normalized = {_normalize_header(h): h for h in headers}
    for field_name, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            key = _normalize_header(alias)
            if key in normalized:
                mapping[field_name] = normalized[key]
                break
    return mapping


def _row_to_item(row: Dict[str, Any], mapping: Dict[str, str], source_file: str, row_number: int) -> BomItem:
    def get(field_name: str) -> Any:
        header = mapping.get(field_name)
        return row.get(header, "") if header else ""

    designators = split_designators(get("designator"))
    comment = _clean_text(get("comment"))
    value = _clean_text(get("value"))
    quantity = parse_quantity(get("quantity"))
    unit_price = parse_quantity(get("unit_price"))
    footprint = _clean_text(get("footprint"))
    category = _clean_text(get("category")) or infer_category(designators, comment, value, footprint)
    return BomItem(
        designators=designators,
        comment=comment,
        value=value,
        footprint=footprint,
        manufacturer=_clean_text(get("manufacturer")),
        mpn=_clean_text(get("mpn")),
        supplier_pn=_clean_text(get("supplier_pn")),
        quantity=quantity,
        category=category,
        unit_price=unit_price,
        source_file=source_file,
        row_number=row_number,
        raw={_clean_text(k): v for k, v in row.items()},
    )


def _read_csv_text(path: Path) -> str:
    """兼容 EDA 导出的 UTF-16/UTF-8 BOM 文件。"""
    data = path.read_bytes()
    if data.startswith(b"\xff\xfe"):
        return data.decode("utf-16-le").lstrip("\ufeff")
    if data.startswith(b"\xfe\xff"):
        return data.decode("utf-16-be").lstrip("\ufeff")
    return data.decode("utf-8-sig")


def load_csv(path: Path) -> List[BomItem]:
    """读取 CSV BOM；自动识别逗号、Tab 分隔和常见 BOM 编码。"""
    text = _read_csv_text(path)
    sample = text.splitlines()[0] if text.splitlines() else ""
    delimiter = "\t" if "\t" in sample else ","

    reader = csv.DictReader(StringIO(text), delimiter=delimiter)
    mapping = map_headers(reader.fieldnames or [])
    return [
        _row_to_item(row, mapping, path.name, idx)
        for idx, row in enumerate(reader, start=2)
        if any(_clean_text(v) for v in row.values())
    ]


def load_xlsx(path: Path) -> List[BomItem]:
    """读取 XLSX BOM；依赖 openpyxl。"""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [str(h) if h is not None else "" for h in rows[0]]
    mapping = map_headers(headers)
    items: List[BomItem] = []
    for idx, raw_row in enumerate(rows[1:], start=2):
        row = {headers[i]: raw_row[i] for i in range(min(len(headers), len(raw_row)))}
        if any(_clean_text(v) for v in row.values()):
            items.append(_row_to_item(row, mapping, path.name, idx))
    return items


def load_bom(path_str: str | Path) -> List[BomItem]:
    """按扩展名读取 BOM 文件。"""
    path = Path(path_str)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return load_csv(path)
    if suffix in {".xlsx", ".xlsm"}:
        return load_xlsx(path)
    raise ValueError(f"暂不支持的 BOM 文件类型：{path.suffix}")
