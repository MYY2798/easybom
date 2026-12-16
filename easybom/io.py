"""BOM 文件读取与表头识别。"""
from __future__ import annotations

import csv
import re
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List

from .model import (BomItem, _clean_text, infer_category, parse_assembly_status,
                    parse_designators, parse_quantity, split_designators)

# 料号/参数列里出现这些值代表“不装这颗”，不是真实料号；留在 mpn 里会被后续规则
# 当成系列名（如 NC 被判“料号疑似系列名”）或多行冲突，必须归到装配状态。
_NC_TOKENS = {"nc", "n/c", "n.c.", "n c", "dnp", "nf", "nofit", "no fit",
              "do not fit", "不贴", "不贴装", "禁贴", "勿贴", "dnc"}

# 参数/备注里跟在值后面的状态括注：15kΩ(NC)、100nF（选装）——值本身要留，括注是状态。
_STATUS_SUFFIX_RE = re.compile(
    r"[\s]*[\(（]\s*(nc|n/c|n\.c\.|dnp|nf|不贴|不贴装|禁贴|选装|optional)\s*[\)）]",
    re.IGNORECASE,
)


def _strip_status_suffix(text: str) -> tuple[str, str]:
    """剥离值末尾的 (NC)/(选装) 状态括注，返回 ``(干净的值, 状态)``。"""
    status = ""
    for matched in _STATUS_SUFFIX_RE.finditer(text or ""):
        status = "optional" if matched.group(1).lower() in {"选装", "optional"} else "dnp"
    cleaned = _STATUS_SUFFIX_RE.sub("", text or "").strip()
    return cleaned, status

HEADER_ALIASES: Dict[str, List[str]] = {
    "designator": ["位号", "位号标识", "designator", "designators", "reference", "reference designator", "refdes", "refs", "comment 旁位号"],
    "comment": ["comment", "备注", "注释", "name", "description"],
    "value": ["值", "参数", "参数值", "型号", "value", "part value", "part value/description"],
    "footprint": ["封装", "封装库", "footprint", "package", "pcb footprint"],
    "manufacturer": ["制造商", "品牌", "manufacturer", "brand", "vendor", "mfr"],
    "mpn": ["料号", "物料编号", "制造商料号", "manufacturer part", "manufacturer part number", "mfr part", "mpn", "part number", "partnumber", "part#", "pn", "sku"],
    "supplier_pn": ["供应商料号", "采购料号", "采购编号", "supplier part", "supplier part number", "supplier pn", "lcsc", "lcsc part", "sku"],
    "quantity": ["数量", "用量", "quantity", "qty", "qty.", "qty(pcs)"],
    "category": ["分类", "类别", "category", "type"],
    "unit_price": ["单价", "价格", "unit price", "price", "unit_price"],
    "assembly_status": ["装配状态", "贴装状态", "装配标记", "贴装与否", "装配", "贴装",
                        "assembly status", "mount", "populate", "dnp", "placement"],
    "alternative": ["替代料", "替代型号", "备选料", "备选型号", "第二来源", "替代器件",
                    "alternative", "alternate", "second source", "alt", "cross reference", "crossref"],
}


def _normalize_header(name: str) -> str:
    # 有些导出工具会重复写入 UTF-8 BOM（两个 \ufeff）；表头识别前统一剥掉，避免位号列失效。
    return _clean_text(str(name or "").replace("\ufeff", "")).lower().replace("_", " ").replace("-", " ")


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

    designators, ref_status = parse_designators(get("designator"))
    comment = _clean_text(get("comment"))
    value = _clean_text(get("value"))
    comment, comment_status = _strip_status_suffix(comment)
    value, value_status = _strip_status_suffix(value)
    quantity_raw = _clean_text(get("quantity"))
    quantity = parse_quantity(quantity_raw)
    unit_price = parse_quantity(get("unit_price"))
    footprint = _clean_text(get("footprint"))
    category = _clean_text(get("category")) or infer_category(designators, comment, value, footprint)
    alternative = _clean_text(get("alternative"))
    # 状态列与备注一起识别：EDA 常把 DNP/选装写在备注而不是独立列。
    assembly_status = (parse_assembly_status(get("assembly_status"), comment)
                      or ref_status or comment_status or value_status)

    mpn = _clean_text(get("mpn"))
    supplier_pn = _clean_text(get("supplier_pn"))
    # “NC”写在料号列表示不装，不是料号；写在参数列表示该位不贴、没有参数。
    # 两处都要转成 DNP 状态，否则会被当成真料号继续参与系列名/冲突判定。
    if mpn.lower() in _NC_TOKENS:
        mpn = ""
        assembly_status = assembly_status or "dnp"
    if supplier_pn.lower() in _NC_TOKENS:
        supplier_pn = ""
    if value.lower() in _NC_TOKENS:
        value = ""
        assembly_status = assembly_status or "dnp"
    # “NC/0Ω”这类写法：默认不贴、可换 0Ω，按 DNP 处理但保留 0Ω 参数。
    nc_prefix = re.match(r"^(?:nc|dnp|nf)\s*[/／\-]\s*(.+)$", value, re.IGNORECASE)
    if nc_prefix:
        value = nc_prefix.group(1).strip()
        assembly_status = assembly_status or "dnp"

    return BomItem(
        designators=designators,
        comment=comment,
        value=value,
        footprint=footprint,
        manufacturer=_clean_text(get("manufacturer")),
        mpn=mpn,
        supplier_pn=supplier_pn,
        quantity=quantity,
        quantity_raw=quantity_raw,
        category=category,
        unit_price=unit_price,
        assembly_status=assembly_status,
        alternative=alternative,
        source_file=source_file,
        row_number=row_number,
        raw={_clean_text(k): v for k, v in row.items()},
    )


def _read_csv_text(path: Path) -> str:
    """兼容 EDA 导出的 UTF-16/UTF-8 BOM，以及中文 Excel 另存出来的 GBK/GB18030 CSV。"""
    data = path.read_bytes()
    if data.startswith(b"\xff\xfe"):
        return data.decode("utf-16-le").lstrip("\ufeff")
    if data.startswith(b"\xfe\xff"):
        return data.decode("utf-16-be").lstrip("\ufeff")
    try:
        return data.decode("utf-8-sig").lstrip("\ufeff")
    except UnicodeDecodeError:
        # 中文 Windows 用 Excel 另存的 CSV 经常是 GBK/GB18030；回退一次再试，
        # 仍解不开就照常抛出——宁可报错，也不要把乱码送进审计。
        return data.decode("gb18030").lstrip("\ufeff")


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


def _read_sheet(ws, source_file: str) -> List[BomItem]:
    """读取单个工作表，空表或无表头时返回空列表。"""
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [str(h) if h is not None else "" for h in rows[0]]
    if not any(_clean_text(h) for h in headers):
        return []
    mapping = map_headers(headers)
    items: List[BomItem] = []
    for idx, raw_row in enumerate(rows[1:], start=2):
        row = {headers[i]: raw_row[i] for i in range(min(len(headers), len(raw_row)))}
        if any(_clean_text(v) for v in row.values()):
            items.append(_row_to_item(row, mapping, source_file, idx))
    return items


def load_xlsx(path: Path) -> List[BomItem]:
    """读取 XLSX BOM；遍历全部工作表合并，兼容 EDA 把 BOM 拆成多个工作表导出。"""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    items: List[BomItem] = []
    multi_sheet = len(wb.worksheets) > 1
    for ws in wb.worksheets:
        source_file = f"{path.name}::{ws.title}" if multi_sheet else path.name
        items.extend(_read_sheet(ws, source_file))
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
