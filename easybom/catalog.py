"""v0.6.1 参数目录导入、模板、校验与供应链结果适配。

支持把用户实际拿到的 CSV / XLSX / JSON 物料参数表标准化成
``verify.py`` 可直接消费的目录结构；所有原始行字段都保留在 ``_rawRow`` 中，
解析失败只记录到导入报告，不丢弃整行数据。
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .parameters import parse_parameter

CATALOG_SCHEMA_VERSION = "1.0"

# 标准字段 -> 表头别名（中文 / 英文常见写法）
FIELD_ALIASES: Dict[str, Tuple[str, ...]] = {
    "supplier_pn": ("supplier_pn", "supplier part number", "supplier part", "supplier pn",
                    "供应商料号", "采购料号", "采购编号", "立创编号", "商品编号", "供应商编号",
                    "lcsc", "lcsc part", "lcsc_pn", "sku"),
    "supplier": ("supplier", "供应商", "商城", "渠道"),
    "manufacturer": ("manufacturer", "brand", "mfr", "制造商", "厂商", "原厂", "品牌"),
    "mpn": ("mpn", "manufacturer part number", "manufacturer_part_number", "mfr_pn", "mfr pn",
            "part number", "part_number", "制造商型号", "制造商料号", "厂商料号", "型号"),
    "category": ("category", "type", "分类", "类别", "器件类别", "器件类型"),
    "nominal_value": ("nominal_value", "nominal value", "value", "参数值", "标称值", "规格", "参数"),
    "resistance": ("resistance", "res", "阻值", "电阻", "电阻值"),
    "capacitance": ("capacitance", "cap", "容值", "容量", "电容", "电容值"),
    "inductance": ("inductance", "ind", "感值", "电感", "电感值"),
    "tolerance": ("tolerance", "tol", "精度", "公差", "容差", "误差", "误差范围"),
    "rated_voltage": ("rated_voltage", "voltage", "voltage rating", "withstand_voltage",
                      "耐压", "额定电压", "额定耐压", "电压"),
    "rated_power": ("rated_power", "power", "power rating", "wattage", "功率", "额定功率"),
    "package": ("package", "footprint", "封装", "封装尺寸", "封装名称", "规格尺寸"),
    "dielectric": ("dielectric", "dielectric_type", "介质", "介质类型", "材质"),
    "polarity": ("polarity", "极性", "极性类型"),
    "isat": ("isat", "saturation_current", "saturation current", "饱和电流", "饱和电流isat"),
    "irms": ("irms", "rms_current", "rms current", "rated_current",
             "温升电流", "额定电流", "温升电流irms"),
    "dcr": ("dcr", "dc_resistance", "dc resistance", "直流电阻", "内阻"),
    "temperature_min": ("temperature_min", "工作温度下限", "最低温度", "温度下限"),
    "temperature_max": ("temperature_max", "工作温度上限", "最高温度", "温度上限"),
    "source_url": ("source_url", "url", "来源链接", "链接", "商品链接"),
    "retrieved_at": ("retrieved_at", "updated_at", "数据时间", "更新时间", "查询时间"),
}

# 输出到 verify 目录条目的参数字段（verify._canonical_param 可识别）
_VERIFY_PARAM_FIELDS = (
    "resistance", "capacitance", "inductance", "tolerance", "rated_voltage", "rated_power",
    "package", "dielectric", "polarity", "isat", "irms", "dcr",
)

TEMPLATE_HEADERS = [
    "supplier_pn", "supplier", "manufacturer", "mpn", "category", "nominal_value",
    "tolerance", "rated_voltage", "rated_power", "package", "dielectric", "polarity",
    "isat", "irms", "dcr", "temperature_min", "temperature_max", "source_url", "retrieved_at",
]

_TEMPLATE_NOTES = [
    ("字段", "说明"),
    ("supplier_pn", "供应商料号 / 立创编号（如 C25804），与 mpn 至少填一个"),
    ("manufacturer", "制造商 / 品牌（如 YAGEO）"),
    ("mpn", "完整制造商料号（不允许只写系列名）"),
    ("category", "电阻 / 电容 / 电感"),
    ("nominal_value", "标称值：电阻 10kΩ、电容 100nF、电感 4.7μH；也可直接填 resistance/capacitance/inductance 列"),
    ("tolerance", "精度：±1%、1%、0.5%"),
    ("rated_voltage", "电容额定耐压：50V"),
    ("rated_power", "电阻额定功率：0.1W、1/8W"),
    ("package", "封装：0603、0805（英制/公制写法兼容）"),
    ("dielectric", "电容介质：C0G/NP0、X7R、X5R"),
    ("polarity", "极性：有极性 / 无极性"),
    ("isat / irms / dcr", "电感饱和电流 / 温升电流 / 直流电阻，如 2A、30mΩ"),
    ("source_url / retrieved_at", "可选：数据来源链接与数据时间"),
]


def _norm_header(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"[\(（].*?[\)）]", "", text)
    text = re.sub(r"[\s_\-/]+", "", text)
    return text


_ALIAS_LOOKUP: Dict[str, str] = {}
for _canon, _aliases in FIELD_ALIASES.items():
    for _alias in _aliases:
        _ALIAS_LOOKUP[_norm_header(_alias)] = _canon


def map_catalog_headers(headers: Iterable[Any], manual_mapping: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """把原始表头映射为 ``{原始表头: 标准字段}``；手工映射优先级最高。"""
    manual = {str(k): str(v) for k, v in (manual_mapping or {}).items()}
    out: Dict[str, str] = {}
    used: set[str] = set()
    for header in headers:
        raw = str(header or "").strip()
        if not raw:
            continue
        canon = manual.get(raw, "")
        if not canon:
            canon = _ALIAS_LOOKUP.get(_norm_header(raw), "")
        if canon and canon in FIELD_ALIASES:
            if canon in used:
                # 两个原始列映射到同一标准字段：保留第一列，让调用方看到告警
                continue
            out[raw] = canon
            used.add(canon)
    return out


def _decode_bytes(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig")
    if data.startswith(b"\xff\xfe"):
        return data.decode("utf-16-le").lstrip("\ufeff")
    if data.startswith(b"\xfe\xff"):
        return data.decode("utf-16-be").lstrip("\ufeff")
    for enc in ("utf-8-sig", "gb18030", "gbk"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _csv_rows(text: str) -> List[List[Any]]:
    text = text.lstrip("\ufeff")
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    delimiter = "\t" if first.count("\t") > first.count(",") else ","
    return [list(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _xlsx_sheets(data: bytes) -> List[Tuple[str, List[List[Any]]]]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheets: List[Tuple[str, List[List[Any]]]] = []
    try:
        for ws in wb.worksheets:
            rows = [[cell for cell in row] for row in ws.iter_rows(values_only=True)]
            sheets.append((ws.title, rows))
    finally:
        wb.close()
    return sheets


def _guess_family(category: str, value: Any) -> str:
    cat = str(category or "").lower()
    if any(k in cat for k in ("电阻", "resistor", "res")):
        return "resistance"
    if any(k in cat for k in ("电容", "capacitor", "cap", "mlcc")):
        return "capacitance"
    if any(k in cat for k in ("电感", "inductor", "ind")):
        return "inductance"
    text = str(value or "").strip()
    low = text.lower()
    if low.endswith("h") or re.search(r"\d\s*(?:uh|nh|mh)$", low):
        return "inductance"
    if low.endswith("f") or re.search(r"\d\s*(?:pf|nf|uf|mf)$", low):
        return "capacitance"
    if low.endswith("ω") or low.endswith("ohm") or re.search(r"\d\s*(?:k|m|r)?ω?$", low):
        return "resistance"
    return ""


def _clean_value(v: Any) -> Any:
    if isinstance(v, str):
        return v.strip()
    return v


def _normalize_row(raw: Dict[str, Any], mapping: Dict[str, str], *,
                   sheet: str, row_no: int, warnings: List[Dict[str, Any]],
                   issues: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """把一行原始表转换成 verify 可消费的目录条目。"""
    def pick(field: str) -> Any:
        for header, canon in mapping.items():
            if canon == field:
                val = raw.get(header)
                if val not in (None, ""):
                    return _clean_value(val)
        return ""

    supplier_pn = str(pick("supplier_pn") or "").strip()
    mpn = str(pick("mpn") or "").strip()
    if not supplier_pn and not mpn:
        if any(str(v or "").strip() for v in raw.values()):
            issues.append({"file": sheet, "row": row_no, "field": "supplier_pn/mpn",
                           "reason": "供应商料号和 MPN 均为空，无法建立目录索引"})
        return None

    category = str(pick("category") or "").strip()
    entry: Dict[str, Any] = {
        "supplier_pn": supplier_pn,
        "supplier": str(pick("supplier") or "").strip(),
        "manufacturer": str(pick("manufacturer") or "").strip(),
        "mpn": mpn,
        "category": category,
        "source_url": str(pick("source_url") or "").strip(),
        "retrieved_at": str(pick("retrieved_at") or "").strip(),
        "source": f"导入目录（{sheet} 第 {row_no} 行）",
        "parameters": {},
        "rawFields": {str(k): _clean_value(v) for k, v in raw.items() if str(k or "").strip()},
    }
    params: Dict[str, Any] = {}
    # 直接给出的 canonical 参数列
    for field in ("resistance", "capacitance", "inductance"):
        val = pick(field)
        if val not in (None, ""):
            params[field] = val
    # nominal_value 依据类别或单位推断主参数
    nominal = pick("nominal_value")
    if nominal not in (None, ""):
        entry["nominal_value"] = nominal
        fam = _guess_family(category, nominal)
        if fam and fam not in params:
            params[fam] = nominal
        elif not fam:
            issues.append({"file": sheet, "row": row_no, "field": "nominal_value",
                           "reason": f"无法判断标称值 {nominal!r} 属于电阻/电容/电感（请补 category 或对应参数列）"})
    for field in ("tolerance", "rated_voltage", "rated_power", "package", "dielectric", "polarity",
                  "isat", "irms", "dcr"):
        val = pick(field)
        if val not in (None, ""):
            out_key = {"rated_voltage": "voltage", "rated_power": "power"}.get(field, field)
            params[out_key] = val
    package = params.pop("package", "")
    if package:
        entry["package"] = package
    # 校验每个参数能否解析；不能解析保留原值并告警，不丢行
    for key, val in params.items():
        if parse_parameter("voltage" if key == "rated_voltage" else
                           "power" if key == "rated_power" else key, val) is None:
            warnings.append({"file": sheet, "row": row_no, "field": key,
                             "reason": f"无法解析参数值 {val!r}，已保留原始值"})
    entry["parameters"] = params
    if "temperature_min" in mapping.values() or "temperature_max" in mapping.values():
        tmin, tmax = pick("temperature_min"), pick("temperature_max")
        if tmin not in (None, ""):
            entry["temperature_min"] = tmin
        if tmax not in (None, ""):
            entry["temperature_max"] = tmax
    return entry


def _merge_duplicate_entries(entries: List[Dict[str, Any]], warnings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """同一 supplier_pn 多行不丢弃：主记录保留首行，其余作为 sources 多来源保留。"""
    by_key: Dict[str, Dict[str, Any]] = {}
    out: List[Dict[str, Any]] = []
    for entry in entries:
        key = str(entry.get("supplier_pn") or entry.get("mpn") or "").strip().upper()
        if not key:
            out.append(entry)
            continue
        if key not in by_key:
            by_key[key] = entry
            out.append(entry)
            continue
        first = by_key[key]
        warnings.append({"field": "supplier_pn", "reason": f"目录存在重复料号 {key}，已合并为多来源记录"})
        sources = first.setdefault("sources", [])
        if not sources:
            # 首行自身也保留为一条来源
            sources.append({
                "name": first.get("source") or "来源1",
                "url": first.get("source_url") or "",
                "retrieved_at": first.get("retrieved_at") or "",
                "parameters": dict(first.get("parameters") or {}),
                "package": first.get("package") or "",
            })
        sources.append({
            "name": entry.get("source") or f"来源{len(sources) + 1}",
            "url": entry.get("source_url") or "",
            "retrieved_at": entry.get("retrieved_at") or "",
            "parameters": dict(entry.get("parameters") or {}),
            "package": entry.get("package") or "",
        })
    return out


def import_catalog(source: Any, *, filename: str = "", manual_mapping: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """从文件路径 / bytes / 文本导入参数目录，返回带 importReport 的标准 JSON 对象。"""
    if isinstance(source, (str, Path)) and Path(str(source)).exists():
        path = Path(str(source))
        filename = filename or path.name
        data = path.read_bytes()
    elif isinstance(source, (bytes, bytearray)):
        data = bytes(source)
    elif isinstance(source, str):
        data = source.encode("utf-8")
    else:
        raise ValueError("参数目录来源应为文件路径、bytes 或文本")

    suffix = Path(filename or "").suffix.lower()
    issues: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    sheets_report: List[Dict[str, Any]] = []
    entries: List[Dict[str, Any]] = []

    # JSON：原样标准化为统一 payload
    if suffix == ".json" or (not suffix and data.lstrip()[:1] in (b"{", b"[")):
        obj = json.loads(_decode_bytes(data))
        if isinstance(obj, dict) and isinstance(obj.get("entries"), (dict, list)):
            inner = obj["entries"]
            pairs = list(inner.items()) if isinstance(inner, dict) else list(enumerate(inner))
            for idx, entry in pairs:
                if not isinstance(entry, dict):
                    continue
                copy = dict(entry)
                if "supplier_pn" not in copy and isinstance(inner, dict):
                    copy["supplier_pn"] = str(idx)
                entries.append(copy)
            return {
                "schemaVersion": CATALOG_SCHEMA_VERSION,
                "name": str(obj.get("name") or Path(filename).stem or "参数目录"),
                "source": str(obj.get("source") or f"本地 JSON 参数目录（{filename or 'catalog.json'}）"),
                "retrieved_at": str(obj.get("retrieved_at") or obj.get("updated_at") or ""),
                "entries": _merge_duplicate_entries(entries, warnings),
                "importReport": {"format": "json", "sheets": [], "mappedFields": {},
                                 "unknownHeaders": [], "issues": issues, "warnings": warnings,
                                 "rowCount": len(entries)},
            }
        if isinstance(obj, list):
            entries = [dict(x) for x in obj if isinstance(x, dict)]
            return {
                "schemaVersion": CATALOG_SCHEMA_VERSION,
                "name": Path(filename).stem or "参数目录",
                "source": f"本地 JSON 参数目录（{filename or 'catalog.json'}）",
                "entries": _merge_duplicate_entries(entries, warnings),
                "importReport": {"format": "json", "sheets": [], "mappedFields": {},
                                 "unknownHeaders": [], "issues": issues, "warnings": warnings,
                                 "rowCount": len(entries)},
            }
        # 单对象简单 {料号: 属性} 形式
        if isinstance(obj, dict):
            entries = [dict(v, supplier_pn=k) for k, v in obj.items() if isinstance(v, dict)]
            return {
                "schemaVersion": CATALOG_SCHEMA_VERSION,
                "name": Path(filename).stem or "参数目录",
                "source": f"本地 JSON 参数目录（{filename or 'catalog.json'}）",
                "entries": entries,
                "importReport": {"format": "json", "sheets": [], "mappedFields": {},
                                 "unknownHeaders": [], "issues": issues, "warnings": warnings,
                                 "rowCount": len(entries)},
            }
        raise ValueError("JSON 参数目录应为对象或数组")

    # CSV / XLSX
    if suffix in {".xlsx", ".xlsm"}:
        sheets = _xlsx_sheets(data)
        fmt = "xlsx"
    else:
        rows = _csv_rows(_decode_bytes(data))
        sheets = [(Path(filename or "catalog.csv").stem, rows)]
        fmt = "csv"

    mapped_fields: Dict[str, str] = {}
    unknown_headers: List[str] = []
    total_rows = 0
    for sheet_name, rows in sheets:
        if not rows:
            continue
        # 跳过全空行找表头
        header_idx = next((i for i, r in enumerate(rows) if any(str(c or "").strip() for c in r)), None)
        if header_idx is None:
            continue
        headers = [str(c or "").strip() for c in rows[header_idx]]
        mapping = map_catalog_headers(headers, manual_mapping)
        if "supplier_pn" not in mapping.values() and "mpn" not in mapping.values():
            # 例如模板里的“填写说明”工作表：没有身份列，不作为数据表导入
            sheets_report.append({"name": sheet_name, "headers": headers, "mapping": mapping,
                                  "unknownHeaders": [], "rows": 0, "skipped": True,
                                  "skipReason": "缺少 supplier_pn / mpn 身份列"})
            continue
        recognized = set(mapping.keys())
        mapped_fields.update(mapping)
        sheet_unknown = [h for h in headers if h and h not in recognized]
        unknown_headers.extend([h for h in sheet_unknown if h not in unknown_headers])
        sheet_rows = 0
        for offset, values in enumerate(rows[header_idx + 1:], start=header_idx + 2):
            if not any(str(c or "").strip() for c in values):
                continue
            sheet_rows += 1
            total_rows += 1
            raw = {headers[i]: _clean_value(values[i]) if i < len(values) else ""
                   for i in range(len(headers)) if headers[i]}
            entry = _normalize_row(raw, mapping, sheet=sheet_name, row_no=offset,
                                   warnings=warnings, issues=issues)
            if entry is not None:
                entries.append(entry)
        sheets_report.append({"name": sheet_name, "headers": headers, "mapping": mapping,
                              "unknownHeaders": sheet_unknown, "rows": sheet_rows})

    entries = _merge_duplicate_entries(entries, warnings)
    if not entries:
        issues.append({"file": filename or "", "row": 0, "field": "",
                       "reason": "未从目录文件中解析到任何有效物料行"})
    return {
        "schemaVersion": CATALOG_SCHEMA_VERSION,
        "name": Path(filename or "参数目录").stem or "参数目录",
        "source": f"导入参数目录（{filename or fmt}）",
        "retrieved_at": datetime.now().strftime("%Y-%m-%d"),
        "entries": entries,
        "importReport": {
            "format": fmt,
            "sheets": sheets_report,
            "mappedFields": mapped_fields,
            "unknownHeaders": unknown_headers,
            "issues": issues,
            "warnings": warnings,
            "rowCount": total_rows,
        },
    }


def catalog_payload_from_file(path: str | Path, manual_mapping: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"参数目录不存在：{p}")
    if p.suffix.lower() == ".json":
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
        if isinstance(obj, dict) and isinstance(obj.get("entries"), (dict, list)):
            return obj
        return import_catalog(p, filename=p.name, manual_mapping=manual_mapping)
    return import_catalog(p, filename=p.name, manual_mapping=manual_mapping)


def catalog_payload_from_bytes(data: bytes, filename: str, manual_mapping: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    return import_catalog(data, filename=filename, manual_mapping=manual_mapping)


def write_catalog_template(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.suffix.lower() in {".xlsx", ".xlsm"}:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill

        wb = Workbook()
        ws = wb.active
        ws.title = "参数目录"
        ws.append(TEMPLATE_HEADERS)
        fill = PatternFill("solid", fgColor="DCE6F1")
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = fill
        for idx, width in enumerate([16, 12, 14, 22, 10, 14, 10, 12, 12, 10, 12, 10, 10, 10, 12, 15, 15, 28, 14], start=1):
            ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = width
        notes = wb.create_sheet("填写说明")
        for row in _TEMPLATE_NOTES:
            notes.append(list(row))
        notes.column_dimensions["A"].width = 22
        notes.column_dimensions["B"].width = 80
        wb.save(p)
    else:
        with p.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(TEMPLATE_HEADERS)
    return p


def validate_catalog_payload(obj: Any) -> Dict[str, Any]:
    """检测目录字段缺失、重复身份、单位歧义和来源冲突。"""
    errors: List[str] = []
    warnings: List[str] = []
    entries: Any = obj
    if isinstance(obj, dict) and isinstance(obj.get("entries"), (dict, list)):
        entries = obj.get("entries")
    if isinstance(entries, dict):
        pairs = list(entries.items())
    elif isinstance(entries, list):
        pairs = [(str(e.get("supplier_pn") or e.get("mpn") or idx + 1), e) for idx, e in enumerate(entries) if isinstance(e, dict)]
    else:
        return {"ok": False, "errors": ["目录应为对象、数组或包含 entries 的 JSON 对象"], "warnings": [],
                "entryCount": 0, "issues": []}

    issues: List[Dict[str, Any]] = []
    seen_supplier: Dict[str, int] = {}
    seen_mpn: Dict[str, List[str]] = {}
    for key, entry in pairs:
        if not isinstance(entry, dict):
            issues.append({"key": str(key), "level": "Error", "reason": "目录条目不是对象"})
            continue
        supplier = str(entry.get("supplier_pn") or (key if not str(key).isdigit() else "") or "").strip().upper()
        mpn = str(entry.get("mpn") or "").strip().upper()
        if supplier:
            seen_supplier[supplier] = seen_supplier.get(supplier, 0) + 1
        if mpn:
            seen_mpn.setdefault(mpn, []).append(supplier or str(key))
        if not supplier and not mpn:
            issues.append({"key": str(key), "level": "Error", "reason": "缺少 supplier_pn 与 mpn"})
        params = entry.get("parameters") if isinstance(entry.get("parameters"), dict) else {}
        # 顶层常见参数也一起检查
        flat = {**entry, **params}
        for field in ("resistance", "capacitance", "inductance", "tolerance", "voltage", "rated_voltage",
                      "power", "rated_power", "isat", "irms", "dcr", "dielectric", "polarity"):
            val = flat.get(field)
            if val in (None, ""):
                continue
            norm = parse_parameter("voltage" if field == "rated_voltage" else
                                   "power" if field == "rated_power" else field, val)
            if norm is None:
                issues.append({"key": str(key), "level": "Warning", "field": field,
                               "reason": f"参数值 {val!r} 无法解析，可能有单位歧义"})
        sources = entry.get("sources")
        if isinstance(sources, list) and len(sources) > 1:
            for field in ("resistance", "capacitance", "inductance", "tolerance", "voltage",
                          "rated_voltage", "power", "rated_power", "isat", "irms", "dcr",
                          "dielectric", "polarity", "package"):
                vals = []
                for src in sources:
                    if not isinstance(src, dict):
                        continue
                    nested = src.get("parameters") if isinstance(src.get("parameters"), dict) else src
                    v = nested.get(field) if field in nested else (src.get("package") if field == "package" else None)
                    if v not in (None, ""):
                        vals.append(v)
                if len({_norm_value(v) for v in vals}) > 1:
                    issues.append({"key": str(key), "level": "Warning", "field": field,
                                   "reason": f"多来源值不一致：{' / '.join(str(v) for v in vals)}"})
    for supplier, count in seen_supplier.items():
        if count > 1:
            issues.append({"key": supplier, "level": "Warning", "reason": f"供应商料号重复 {count} 次"})
    for mpn, keys in seen_mpn.items():
        if len(set(keys)) > 1:
            issues.append({"key": mpn, "level": "Info", "reason": f"多个供应商料号共用同一 MPN：{sorted(set(keys))}"})
    errors = [i["reason"] for i in issues if i["level"] == "Error"]
    warnings = [f"{i.get('key','')}: {i['reason']}" for i in issues if i["level"] in {"Warning", "Info"}]
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "entryCount": len([e for _, e in pairs if isinstance(e, dict)]), "issues": issues}


def _norm_value(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def entries_from_supply_items(items: Any) -> List[Dict[str, Any]]:
    """从已查询的供应链 PartInfo/raw 记录提取可复用字段（仅取真实存在字段）。"""
    out: List[Dict[str, Any]] = []
    for item in items or []:
        if isinstance(item, dict):
            pn = str(item.get("supplier_pn") or item.get("part_number") or "").strip()
            raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
            package = str(item.get("package") or raw.get("encapsulationModel") or "").strip()
            mpn = str(item.get("mpn") or raw.get("productModel") or "").strip()
            manufacturer = str(item.get("manufacturer") or raw.get("brandName") or raw.get("productBrand") or "").strip()
            params = item.get("parameters") if isinstance(item.get("parameters"), dict) else {}
            url = str(item.get("source_url") or (f"https://item.szlcsc.com/{pn}.html" if pn.startswith("C") else ""))
            at = str(item.get("retrieved_at") or "")
        else:
            pn = str(getattr(item, "part_number", "") or "").strip()
            raw = getattr(item, "raw", None) if isinstance(getattr(item, "raw", None), dict) else {}
            package = str(getattr(item, "package", "") or raw.get("encapsulationModel") or "").strip()
            mpn = str(raw.get("productModel") or "").strip()
            manufacturer = str(raw.get("brandName") or raw.get("productBrand") or "").strip()
            params = {}
            url = f"https://item.szlcsc.com/{pn}.html" if pn.startswith("C") else ""
            at = ""
        if not pn and not mpn:
            continue
        entry: Dict[str, Any] = {
            "supplier_pn": pn,
            "supplier": "立创商城",
            "manufacturer": manufacturer,
            "mpn": mpn,
            "category": "",
            "package": package,
            "parameters": dict(params),
            "source": "复用供应链查询结果",
            "source_url": url,
            "retrieved_at": at,
        }
        # raw 中若已经带显式参数键也一并保留（不根据标题猜测）
        for k in ("resistance", "capacitance", "inductance", "tolerance", "voltage",
                  "rated_voltage", "power", "rated_power", "isat", "irms", "dcr",
                  "dielectric", "polarity", "category"):
            if k in raw and raw[k] not in (None, "") and k not in entry["parameters"]:
                entry["parameters"][k] = raw[k]
        out.append(entry)
    return out


def catalog_entries_from_lcsc_cache(part_numbers: Iterable[str], cache_path: Optional[str | Path] = None) -> List[Dict[str, Any]]:
    """从立创本机缓存读取已经查到的料号数据（不发起任何网络请求）。"""
    from .lcsc import default_cache_path

    path = Path(cache_path) if cache_path else default_cache_path()
    if not path.exists():
        return []
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    found: List[Dict[str, Any]] = []
    for pn in part_numbers:
        key = str(pn or "").strip().upper()
        entry = cache.get(key) if isinstance(cache, dict) else None
        if not isinstance(entry, dict) or not entry.get("found"):
            continue
        info = entry.get("info") if isinstance(entry.get("info"), dict) else {}
        raw = info.get("raw") if isinstance(info.get("raw"), dict) else {}
        ts = entry.get("fetched_at")
        at = datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M") if isinstance(ts, (int, float)) else ""
        found.append({
            "supplier_pn": key,
            "supplier": "立创商城",
            "manufacturer": str(raw.get("brandName") or raw.get("productBrand") or ""),
            "mpn": str(raw.get("productModel") or ""),
            "category": "",
            "package": str(info.get("package") or raw.get("encapsulationModel") or ""),
            "parameters": {},
            "source": "立创商城缓存",
            "source_url": f"https://item.szlcsc.com/{key}.html",
            "retrieved_at": at,
        })
    return found