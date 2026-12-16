"""v0.6 采购料号参数交叉核对。

用本地可复现的参数目录（JSON）核对 BOM 中 R/C/L 器件的阻值/容值/感值、精度、
功率、耐压、介质、极性、电流、DCR、封装与料号身份，输出带稳定证据编号的核对
结果、覆盖率摘要和 Markdown / HTML / JSON 报告。

设计边界：
- 只有 BOM 明确写出的要求才核对；目录缺字段只提示「信息不足」，不报错误；
- 查不到料号单独记为 not_in_catalog，不算参数错误；
- 目录提供 ``sources`` 多来源时，若同一参数值冲突，报参数源冲突且不贸然判不符；
- 规则、参数解析与原始目录数据全部本地执行、可复现；不自动选料或推替代料。
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime
from html import escape as html_escape
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .io import load_bom
from .model import BomItem, base_category, infer_category
from .parameters import format_value, parse_parameter
from .rules import _footprint_compatible

VERIFY_SCHEMA_VERSION = "1.0"

# 18 条核对规则（键 → 中文标题/级别/默认建议）
VERIFY_RULES: Dict[str, Dict[str, str]] = {
    "supplier_mpn_mismatch": {
        "title": "采购料号型号不符", "level": "Error",
        "suggestion": "核对采购料号与 BOM 制造商料号是否对应同一器件，确认是否下错料",
    },
    "supplier_manufacturer_mismatch": {
        "title": "采购料号厂商不符", "level": "Warning",
        "suggestion": "确认品牌是否可替代；若为 Second Source 请在 BOM 注释中写明",
    },
    "supplier_category_mismatch": {
        "title": "采购料号类别不符", "level": "Error",
        "suggestion": "检查是否把不同器件族（如电阻/电容/电感）挂到了同一位号",
    },
    "resistance_mismatch": {
        "title": "阻值不符", "level": "Error",
        "suggestion": "确认阻值单位（k/M 大小写）或更换与 BOM 要求一致的料号",
    },
    "resistor_tolerance_mismatch": {
        "title": "电阻精度不足", "level": "Error",
        "suggestion": "目录精度比 BOM 要求更宽；换更高精度料号或确认设计要求",
    },
    "resistor_power_insufficient": {
        "title": "电阻功率不足", "level": "Error",
        "suggestion": "目录额定功率低于 BOM 要求，换更大功率/封装料号或核算降额",
    },
    "capacitance_mismatch": {
        "title": "容值不符", "level": "Error",
        "suggestion": "确认容值单位（p/n/u/m）或更换与 BOM 要求一致的料号",
    },
    "capacitor_voltage_insufficient": {
        "title": "电容耐压不足", "level": "Error",
        "suggestion": "目录额定电压低于 BOM 要求，换更高耐压料号或确认实际工作电压",
    },
    "capacitor_tolerance_mismatch": {
        "title": "电容精度不足", "level": "Warning",
        "suggestion": "目录精度比 BOM 要求更宽；对滤波/定时敏感电路建议换料",
    },
    "capacitor_dielectric_mismatch": {
        "title": "电容介质不符", "level": "Warning",
        "suggestion": "核对介质类型（C0G/X7R/X5R 等）对容值稳定性的要求",
    },
    "capacitor_polarity_mismatch": {
        "title": "电容极性类型不符", "level": "Error",
        "suggestion": "确认钽/电解电容与无极性陶瓷电容不能直接混用",
    },
    "inductance_mismatch": {
        "title": "感值不符", "level": "Error",
        "suggestion": "确认感值单位（uH/nH/mH）或更换与 BOM 要求一致的料号",
    },
    "inductor_isat_insufficient": {
        "title": "电感饱和电流不足", "level": "Error",
        "suggestion": "目录 Isat 低于 BOM 要求，换更大饱和电流电感或核算峰值电流",
    },
    "inductor_irms_insufficient": {
        "title": "电感温升电流不足", "level": "Error",
        "suggestion": "目录 Irms 低于 BOM 要求，换更大额定电流电感",
    },
    "inductor_dcr_exceeded": {
        "title": "电感 DCR 超上限", "level": "Warning",
        "suggestion": "目录直流电阻高于 BOM 上限，核对压降/效率影响或换低 DCR 料号",
    },
    "package_dimension_mismatch": {
        "title": "封装尺寸不符", "level": "Error",
        "suggestion": "确认目录封装与 BOM 封装/焊盘一致，避免贴片装不上",
    },
    "parameter_source_conflict": {
        "title": "目录参数源冲突", "level": "Warning",
        "suggestion": "目录中同一参数在不同来源数值不一致，先人工确认后再用于判定",
    },
    "parameter_verification_incomplete": {
        "title": "采购参数信息不足", "level": "Info",
        "suggestion": "补全目录字段或 BOM 参数要求；缺失项不参与结论",
    },
}

# 参数字段别名归一（覆盖中文/英文表头与常见带单位写法）
_PARAM_ALIASES: Dict[str, Tuple[str, ...]] = {
    "resistance": ("resistance", "res", "r", "阻值", "电阻", "电阻值"),
    "capacitance": ("capacitance", "cap", "c", "容值", "电容", "电容值"),
    "inductance": ("inductance", "ind", "l", "感值", "电感", "电感值"),
    "tolerance": ("tolerance", "tol", "精度", "容差", "误差", "误差范围"),
    "power": ("power", "power_rating", "rated_power", "wattage", "功率", "额定功率"),
    "voltage": ("voltage", "rated_voltage", "withstand_voltage", "耐压", "额定电压", "电压"),
    "isat": ("isat", "saturation_current", "饱和电流", "饱和电流isat"),
    "irms": ("irms", "rms_current", "rated_current", "温升电流", "额定电流", "温升电流irms"),
    "dcr": ("dcr", "dc_resistance", "resistance_dc", "直流电阻", "内阻"),
    "dielectric": ("dielectric", "dielectric_type", "介质", "介质类型", "材质"),
    "polarity": ("polarity", "极性", "极性类型"),
    "package": ("package", "footprint", "封装", "封装尺寸", "封装名称"),
    "mpn": ("mpn", "part_number", "manufacturer_part_number", "mfr_pn", "型号", "料号", "制造商料号"),
    "manufacturer": ("manufacturer", "brand", "mfr", "厂商", "制造商", "品牌"),
    "category": ("category", "type", "分类", "类别", "器件类别"),
}

_PARAM_UNITS = {
    "resistance": "Ω", "capacitance": "F", "inductance": "H", "tolerance": "比例",
    "power": "W", "voltage": "V", "isat": "A", "irms": "A", "dcr": "Ω",
    "dielectric": "", "polarity": "", "package": "",
}
_PARAM_LABELS = {
    "resistance": "阻值", "capacitance": "容值", "inductance": "感值", "tolerance": "精度",
    "power": "功率", "voltage": "耐压", "isat": "饱和电流", "irms": "温升电流",
    "dcr": "DCR", "dielectric": "介质", "polarity": "极性", "package": "封装",
    "mpn": "型号", "manufacturer": "厂商", "category": "类别",
}

_PRIMARY_PARAM = {"电阻": "resistance", "电容": "capacitance", "电感": "inductance"}
_PASSIVE_FAMILIES = set(_PRIMARY_PARAM)

_CATEGORY_HINTS = (
    ("电阻", ("电阻", "resistor", "resistors", "chip resistor", "thick film resistor")),
    ("电容", ("电容", "capacitor", "capacitors", "mlcc", "陶瓷电容", "钽电容", "电解电容", "薄膜电容")),
    ("电感", ("电感", "inductor", "inductors", "功率电感", "贴片电感")),
)


def _canonical_param(name: Any) -> str:
    raw = str(name or "").strip().lower()
    if not raw:
        return ""
    raw = re.sub(r"[\(（].*?[\)）]", "", raw)
    raw = re.sub(r"[\s_\-/]+", "", raw)
    for canon, aliases in _PARAM_ALIASES.items():
        for alias in aliases:
            if raw == re.sub(r"[\s_\-/]+", "", alias.lower()):
                return canon
    return ""


def _norm_id(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _norm_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _family_of_category(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = base_category(text)
    if text in _PASSIVE_FAMILIES:
        return text
    low = text.lower()
    for family, hints in _CATEGORY_HINTS:
        if any(h in low for h in hints):
            return family
    return ""


def _item_family(item: BomItem) -> str:
    cat = item.category or infer_category(item.designators, item.comment, item.value, item.footprint)
    fam = _family_of_category(cat)
    if fam:
        return fam
    # 分类文字解析不出时，再看位号前缀（R/C/L）作为保守兜底
    for des in item.designators:
        prefix = re.match(r"^([A-Za-z]+)", des)
        if not prefix:
            continue
        token = prefix.group(1).upper()
        if token in {"R", "C", "L"}:
            return {"R": "电阻", "C": "电容", "L": "电感"}[token]
    return ""


# ---------------------------------------------------------------------------
# 本地参数目录
# ---------------------------------------------------------------------------

def _entry_get(entry: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in entry and entry.get(key) not in (None, ""):
            return entry.get(key)
    return ""


class ParameterCatalog:
    """本地参数目录：{采购料号: 属性}，也支持 list 或 {"entries":..., "name":...}。"""

    def __init__(self, entries: Iterable[Tuple[str, Dict[str, Any]]], *,
                 name: str = "本地参数目录", source: str = "本地 JSON 目录",
                 retrieved_at: str = "") -> None:
        self.name = name
        self.source = source
        self.retrieved_at = retrieved_at
        self.entries: Dict[str, Dict[str, Any]] = {}
        self.by_mpn: Dict[str, Dict[str, Any]] = {}
        self.by_mpn_all: Dict[str, List[Dict[str, Any]]] = {}
        for key, entry in entries:
            if not isinstance(entry, dict):
                continue
            k = str(key).strip().upper()
            if k in self.entries and self.entries[k] is not entry:
                # 重复 supplier_pn 不静默覆盖：合并为多来源，冲突交给来源冲突规则
                first = self.entries[k]
                sources = first.setdefault("sources", [])
                if not sources:
                    sources.append({
                        "name": first.get("source") or "来源1",
                        "url": first.get("source_url") or first.get("url") or "",
                        "retrieved_at": first.get("retrieved_at") or "",
                        "parameters": dict(first.get("parameters") or {}) if isinstance(first.get("parameters"), dict) else {},
                        "package": first.get("package") or "",
                    })
                sources.append({
                    "name": entry.get("source") or f"来源{len(sources) + 1}",
                    "url": entry.get("source_url") or entry.get("url") or "",
                    "retrieved_at": entry.get("retrieved_at") or "",
                    "parameters": dict(entry.get("parameters") or {}) if isinstance(entry.get("parameters"), dict) else {},
                    "package": entry.get("package") or "",
                })
                entry = first
            else:
                self.entries[k] = entry
            mpn = _norm_id(_entry_get(entry, "mpn", "part_number", "manufacturer_part_number",
                                      "mfr_pn", "manufacturerPartNumber", "型号", "料号"))
            if mpn:
                bucket = self.by_mpn_all.setdefault(mpn, [])
                if all(x is not entry for x in bucket):
                    bucket.append(entry)
                self.by_mpn[mpn] = entry

    @classmethod
    def from_obj(cls, obj: Any, *, name: str = "本地参数目录", source: str = "本地 JSON 目录") -> "ParameterCatalog":
        meta_name = name
        meta_source = source
        meta_at = ""
        import_report: Dict[str, Any] = {}
        raw_entries: Any = obj
        if isinstance(obj, dict) and isinstance(obj.get("entries"), (dict, list)):
            meta_name = str(obj.get("name") or meta_name)
            meta_source = str(obj.get("source") or meta_source)
            meta_at = str(obj.get("retrieved_at") or obj.get("updated_at") or "")
            import_report = obj.get("importReport") if isinstance(obj.get("importReport"), dict) else {}
            raw_entries = obj.get("entries")
        pairs: List[Tuple[str, Dict[str, Any]]] = []
        if isinstance(raw_entries, dict):
            pairs = [(str(k), v) for k, v in raw_entries.items() if isinstance(v, dict)]
        elif isinstance(raw_entries, list):
            for idx, entry in enumerate(raw_entries):
                if not isinstance(entry, dict):
                    continue
                key = _entry_get(entry, "supplier_pn", "supplierPartNumber", "lcsc", "lcsc_pn",
                                 "供应商料号", "采购料号", "mpn", "制造商料号") or f"ITEM-{idx + 1}"
                pairs.append((str(key), entry))
        else:
            raise ValueError("参数目录应为 {料号: 属性} 的 JSON 对象/数组")
        catalog = cls(pairs, name=meta_name, source=meta_source, retrieved_at=meta_at)
        catalog.import_report = import_report
        return catalog

    @classmethod
    def from_file(cls, path: str | Path) -> "ParameterCatalog":
        p = Path(path)
        if p.suffix.lower() not in {".json"}:
            from .catalog import catalog_payload_from_file
            payload = catalog_payload_from_file(p)
            return cls.from_obj(payload, name=p.name, source=f"本地参数目录（{p.name}）")
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
        cat = cls.from_obj(obj, name=p.name, source=f"本地参数目录（{p.name}）")
        cat.import_report = getattr(cat, "import_report", {})
        return cat

    @classmethod
    def from_bytes(cls, data: bytes, filename: str = "catalog", *,
                   manual_mapping: Optional[Dict[str, str]] = None) -> "ParameterCatalog":
        from .catalog import catalog_payload_from_bytes
        payload = catalog_payload_from_bytes(data, filename, manual_mapping=manual_mapping)
        return cls.from_obj(payload, name=str(payload.get("name") or filename),
                            source=str(payload.get("source") or f"导入参数目录（{filename}）"))

    def lookup_detail(self, item: BomItem) -> Dict[str, Any]:
        """返回身份匹配详情：精确供应商料号 > 制造商+MPN > 唯一 MPN；不做部分料号/近似匹配。"""
        sp = str(item.supplier_pn or "").strip().upper()
        if sp and sp in self.entries:
            return {"entry": self.entries[sp], "key": sp, "method": "supplier_pn", "status": "matched", "candidates": []}
        mpn_key = _norm_id(item.mpn)
        if mpn_key and mpn_key in self.by_mpn_all:
            bucket = self.by_mpn_all[mpn_key]
            # 如果 BOM 带厂商，优先与厂商一致的候选；仍不唯一则标歧义
            mfr = _norm_id(item.manufacturer)
            if mfr:
                narrowed = [e for e in bucket
                            if _norm_id(_entry_get(e, "manufacturer", "brand", "厂商", "品牌")) == mfr]
                if len(narrowed) == 1:
                    e = narrowed[0]
                    return {"entry": e, "key": str(_entry_get(e, "supplier_pn") or mpn_key),
                            "method": "manufacturer_mpn", "status": "matched", "candidates": []}
            if len(bucket) == 1 and not sp:
                e = bucket[0]
                return {"entry": e, "key": str(_entry_get(e, "supplier_pn") or item.mpn or mpn_key),
                        "method": "mpn", "status": "matched", "candidates": []}
            if len(bucket) == 1 and sp:
                # 供应商料号没命中但 MPN 唯一：作为候选中高可信匹配，并标明依据
                e = bucket[0]
                return {"entry": e, "key": str(_entry_get(e, "supplier_pn") or item.mpn or mpn_key),
                        "method": "mpn", "status": "matched", "candidates": []}
            cands = [str(_entry_get(e, "supplier_pn") or "") for e in bucket]
            return {"entry": None, "key": "", "method": "mpn", "status": "ambiguous", "candidates": cands}
        if mpn_key and mpn_key in self.entries:
            return {"entry": self.entries[mpn_key], "key": mpn_key, "method": "mpn_key", "status": "matched", "candidates": []}
        return {"entry": None, "key": "", "method": "none", "status": "not_found", "candidates": []}

    def lookup(self, item: BomItem) -> Optional[Dict[str, Any]]:
        detail = self.lookup_detail(item)
        return detail.get("entry") if detail.get("status") == "matched" else None


def load_params_file(path: str | Path) -> Dict[str, Any]:
    """读取可选 BOM 要求参数 JSON（按位号或 supplier_pn/mpn 分组）。"""
    obj = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError("要求参数文件应为 JSON 对象")
    if isinstance(obj.get("requirements"), dict):
        return obj["requirements"]
    return obj


# ---------------------------------------------------------------------------
# 目录解析
# ---------------------------------------------------------------------------

def _catalog_meta(entry: Dict[str, Any], key: str, catalog: ParameterCatalog) -> Dict[str, Any]:
    nested = entry.get("parameters") if isinstance(entry.get("parameters"), dict) else {}
    def pick(canon: str, *keys: str) -> str:
        for k in keys:
            v = entry.get(k)
            if v not in (None, ""):
                return str(v)
        # 嵌套 parameters 里也可能写 mpn/manufacturer/category/package
        for k, v in nested.items():
            if _canonical_param(k) == canon and v not in (None, ""):
                return str(v)
        return ""
    return {
        "supplierPn": key,
        "mpn": pick("mpn", "mpn", "part_number", "manufacturer_part_number", "mfr_pn", "型号", "料号"),
        "manufacturer": pick("manufacturer", "manufacturer", "brand", "mfr", "厂商", "制造商", "品牌"),
        "category": pick("category", "category", "type", "分类", "类别", "器件类别"),
        "package": pick("package", "package", "footprint", "封装", "封装尺寸", "封装名称"),
        "sourceName": str(_entry_get(entry, "source", "sourceName", "来源") or catalog.source),
        "sourceUrl": str(_entry_get(entry, "source_url", "sourceUrl", "url", "链接") or ""),
        "retrievedAt": str(_entry_get(entry, "retrieved_at", "retrievedAt", "updated_at", "数据时间")
                           or catalog.retrieved_at),
    }


def _add_catalog_values(out: Dict[str, List[Dict[str, Any]]], mapping: Dict[str, Any], *,
                        label: str, url: str = "", retrieved_at: str = "") -> None:
    for raw_key, raw_val in mapping.items():
        canon = _canonical_param(raw_key)
        if not canon or canon in {"mpn", "manufacturer", "category", "package"}:
            continue
        value_obj = raw_val
        val_url = url
        val_at = retrieved_at
        if isinstance(raw_val, dict):
            if "value" not in raw_val and "raw" not in raw_val:
                continue
            value_obj = raw_val.get("value", raw_val.get("raw"))
            val_url = str(raw_val.get("url") or raw_val.get("source_url") or val_url)
            val_at = str(raw_val.get("retrieved_at") or raw_val.get("updated_at") or val_at)
        if value_obj is None or str(value_obj).strip() == "":
            continue
        norm = parse_parameter(canon, value_obj)
        out.setdefault(canon, []).append({
            "source": label,
            "url": val_url,
            "retrievedAt": val_at,
            "raw": value_obj,
            "normalized": norm,
        })


def _catalog_parameter_sources(entry: Dict[str, Any], catalog: ParameterCatalog) -> Dict[str, List[Dict[str, Any]]]:
    """收集目录里某参数的多个来源值，供冲突检测与证据链使用。"""
    out: Dict[str, List[Dict[str, Any]]] = {}
    meta_label = str(_entry_get(entry, "source", "sourceName", "来源") or catalog.source)
    meta_url = str(_entry_get(entry, "source_url", "sourceUrl", "url", "链接") or "")
    meta_at = str(_entry_get(entry, "retrieved_at", "retrievedAt", "updated_at", "数据时间")
                  or catalog.retrieved_at)
    # 顶层简写字段 + nested parameters（都视作目录主记录，同值去重）
    _add_catalog_values(out, entry, label=meta_label, url=meta_url, retrieved_at=meta_at)
    for nested_key in ("parameters", "params", "specs", "参数"):
        nested = entry.get(nested_key)
        if isinstance(nested, dict):
            _add_catalog_values(out, nested, label=meta_label, url=meta_url, retrieved_at=meta_at)
    # 多来源 records
    sources = entry.get("sources") or entry.get("sourceRecords") or entry.get("records") or []
    if isinstance(sources, list):
        for idx, src in enumerate(sources):
            if not isinstance(src, dict):
                continue
            label = str(src.get("name") or src.get("source") or src.get("supplier") or f"来源{idx + 1}")
            url = str(src.get("url") or src.get("source_url") or "")
            at = str(src.get("retrieved_at") or src.get("retrievedAt") or src.get("updated_at") or "")
            nested = src.get("parameters") if isinstance(src.get("parameters"), dict) else src
            _add_catalog_values(out, nested, label=label, url=url, retrieved_at=at or meta_at)
    return out


def _values_equal(param: str, a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-18)
    return _norm_text(a) == _norm_text(b)


def _pick_actual(sources: List[Dict[str, Any]], param: str) -> Tuple[Optional[Any], Any, bool, List[Any]]:
    """从多来源记录里选主值并判断冲突；返回 (归一值, 原始值, 是否冲突, 不同值列表)。"""
    valid = [s for s in sources if s.get("normalized") is not None]
    if not valid:
        return None, (sources[0].get("raw") if sources else None), False, []
    primary = valid[0]
    conflict = False
    distinct: List[Any] = []
    for s in valid:
        if not any(_values_equal(param, s["normalized"], d) for d in distinct):
            distinct.append(s["normalized"])
    if len(distinct) > 1:
        conflict = True
    return primary["normalized"], primary.get("raw"), conflict, distinct


# ---------------------------------------------------------------------------
# BOM 要求解析
# ---------------------------------------------------------------------------

def _raw_param_map(item: BomItem) -> Dict[str, Tuple[str, Any]]:
    """从原始行里读取显式参数列（精度/耐压/功率/电流/介质/极性等）。"""
    out: Dict[str, Tuple[str, Any]] = {}
    for raw_key, raw_val in (item.raw or {}).items():
        canon = _canonical_param(raw_key)
        if not canon or canon in {"package"}:
            continue
        if raw_val is None or str(raw_val).strip() == "":
            continue
        # 值/参数列本身由 primary 解析处理；这里只收显式参数列，避免把普通型号列当参数
        if canon in {"mpn", "manufacturer", "category"}:
            continue
        out.setdefault(canon, (str(raw_val), raw_val))
    return out


def _find_in_text(param: str, text: str) -> Optional[Tuple[str, Any]]:
    """从 value/comment 文本里找次参数（精度/功率/耐压/电流/介质/极性）。"""
    if not text:
        return None
    if param == "tolerance":
        m = re.search(r"(?:±|\+/-)?\s*(\d+(?:\.\d+)?)\s*%", text)
        if m:
            raw = m.group(0).strip()
            val = parse_parameter("tolerance", raw)
            if val is not None:
                return raw, val
    elif param == "power":
        m = re.search(r"(?<![A-Za-z0-9])(\d+\s*/\s*\d+\s*[wW]|\d+(?:\.\d+)?\s*(?:mW|MW|W))(?![A-Za-z])", text)
        if m:
            raw = m.group(1).strip()
            val = parse_parameter("power", raw)
            if val is not None:
                return raw, val
    elif param == "voltage":
        m = re.search(r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?\s*(?:m|k)?V(?:DC|AC)?)(?![A-Za-z])", text, re.IGNORECASE)
        if m:
            raw = m.group(1).strip()
            val = parse_parameter("voltage", raw)
            if val is not None:
                return raw, val
    elif param in {"isat", "irms"}:
        m = re.search(r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?\s*(?:m|u)?A)(?![A-Za-z])", text, re.IGNORECASE)
        if m:
            raw = m.group(1).strip()
            val = parse_parameter(param, raw)
            if val is not None:
                return raw, val
    elif param == "dielectric":
        m = re.search(r"(?i)(C0G|NP0|NPO|COG|X7R|X5R|X7S|X6S|X6T|X8R|Y5V|Z5U)", text)
        if m:
            raw = m.group(1)
            return raw, parse_parameter("dielectric", raw)
    elif param == "polarity":
        val = parse_parameter("polarity", text)
        if val is not None:
            return text.strip(), val
    elif param == "dcr":
        # 文本里显式写 DCR 时提取后面的阻值
        m = re.search(r"(?i)dcr\s*[:：]?\s*([0-9.]+\s*(?:m?Ω|m?ohm|m?R)?)", text)
        if m:
            raw = m.group(1).strip()
            val = parse_parameter("dcr", raw)
            if val is not None:
                return raw, val
    return None


def _parse_primary(item: BomItem, family: str, primary: str,
                   extra_params: Optional[Dict[str, Any]]) -> Tuple[Optional[str], Optional[Any]]:
    if isinstance(extra_params, dict):
        for key, val in extra_params.items():
            if _canonical_param(key) == primary and val not in (None, ""):
                return str(val), parse_parameter(primary, val)
    for text in (item.value, item.comment):
        if not text:
            continue
        val = parse_parameter(primary, text)
        if val is not None:
            return text, val
        # 整段解析不出时按空格/标点切 token 再试（例如 "10kΩ 1% 0.1W"）
        for token in re.split(r"[\s,;，；]+", text):
            if not token:
                continue
            val = parse_parameter(primary, token)
            if val is not None:
                return token, val
    # 原始行里若本身就有单独主参数列（如自定义表头）
    raw_map = _raw_param_map(item)
    if primary in raw_map:
        return raw_map[primary]
    return None, None


def _requirements_for_item(item: BomItem, family: str, extra_params: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """构造该 BOM 行明确要求的参数集合。"""
    reqs: Dict[str, Dict[str, Any]] = {}
    primary = _PRIMARY_PARAM[family]
    p_raw, p_val = _parse_primary(item, family, primary, extra_params)
    if p_raw is not None or (item.value or item.comment):
        reqs[primary] = {"raw": p_raw or (item.value or item.comment), "normalized": p_val}

    if isinstance(extra_params, dict):
        for key, val in extra_params.items():
            canon = _canonical_param(key)
            if not canon or canon == primary or canon in {"mpn", "manufacturer", "category", "package"}:
                continue
            if val in (None, ""):
                continue
            # 允许 extra_params 传 {"tolerance":"1%"}；未知自定义 key 忽略
            if canon not in reqs:
                reqs[canon] = {"raw": str(val), "normalized": parse_parameter(canon, val)}

    raw_map = _raw_param_map(item)
    # 文本扫描候选：per family allowed params
    allowed = {
        "电阻": ("tolerance", "power"),
        "电容": ("voltage", "tolerance", "dielectric", "polarity"),
        "电感": ("isat", "irms", "dcr"),
    }[family]
    combined_text = " ".join(x for x in (item.value, item.comment) if x)
    for param in allowed:
        if param in reqs:
            continue
        if param in raw_map:
            raw_txt, val = raw_map[param]
            reqs[param] = {"raw": raw_txt, "normalized": parse_parameter(param, val)}
            continue
        found = _find_in_text(param, combined_text)
        if found:
            reqs[param] = {"raw": found[0], "normalized": found[1]}
    # 电容极性可由分类/注释直接给出（钽/电解 vs MLCC/陶瓷）
    if family == "电容" and "polarity" not in reqs:
        pol_text = " ".join(x for x in (item.category, item.comment, item.value) if x)
        pol = parse_parameter("polarity", pol_text)
        if pol is not None:
            reqs["polarity"] = {"raw": pol_text.strip(), "normalized": pol}
    return reqs


# ---------------------------------------------------------------------------
# 规则判定
# ---------------------------------------------------------------------------

_RULE_BY_PARAM_MISMATCH = {
    "resistance": "resistance_mismatch",
    "capacitance": "capacitance_mismatch",
    "inductance": "inductance_mismatch",
    "voltage": "capacitor_voltage_insufficient",
    "dielectric": "capacitor_dielectric_mismatch",
    "polarity": "capacitor_polarity_mismatch",
    "isat": "inductor_isat_insufficient",
    "irms": "inductor_irms_insufficient",
    "dcr": "inductor_dcr_exceeded",
}


def _rule_for_mismatch(family: str, param: str) -> str:
    if param == "tolerance":
        return "resistor_tolerance_mismatch" if family == "电阻" else "capacitor_tolerance_mismatch"
    if param == "power":
        return "resistor_power_insufficient"
    return _RULE_BY_PARAM_MISMATCH[param]


def _compare_parameter(family: str, param: str, req_val: Any, act_val: Any) -> Tuple[bool, str]:
    """返回 (是否满足, 中文差异说明)。"""
    label = _PARAM_LABELS.get(param, param)
    if param in {"tolerance", "power", "voltage", "isat", "irms"}:
        ok = act_val <= req_val + 1e-12 if param == "tolerance" else act_val >= req_val - 1e-12
        if ok:
            return True, ""
        if param == "tolerance":
            return False, f"要求精度 {format_value(param, req_val)}，目录 {format_value(param, act_val)}（精度更宽）"
        return False, f"要求 {format_value(param, req_val)}，目录 {format_value(param, act_val)}（不足）"
    if param == "dcr":
        ok = act_val <= req_val + 1e-12
        if ok:
            return True, ""
        return False, f"要求 DCR ≤ {format_value(param, req_val)}，目录 {format_value(param, act_val)}（超上限）"
    if param == "dielectric":
        ok = _norm_text(act_val) == _norm_text(req_val)
        return (ok, "" if ok else f"要求介质 {req_val}，目录 {act_val}")
    if param == "polarity":
        ok = _norm_text(act_val) == _norm_text(req_val)
        return (ok, "" if ok else f"要求 {req_val}，目录 {act_val}")
    # 阻容感标称值：允许 0.1% 的浮点/写法误差，不做 2% 宽松等价
    ok = math.isclose(float(act_val), float(req_val), rel_tol=1e-3, abs_tol=1e-18)
    if ok:
        return True, ""
    return False, f"{label}要求 {format_value(param, req_val)}，目录 {format_value(param, act_val)}"


def _package_compatible(catalog_package: str, bom_footprint: str) -> Optional[bool]:
    """封装兼容性：优先复用现有保守归一逻辑；两边原文相同则直接视为一致。"""
    compat = _footprint_compatible(catalog_package, bom_footprint)
    if compat is not None:
        return compat
    a = re.sub(r"[\s\-_/]+", "", str(catalog_package or "").lower())
    b = re.sub(r"[\s\-_/]+", "", str(bom_footprint or "").lower())
    if a and a == b:
        return True
    return None


def _make_issue(rule: str, designators: List[str], message: str,
                *, evidence_id: str = "", parameter: str = "",
                required: Any = None, actual: Any = None) -> Dict[str, Any]:
    meta = VERIFY_RULES[rule]
    return {
        "rule": rule,
        "ruleTitle": meta["title"],
        "level": meta["level"],
        "designators": list(designators),
        "parameter": parameter,
        "required": required,
        "actual": actual,
        "message": message,
        "suggestion": meta["suggestion"],
        "evidenceId": evidence_id,
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def verify_items(items: List[BomItem], catalog: ParameterCatalog,
                 params: Optional[Dict[str, Any]] = None, *,
                 name: str = "BOM") -> Dict[str, Any]:
    """逐行核对 BOM 与采购参数目录，返回完整结构化结果。"""
    params = params or {}
    result_items: List[Dict[str, Any]] = []
    findings: List[Dict[str, Any]] = []
    evidence: List[Dict[str, Any]] = []
    evidence_seq = 0
    coverage: Dict[str, Dict[str, Any]] = {}

    def cov_bump(param: str, outcome: str) -> None:
        row = coverage.setdefault(param, {
            "parameter": param, "label": _PARAM_LABELS.get(param, param), "unit": _PARAM_UNITS.get(param, ""),
            "required": 0, "compared": 0, "matched": 0, "mismatch": 0,
            "missingActual": 0, "missingRequirement": 0, "conflict": 0,
        })
        row["required"] += 1
        if outcome in {"matched", "mismatch", "conflict"}:
            row["compared"] += 1
        if outcome != "matched":
            key = {"mismatch": "mismatch", "missing_actual": "missingActual",
                   "missing_requirement": "missingRequirement", "conflict": "conflict"}.get(outcome)
            if key:
                row[key] += 1
        elif outcome == "matched":
            row["matched"] += 1

    def add_evidence(item: BomItem, key: str, meta: Dict[str, Any], param: str,
                     req_raw: Any, req_norm: Any, act_raw: Any, act_norm: Any,
                     status: str, sources: Optional[List[Dict[str, Any]]] = None,
                     conflict_values: Optional[List[Any]] = None) -> str:
        nonlocal evidence_seq
        evidence_seq += 1
        eid = f"EV-{evidence_seq:06d}"
        src0 = (sources or [{}])[0] if sources else {}
        evidence.append({
            "evidenceId": eid,
            "designators": list(item.designators),
            "supplierPn": item.supplier_pn,
            "mpn": item.mpn,
            "catalogKey": key,
            "parameter": param,
            "label": _PARAM_LABELS.get(param, param),
            "unit": _PARAM_UNITS.get(param, ""),
            "bomRaw": req_raw,
            "bomNormalized": req_norm,
            "catalogRaw": act_raw,
            "catalogNormalized": act_norm,
            "catalogSource": src0.get("source") or meta.get("sourceName") or catalog.name,
            "sourceUrl": src0.get("url") or meta.get("sourceUrl") or "",
            "retrievedAt": src0.get("retrievedAt") or meta.get("retrievedAt") or catalog.retrieved_at,
            "catalogRecord": key,
            "status": status,
            "conflictValues": conflict_values or [],
        })
        return eid

    skipped_non_passive = 0
    skipped_dnp = 0
    not_in_catalog = 0
    no_part_number = 0
    ambiguous_identity = 0
    checked = 0
    matched = 0
    mismatch = 0
    warning_only = 0
    incomplete = 0
    in_catalog_count = 0
    parameter_checks: List[Dict[str, Any]] = []
    check_seq = 0

    def add_check(item: BomItem, parameter: str, *, requirement_available: bool,
                  actual_available: bool, identity_confirmed: bool, comparable: bool,
                  status: str, expected: Any, actual: Any,
                  evidence_ids: Optional[List[str]] = None) -> None:
        nonlocal check_seq
        check_seq += 1
        parameter_checks.append({
            "checkId": f"PC-{check_seq:06d}",
            "componentId": ",".join(item.designators) or (item.supplier_pn or item.mpn or ""),
            "designators": list(item.designators),
            "parameter": parameter,
            "label": _PARAM_LABELS.get(parameter, parameter),
            "applicable": True,
            "requirement_available": bool(requirement_available),
            "actual_available": bool(actual_available),
            "identity_confirmed": bool(identity_confirmed),
            "comparable": bool(comparable),
            "status": status,
            "expected": expected,
            "actual": actual,
            "evidenceIds": list(evidence_ids or []),
        })

    def add_unresolved_checks(item: BomItem, family: str, status: str) -> None:
        """未命中/身份歧义物料：仍按 BOM 明确字段建立检查项，计入总分母。"""
        extra = None
        for key_candidate in [*item.designators, f"supplier_pn:{item.supplier_pn}", f"mpn:{item.mpn}"]:
            if key_candidate and key_candidate in params and isinstance(params[key_candidate], dict):
                extra = params[key_candidate]
                break
        reqs = _requirements_for_item(item, family, extra)
        if item.footprint:
            add_check(item, "package", requirement_available=True, actual_available=False,
                      identity_confirmed=False, comparable=False, status=status,
                      expected=item.footprint, actual=None)
        for field, val in (("mpn", item.mpn), ("manufacturer", item.manufacturer), ("category", family)):
            if str(val or "").strip():
                add_check(item, field, requirement_available=True, actual_available=False,
                          identity_confirmed=False, comparable=False, status=status,
                          expected=val, actual=None)
        for param, req in reqs.items():
            req_norm = req.get("normalized")
            add_check(item, param, requirement_available=req_norm is not None,
                      actual_available=False, identity_confirmed=False, comparable=False,
                      status=status, expected=req.get("raw"), actual=None)

    for item in items:
        family = _item_family(item)
        if not family:
            skipped_non_passive += 1
            result_items.append({
                "designators": list(item.designators), "category": item.category or "",
                "family": "", "supplierPn": item.supplier_pn, "mpn": item.mpn,
                "status": "skipped_non_passive", "issues": [], "comparisons": [],
                "summary": "非 R/C/L 器件，不在采购参数核对范围",
            })
            continue
        if item.assembly_status == "dnp":
            skipped_dnp += 1
            result_items.append({
                "designators": list(item.designators), "category": item.category or family,
                "family": family, "supplierPn": item.supplier_pn, "mpn": item.mpn,
                "status": "skipped_dnp", "issues": [], "comparisons": [],
                "summary": "DNP/不贴装，跳过采购参数核对",
            })
            continue

        extra_params = None
        for key_candidate in [*item.designators, f"supplier_pn:{item.supplier_pn}",
                              f"mpn:{item.mpn}"]:
            if key_candidate and key_candidate in params and isinstance(params[key_candidate], dict):
                extra_params = params[key_candidate]
                break

        entry = catalog.lookup(item)
        detail = catalog.lookup_detail(item)
        if entry is None:
            has_key = bool(str(item.supplier_pn or "").strip() or str(item.mpn or "").strip())
            if not has_key:
                no_part_number += 1
                issue = _make_issue("parameter_verification_incomplete", list(item.designators),
                                    "缺少采购料号/制造商料号，无法从参数目录核对")
                findings.append(issue)
                add_unresolved_checks(item, family, "identity_unresolved")
                result_items.append({
                    "designators": list(item.designators), "category": item.category or family,
                    "family": family, "supplierPn": "", "mpn": "",
                    "status": "incomplete", "issues": [issue], "comparisons": [],
                    "summary": "缺少采购料号/制造商料号，无法核对",
                })
                incomplete += 1
            elif detail.get("status") == "ambiguous":
                ambiguous_identity += 1
                cands = "、".join(detail.get("candidates") or [])
                issue = _make_issue("parameter_verification_incomplete", list(item.designators),
                                    f"制造商料号同时匹配多个目录料号（{cands}），身份存在歧义，未自动选择")
                findings.append(issue)
                add_unresolved_checks(item, family, "ambiguous")
                result_items.append({
                    "designators": list(item.designators), "category": item.category or family,
                    "family": family, "supplierPn": item.supplier_pn, "mpn": item.mpn,
                    "status": "ambiguous_identity", "issues": [issue], "comparisons": [],
                    "summary": f"物料身份存在歧义：多个候选 {cands}",
                })
                incomplete += 1
            else:
                not_in_catalog += 1
                add_unresolved_checks(item, family, "identity_unresolved")
                result_items.append({
                    "designators": list(item.designators), "category": item.category or family,
                    "family": family, "supplierPn": item.supplier_pn, "mpn": item.mpn,
                    "status": "not_in_catalog", "issues": [], "comparisons": [],
                    "summary": "参数目录未收录该料号（不计为参数错误）",
                })
            continue

        match_key = str(detail.get("key") or item.supplier_pn or item.mpn).strip().upper()
        key = match_key
        in_catalog_count += 1
        meta = _catalog_meta(entry, key, catalog)
        cat_sources = _catalog_parameter_sources(entry, catalog)
        issues: List[Dict[str, Any]] = []
        comparisons: List[Dict[str, Any]] = []
        compared_count = 0
        missing_parts: List[str] = []

        # --- 身份类：型号 / 厂商 / 类别 ---
        bom_mpn = str(item.mpn or "").strip()
        if bom_mpn:
            act_mpn = meta["mpn"]
            if not act_mpn:
                cov_bump("mpn", "missing_actual")
                missing_parts.append("型号")
                comparisons.append({"parameter": "mpn", "status": "missing_actual", "required": bom_mpn, "actual": ""})
                add_check(item, "mpn", requirement_available=True, actual_available=False,
                          identity_confirmed=True, comparable=False, status="missing_actual",
                          expected=bom_mpn, actual=None)
            else:
                ok = _norm_id(bom_mpn) == _norm_id(act_mpn)
                eid = add_evidence(item, key, meta, "mpn", bom_mpn, bom_mpn, act_mpn, act_mpn,
                                   "matched" if ok else "mismatch")
                cov_bump("mpn", "matched" if ok else "mismatch")
                comparisons.append({"parameter": "mpn", "status": "matched" if ok else "mismatch",
                                    "required": bom_mpn, "actual": act_mpn, "evidenceId": eid})
                compared_count += 1
                add_check(item, "mpn", requirement_available=True, actual_available=True,
                          identity_confirmed=True, comparable=True,
                          status="match" if ok else "mismatch", expected=bom_mpn, actual=act_mpn,
                          evidence_ids=[eid])
                if not ok:
                    issues.append(_make_issue(
                        "supplier_mpn_mismatch", list(item.designators),
                        f"BOM 制造商料号 {bom_mpn} 与目录型号 {act_mpn} 不一致",
                        evidence_id=eid, parameter="mpn", required=bom_mpn, actual=act_mpn))

        bom_mfr = str(item.manufacturer or "").strip()
        if bom_mfr:
            act_mfr = meta["manufacturer"]
            if not act_mfr:
                cov_bump("manufacturer", "missing_actual")
                missing_parts.append("厂商")
                add_check(item, "manufacturer", requirement_available=True, actual_available=False,
                          identity_confirmed=True, comparable=False, status="missing_actual",
                          expected=bom_mfr, actual=None)
            else:
                a, b = _norm_id(bom_mfr), _norm_id(act_mfr)
                ok = bool(a and b and a == b)
                eid = add_evidence(item, key, meta, "manufacturer", bom_mfr, bom_mfr, act_mfr, act_mfr,
                                   "matched" if ok else "mismatch")
                cov_bump("manufacturer", "matched" if ok else "mismatch")
                comparisons.append({"parameter": "manufacturer", "status": "matched" if ok else "mismatch",
                                    "required": bom_mfr, "actual": act_mfr, "evidenceId": eid})
                compared_count += 1
                add_check(item, "manufacturer", requirement_available=True, actual_available=True,
                          identity_confirmed=True, comparable=True,
                          status="match" if ok else "mismatch", expected=bom_mfr, actual=act_mfr,
                          evidence_ids=[eid])
                if not ok:
                    issues.append(_make_issue(
                        "supplier_manufacturer_mismatch", list(item.designators),
                        f"BOM 厂商 {bom_mfr} 与目录厂商 {act_mfr} 不一致",
                        evidence_id=eid, parameter="manufacturer", required=bom_mfr, actual=act_mfr))

        act_family = _family_of_category(meta["category"]) if meta["category"] else ""
        if meta["category"]:
            ok = bool(act_family and act_family == family)
            eid = add_evidence(item, key, meta, "category", family, family, meta["category"], act_family or meta["category"],
                               "matched" if ok else "mismatch")
            cov_bump("category", "matched" if ok else "mismatch")
            comparisons.append({"parameter": "category", "status": "matched" if ok else "mismatch",
                                "required": family, "actual": meta["category"], "evidenceId": eid})
            compared_count += 1
            add_check(item, "category", requirement_available=True, actual_available=True,
                      identity_confirmed=True, comparable=True,
                      status="match" if ok else "mismatch", expected=family,
                      actual=meta["category"], evidence_ids=[eid])
            if not ok:
                issues.append(_make_issue(
                    "supplier_category_mismatch", list(item.designators),
                    f"BOM 类别 {family} 与目录类别 {meta['category']} 不一致",
                    evidence_id=eid, parameter="category", required=family, actual=meta["category"]))
        else:
            cov_bump("category", "missing_actual")
            missing_parts.append("类别")
            add_check(item, "category", requirement_available=True, actual_available=False,
                      identity_confirmed=True, comparable=False, status="missing_actual",
                      expected=family, actual=None)

        # --- 封装 ---
        if item.footprint:
            act_pkg = meta["package"]
            if not act_pkg:
                cov_bump("package", "missing_actual")
                missing_parts.append("封装")
                add_check(item, "package", requirement_available=True, actual_available=False,
                          identity_confirmed=True, comparable=False, status="missing_actual",
                          expected=item.footprint, actual=None)
            else:
                compat = _package_compatible(act_pkg, item.footprint)
                if compat is None:
                    cov_bump("package", "missing_requirement")
                    missing_parts.append("封装无法判定")
                    add_check(item, "package", requirement_available=True, actual_available=True,
                              identity_confirmed=True, comparable=False, status="ambiguous",
                              expected=item.footprint, actual=act_pkg)
                else:
                    ok = bool(compat)
                    eid = add_evidence(item, key, meta, "package", item.footprint, item.footprint,
                                       act_pkg, act_pkg, "matched" if ok else "mismatch")
                    cov_bump("package", "matched" if ok else "mismatch")
                    comparisons.append({"parameter": "package", "status": "matched" if ok else "mismatch",
                                        "required": item.footprint, "actual": act_pkg, "evidenceId": eid})
                    compared_count += 1
                    add_check(item, "package", requirement_available=True, actual_available=True,
                              identity_confirmed=True, comparable=True,
                              status="match" if ok else "mismatch", expected=item.footprint,
                              actual=act_pkg, evidence_ids=[eid])
                    if not ok:
                        issues.append(_make_issue(
                            "package_dimension_mismatch", list(item.designators),
                            f"BOM 封装 {item.footprint} 与目录封装 {act_pkg} 不兼容",
                            evidence_id=eid, parameter="package", required=item.footprint, actual=act_pkg))

        # --- 参数类 ---
        reqs = _requirements_for_item(item, family, extra_params)
        for param, req in reqs.items():
            req_raw, req_norm = req.get("raw"), req.get("normalized")
            if req_norm is None:
                cov_bump(param, "missing_requirement")
                missing_parts.append(f"{_PARAM_LABELS.get(param, param)}要求无法解析")
                comparisons.append({"parameter": param, "status": "missing_requirement",
                                    "required": req_raw, "actual": None})
                add_check(item, param, requirement_available=False, actual_available=False,
                          identity_confirmed=True, comparable=False, status="missing_requirement",
                          expected=req_raw, actual=None)
                continue
            sources = cat_sources.get(param, [])
            act_norm, act_raw, conflict, distinct = _pick_actual(sources, param)
            if act_norm is None:
                cov_bump(param, "missing_actual")
                missing_parts.append(_PARAM_LABELS.get(param, param))
                eid = add_evidence(item, key, meta, param, req_raw, req_norm,
                                   act_raw, None, "missing_actual", sources)
                comparisons.append({"parameter": param, "status": "missing_actual",
                                    "required": req_raw, "actual": act_raw, "evidenceId": eid})
                add_check(item, param, requirement_available=True, actual_available=False,
                          identity_confirmed=True, comparable=False, status="missing_actual",
                          expected=req_raw, actual=act_raw, evidence_ids=[eid])
                continue
            if conflict:
                eid = add_evidence(item, key, meta, param, req_raw, req_norm,
                                   act_raw, act_norm, "conflict", sources, distinct)
                cov_bump(param, "conflict")
                compared_count += 1
                comparisons.append({"parameter": param, "status": "conflict",
                                    "required": req_raw, "actual": act_raw, "evidenceId": eid})
                add_check(item, param, requirement_available=True, actual_available=True,
                          identity_confirmed=True, comparable=False, status="source_conflict",
                          expected=req_raw, actual=act_raw, evidence_ids=[eid])
                rendered = " / ".join(format_value(param, v) if isinstance(v, (int, float)) else str(v) for v in distinct)
                issues.append(_make_issue(
                    "parameter_source_conflict", list(item.designators),
                    f"{_PARAM_LABELS.get(param, param)} 在目录多来源中不一致：{rendered}",
                    evidence_id=eid, parameter=param, required=req_raw, actual=rendered))
                continue
            ok, diff = _compare_parameter(family, param, req_norm, act_norm)
            eid = add_evidence(item, key, meta, param, req_raw, req_norm,
                               act_raw, act_norm, "matched" if ok else "mismatch", sources)
            cov_bump(param, "matched" if ok else "mismatch")
            compared_count += 1
            comparisons.append({"parameter": param, "status": "matched" if ok else "mismatch",
                                "required": req_raw, "actual": act_raw, "evidenceId": eid})
            threshold = param in {"tolerance", "power", "voltage", "isat", "irms", "dcr"}
            check_status = ("meets_requirement" if threshold else "match") if ok else "mismatch"
            add_check(item, param, requirement_available=True, actual_available=True,
                      identity_confirmed=True, comparable=True, status=check_status,
                      expected=req_raw, actual=act_raw, evidence_ids=[eid])
            if not ok:
                issues.append(_make_issue(
                    _rule_for_mismatch(family, param), list(item.designators), diff,
                    evidence_id=eid, parameter=param, required=req_raw, actual=act_raw))

        if missing_parts:
            # 每个 BOM 行最多一条「信息不足」Info，避免 5 个缺字段刷 5 条
            uniq = list(dict.fromkeys(missing_parts))
            issues.append(_make_issue(
                "parameter_verification_incomplete", list(item.designators),
                "目录/BOM 缺少可核对信息：" + "、".join(uniq) + "（未做结论，不误判为不符）",
                parameter="|".join(uniq)))

        issues_sorted = sorted(issues, key=lambda x: ({"Error": 0, "Warning": 1, "Info": 2}.get(x["level"], 3), x["rule"]))
        findings.extend(issues_sorted)
        has_err = any(x["level"] == "Error" for x in issues_sorted)
        has_warn = any(x["level"] == "Warning" for x in issues_sorted)
        if has_err:
            status = "mismatch"; mismatch += 1; checked += 1
        elif has_warn:
            status = "warning"; warning_only += 1; checked += 1
        elif compared_count > 0 and not has_err:
            # 有实际比对且无 Error/Warning（可能伴随 Info 信息不足）
            status = "match" if not issues_sorted else "incomplete"
            if status == "match":
                matched += 1; checked += 1
            else:
                incomplete += 1; checked += 1
        else:
            status = "incomplete"; incomplete += 1
        result_items.append({
            "designators": list(item.designators),
            "category": item.category or family,
            "family": family,
            "supplierPn": item.supplier_pn,
            "mpn": item.mpn,
            "status": status,
            "issues": issues_sorted,
            "comparisons": comparisons,
            "summary": f"比对 {compared_count} 项参数/字段",
        })

    # 覆盖率百分比
    coverage_rows = []
    for param in sorted(coverage.keys(), key=lambda p: list(_PARAM_LABELS).index(p) if p in _PARAM_LABELS else 99):
        row = coverage[param]
        row["coveragePercent"] = round(row["compared"] * 100.0 / row["required"], 1) if row["required"] else None
        coverage_rows.append(row)

    required_total = sum(r["required"] for r in coverage_rows)
    compared_total = sum(r["compared"] for r in coverage_rows)
    missing_actual_total = sum(r["missingActual"] for r in coverage_rows)
    missing_req_total = sum(r["missingRequirement"] for r in coverage_rows)
    conflict_total = sum(r["conflict"] for r in coverage_rows)
    count_levels = {"Error": 0, "Warning": 0, "Info": 0}
    for f in findings:
        count_levels[f["level"]] = count_levels.get(f["level"], 0) + 1

    # ---- v0.6.1 新口径：按实际检查项统计，未匹配/冲突/缺值不再被算作已完成 ----
    def _metric(key: str, label: str, num: int, den: int, scope: str) -> Dict[str, Any]:
        return {"key": key, "label": label, "numerator": num, "denominator": den,
                "percentage": round(num * 100.0 / den, 1) if den else None, "scope": scope}

    applicable_total = len(parameter_checks)
    req_available_total = sum(1 for c in parameter_checks if c["requirement_available"])
    actual_available_total = sum(1 for c in parameter_checks
                                 if c["requirement_available"] and c["actual_available"])
    comparable_total = sum(1 for c in parameter_checks if c["comparable"])
    completed_statuses = {"match", "meets_requirement", "mismatch"}
    completed_total = sum(1 for c in parameter_checks if c["status"] in completed_statuses)
    conforming_total = sum(1 for c in parameter_checks if c["status"] in {"match", "meets_requirement"})
    judged_total = completed_total
    identity_den = max(0, (len(items) - skipped_non_passive) - skipped_dnp)
    status_counts: Dict[str, int] = {}
    for c in parameter_checks:
        status_counts[c["status"]] = status_counts.get(c["status"], 0) + 1
    metrics = {
        "identity_match_rate": _metric(
            "identity_match_rate", "物料身份匹配率", in_catalog_count, identity_den,
            "目录精确匹配的被动器件行 ÷ 应核对的被动器件行（排除 DNP）"),
        "requirement_coverage": _metric(
            "requirement_coverage", "设计要求完整率", req_available_total, applicable_total,
            "BOM 明确声明且可解析的字段数 ÷ 全部适用的 BOM 声明字段数"),
        "catalog_parameter_coverage": _metric(
            "catalog_parameter_coverage", "目录参数完整率", actual_available_total, req_available_total,
            "目录可获得实际值的字段数 ÷ 有明确设计要求的字段数"),
        "comparable_rate": _metric(
            "comparable_rate", "参数可比较率", comparable_total, applicable_total,
            "身份确认、双方有值且无来源冲突的字段数 ÷ 全部适用检查项"),
        "verification_completion_rate": _metric(
            "verification_completion_rate", "参数核对完成率", completed_total, applicable_total,
            "(一致+满足要求+明确不符) 检查项 ÷ 全部适用检查项；未匹配/冲突/缺值不算完成"),
        "parameter_conformance_rate": _metric(
            "parameter_conformance_rate", "参数符合率", conforming_total, judged_total,
            "(一致+满足要求) ÷ (一致+满足要求+明确不符)；无已判断项时为 N/A"),
    }

    summary = {
        "bomItems": len(items),
        "passiveItems": len(items) - skipped_non_passive,
        "inCatalog": in_catalog_count,
        "checked": checked,
        "matched": matched,
        "mismatch": mismatch,
        "warning": warning_only,
        "incomplete": incomplete,
        "notInCatalog": not_in_catalog,
        "noPartNumber": no_part_number,
        "ambiguousIdentity": ambiguous_identity,
        "skippedNonPassive": skipped_non_passive,
        "skippedDnp": skipped_dnp,
        "errorCount": count_levels.get("Error", 0),
        "warningCount": count_levels.get("Warning", 0),
        "infoCount": count_levels.get("Info", 0),
        "parameterCheckCount": applicable_total,
        "checkStatusCounts": status_counts,
        "metrics": metrics,
        "coverage": {
            # 兼容 v0.6.0 字段；仅统计已命中目录物料的参数可比较率，不能当作全 BOM 覆盖率
            "scope": "legacy_hit_only",
            "scopeNote": "旧口径仅统计目录已命中的被动件字段；全 BOM 请同时看 metrics.verification_completion_rate",
            "required": required_total,
            "compared": compared_total,
            "matched": sum(r["matched"] for r in coverage_rows),
            "mismatch": sum(r["mismatch"] for r in coverage_rows),
            "missingActual": missing_actual_total,
            "missingRequirement": missing_req_total,
            "conflict": conflict_total,
            "percent": round(compared_total * 100.0 / required_total, 1) if required_total else None,
        },
    }

    return {
        "schemaVersion": VERIFY_SCHEMA_VERSION,
        "mode": "offline_catalog",
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": name,
        "catalog": {
            "name": catalog.name,
            "source": catalog.source,
            "retrievedAt": catalog.retrieved_at,
            "entries": len(catalog.entries),
            "importReport": getattr(catalog, "import_report", {}) or {},
        },
        "summary": summary,
        "coverage": coverage_rows,
        "parameterChecks": parameter_checks,
        "rules": {k: {"title": v["title"], "level": v["level"]} for k, v in VERIFY_RULES.items()},
        "items": result_items,
        "findings": findings,
        "evidence": evidence,
    }


def verify_bom_file(path: str | Path, catalog: ParameterCatalog,
                    params_path: Optional[str | Path] = None) -> Dict[str, Any]:
    p = Path(path)
    items = load_bom(p)
    params = load_params_file(params_path) if params_path else None
    return verify_items(items, catalog, params, name=p.name)


def _parse_csv_text(text: str, name: str) -> List[BomItem]:
    """把页面/API 传来的 CSV 文本解析成 BomItem（支持 BOM/GBK 文本可另处理）。"""
    import csv
    from io import StringIO

    from .io import _row_to_item, map_headers

    text = text.lstrip("\ufeff")
    sample = text.splitlines()[0] if text.splitlines() else ""
    delimiter = "\t" if "\t" in sample else ","
    reader = csv.DictReader(StringIO(text), delimiter=delimiter)
    mapping = map_headers(reader.fieldnames or [])
    return [
        _row_to_item(row, mapping, name, idx)
        for idx, row in enumerate(reader, start=2)
        if any(str(v or "").strip() for v in row.values())
    ]


def verify_bom_text(text: str, catalog: ParameterCatalog,
                    params: Optional[Dict[str, Any]] = None,
                    name: str = "BOM") -> Dict[str, Any]:
    items = _parse_csv_text(text, name)
    return verify_items(items, catalog, params, name=name)


# ---------------------------------------------------------------------------
# 报告输出
# ---------------------------------------------------------------------------

def _md_escape(text: Any) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ")


def verification_markdown(result: Dict[str, Any]) -> str:
    s = result.get("summary") or {}
    cov = s.get("coverage") or {}
    lines = [
        f"# 采购料号参数核对报告 · {result.get('name', 'BOM')}",
        "",
        f"- 生成时间：{result.get('generatedAt', '')}",
        f"- 参数目录：{result.get('catalog', {}).get('name', '')}（{result.get('catalog', {}).get('entries', 0)} 条）",
        f"- 摘要：BOM {s.get('bomItems', 0)} 行 · 被动器件 {s.get('passiveItems', 0)} 行 · 已核对 {s.get('checked', 0)} 行 · "
        f"一致 {s.get('matched', 0)} · 不符 {s.get('mismatch', 0)} · 仅警告 {s.get('warning', 0)} · "
        f"信息不足 {s.get('incomplete', 0)} · 目录未收录 {s.get('notInCatalog', 0)} · 跳过 DNP {s.get('skippedDnp', 0)}",
        f"- 问题计数：Error {s.get('errorCount', 0)} · Warning {s.get('warningCount', 0)} · Info {s.get('infoCount', 0)}",
        f"- 参数覆盖率（旧口径，仅目录已命中物料）：{cov.get('percent', 'N/A')}%（已比对 {cov.get('compared', 0)} / 要求 {cov.get('required', 0)}，"
        f"目录缺字段 {cov.get('missingActual', 0)}，要求/封装无法判定 {cov.get('missingRequirement', 0)}）",
        "",
        "## 可信度指标（v0.6.1 新口径）",
        "",
        "| 指标 | 分子/分母 | 比例 | 统计口径 |",
        "|---|---:|---:|---|",
    ]
    for m in (s.get("metrics") or {}).values():
        pct = "N/A" if m.get("percentage") is None else f"{m['percentage']}%"
        lines.append(f"| {_md_escape(m.get('label'))} | {m.get('numerator', 0)} / {m.get('denominator', 0)} | {pct} | {_md_escape(m.get('scope'))} |")
    lines += [
        "",
        "## 参数覆盖率（旧口径：仅目录已命中物料）",
        "",
        "| 参数 | 要求数 | 已比对 | 一致 | 不符 | 缺失目录值 | 未判定 | 冲突 | 覆盖率 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in result.get("coverage") or []:
        pct = "N/A" if row.get("coveragePercent") is None else f"{row['coveragePercent']}%"
        lines.append(
            f"| {_md_escape(row.get('label', row.get('parameter')))} | {row.get('required', 0)} | {row.get('compared', 0)} | "
            f"{row.get('matched', 0)} | {row.get('mismatch', 0)} | {row.get('missingActual', 0)} | "
            f"{row.get('missingRequirement', 0)} | {row.get('conflict', 0)} | {pct} |"
        )
    lines += ["", "## 问题清单", ""]
    findings = result.get("findings") or []
    if findings:
        lines += ["| 级别 | 位号 | 规则 | 说明 | 要求 | 目录值 | 证据 | 建议 |",
                  "|---|---|---|---|---|---|---|---|"]
        for f in findings:
            lines.append(
                f"| {_md_escape(f.get('level'))} | {_md_escape(', '.join(f.get('designators') or []))} | "
                f"{_md_escape(f.get('ruleTitle'))} | {_md_escape(f.get('message'))} | "
                f"{_md_escape(f.get('required'))} | {_md_escape(f.get('actual'))} | "
                f"{_md_escape(f.get('evidenceId'))} | {_md_escape(f.get('suggestion'))} |"
            )
    else:
        lines.append("未发现采购参数不符或信息不足项。")

    missing = [it for it in (result.get("items") or []) if it.get("status") == "not_in_catalog"]
    if missing:
        lines += ["", "## 目录未收录料号（不计为参数错误）", "", "| 位号 | 供应商料号 | 制造商料号 |", "|---|---|---|"]
        for it in missing:
            lines.append(f"| {_md_escape(', '.join(it.get('designators') or []))} | {_md_escape(it.get('supplierPn'))} | {_md_escape(it.get('mpn'))} |")

    lines += ["", "## 逐行核对结果", "", "| 位号 | 分类 | 供应商料号 | 状态 | 说明 |", "|---|---|---|---|---|"]
    for it in result.get("items") or []:
        if it.get("status") in {"skipped_non_passive", "skipped_dnp"}:
            continue
        lines.append(
            f"| {_md_escape(', '.join(it.get('designators') or []))} | {_md_escape(it.get('family') or it.get('category'))} | "
            f"{_md_escape(it.get('supplierPn'))} | {_md_escape(it.get('status'))} | {_md_escape(it.get('summary'))} |"
        )
    lines += ["", "## 证据链", "",
              "| 证据编号 | 位号 | 参数 | BOM 原值 | BOM 归一值 | 目录原值 | 目录归一值 | 单位 | 状态 | 来源 | 数据时间 |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for ev in result.get("evidence") or []:
        unit = ev.get("unit") or ""
        bom_norm = ev.get("bomNormalized")
        cat_norm = ev.get("catalogNormalized")
        if ev.get("parameter") == "tolerance":
            bom_norm = f"{bom_norm * 100:g}%" if isinstance(bom_norm, (int, float)) else bom_norm
            cat_norm = f"{cat_norm * 100:g}%" if isinstance(cat_norm, (int, float)) else cat_norm
        lines.append(
            f"| {ev['evidenceId']} | {_md_escape(', '.join(ev.get('designators') or []))} | {_md_escape(ev.get('label'))} | "
            f"{_md_escape(ev.get('bomRaw'))} | {_md_escape(bom_norm)} | {_md_escape(ev.get('catalogRaw'))} | "
            f"{_md_escape(cat_norm)} | {_md_escape(unit)} | {_md_escape(ev.get('status'))} | "
            f"{_md_escape(ev.get('catalogSource'))} | {_md_escape(ev.get('retrievedAt'))} |"
        )
    return "\n".join(lines) + "\n"


def verification_html(result: Dict[str, Any]) -> str:
    s = result.get("summary") or {}
    cov = s.get("coverage") or {}
    rows = []
    for f in result.get("findings") or []:
        rows.append(
            "<tr>"
            f"<td><span class='badge {html_escape(f.get('level',''))}'>{html_escape(f.get('level',''))}</span></td>"
            f"<td class='mono'>{html_escape(', '.join(f.get('designators') or []))}</td>"
            f"<td>{html_escape(f.get('ruleTitle',''))}</td>"
            f"<td>{html_escape(f.get('message',''))}</td>"
            f"<td class='mono'>{html_escape(f.get('evidenceId',''))}</td>"
            f"<td class='muted'>{html_escape(f.get('suggestion',''))}</td>"
            "</tr>"
        )
    cov_rows = []
    for r in result.get("coverage") or []:
        pct = "N/A" if r.get("coveragePercent") is None else f"{r['coveragePercent']}%"
        cov_rows.append(
            "<tr>" + "".join(f"<td>{html_escape(str(x))}</td>" for x in [
                r.get("label", r.get("parameter")), r.get("required", 0), r.get("compared", 0),
                r.get("matched", 0), r.get("mismatch", 0), r.get("missingActual", 0),
                r.get("missingRequirement", 0), r.get("conflict", 0), pct,
            ]) + "</tr>"
        )
    ev_rows = []
    metric_cards = []
    for m in (s.get("metrics") or {}).values():
        pct = "N/A" if m.get("percentage") is None else f"{m['percentage']}%"
        metric_cards.append(
            f"<div class='stat'><span>{html_escape(m.get('label',''))}</span><b>{html_escape(pct)}</b>"
            f"<small>{m.get('numerator',0)} / {m.get('denominator',0)}</small></div>"
        )
    for ev in result.get("evidence") or []:
        unit = ev.get("unit") or ""
        bom_norm = ev.get("bomNormalized")
        cat_norm = ev.get("catalogNormalized")
        if ev.get("parameter") == "tolerance":
            bom_norm = f"{bom_norm * 100:g}%" if isinstance(bom_norm, (int, float)) else bom_norm
            cat_norm = f"{cat_norm * 100:g}%" if isinstance(cat_norm, (int, float)) else cat_norm
        ev_rows.append(
            "<tr>"
            f"<td class='mono'>{html_escape(ev.get('evidenceId',''))}</td>"
            f"<td class='mono'>{html_escape(', '.join(ev.get('designators') or []))}</td>"
            f"<td>{html_escape(ev.get('label',''))}</td>"
            f"<td>{html_escape(str(ev.get('bomRaw') or '—'))}</td>"
            f"<td>{html_escape('—' if bom_norm is None else str(bom_norm))}</td>"
            f"<td>{html_escape(str(ev.get('catalogRaw') or '—'))}</td>"
            f"<td>{html_escape('—' if cat_norm is None else str(cat_norm))}</td>"
            f"<td>{html_escape(unit)}</td>"
            f"<td>{html_escape(ev.get('status',''))}</td>"
            f"<td>{html_escape(ev.get('catalogSource',''))}</td>"
            f"<td>{html_escape(ev.get('retrievedAt',''))}</td>"
            "</tr>"
        )
    issues_html = (
        "<table><thead><tr><th>级别</th><th>位号</th><th>规则</th><th>说明</th><th>证据</th><th>建议</th></tr></thead><tbody>"
        + "".join(rows) + "</tbody></table>"
    ) if rows else "<p class='muted'>未发现采购参数不符或信息不足项。</p>"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>EasyBOM 采购参数核对报告 · {html_escape(result.get('name','BOM'))}</title>
<style>
body{{font-family:"Microsoft YaHei UI",Segoe UI,sans-serif;margin:24px;color:#1f2933;background:#f7f9fb}}
h1{{font-size:22px;color:#16324f}} h2{{font-size:16px;margin-top:24px;color:#16324f}}
.card{{background:#fff;border:1px solid #d9e2ec;border-radius:8px;padding:14px;margin:12px 0}}
.stats{{display:flex;gap:12px;flex-wrap:wrap}} .stat{{background:#fff;border:1px solid #d9e2ec;border-radius:8px;padding:10px 14px;min-width:110px}}
.stat b{{display:block;font-size:19px;color:#16324f}} .stat span{{font-size:12px;color:#627d98}}
table{{border-collapse:collapse;width:100%;background:#fff;font-size:13px}}
th,td{{border:1px solid #d9e2ec;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#eef2f6;color:#334e68}} .mono{{font-family:Consolas,monospace}}
.muted{{color:#627d98}} .badge{{display:inline-block;padding:1px 6px;border-radius:4px;font-size:12px}}
.badge.Error{{background:#ffe3e3;color:#b42318}} .badge.Warning{{background:#fff4d6;color:#8a5a00}} .badge.Info{{background:#e3f2fd;color:#175cd3}}
</style></head><body>
<h1>EasyBOM 采购料号参数核对报告</h1>
<p class="muted">{html_escape(result.get('name','BOM'))} · 生成时间 {html_escape(result.get('generatedAt',''))} · 参数目录 {html_escape(result.get('catalog',{}).get('name',''))}（{result.get('catalog',{}).get('entries',0)} 条）</p>
<div class="stats">
<div class="stat"><span>BOM 行 / 被动器件</span><b>{s.get('bomItems',0)} / {s.get('passiveItems',0)}</b></div>
<div class="stat"><span>已核对</span><b>{s.get('checked',0)}</b></div>
<div class="stat"><span>一致</span><b>{s.get('matched',0)}</b></div>
<div class="stat"><span>不符</span><b>{s.get('mismatch',0)}</b></div>
<div class="stat"><span>Error / Warning / Info</span><b>{s.get('errorCount',0)} / {s.get('warningCount',0)} / {s.get('infoCount',0)}</b></div>
<div class="stat"><span>旧口径覆盖率（仅命中目录）</span><b>{cov.get('percent', 'N/A')}%</b></div>
</div>
<h2>可信度指标（v0.6.1 新口径）</h2>
<div class="stats">{''.join(metric_cards)}</div>
<h2>问题清单</h2>{issues_html}
<h2>参数覆盖率（旧口径：仅目录已命中物料）</h2>
<table><thead><tr><th>参数</th><th>要求</th><th>已比对</th><th>一致</th><th>不符</th><th>缺目录值</th><th>未判定</th><th>冲突</th><th>覆盖率</th></tr></thead>
<tbody>{''.join(cov_rows)}</tbody></table>
<h2>证据链</h2>
<table><thead><tr><th>证据编号</th><th>位号</th><th>参数</th><th>BOM 原值</th><th>BOM 归一值</th><th>目录原值</th><th>目录归一值</th><th>单位</th><th>状态</th><th>来源</th><th>数据时间</th></tr></thead>
<tbody>{''.join(ev_rows)}</tbody></table>
<p class="muted">本报告由 EasyBOM v0.6.1 离线核对生成；只有 BOM 明确写出的要求才核对，目录缺字段只提示信息不足，查不到料号单独列为目录未收录；未匹配、来源冲突与缺失值不计入核对完成率。</p>
</body></html>"""


def write_verification_report(result: Dict[str, Any], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    suffix = p.suffix.lower()
    if suffix == ".json":
        p.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    elif suffix in {".html", ".htm"}:
        p.write_text(verification_html(result), encoding="utf-8")
    else:
        p.write_text(verification_markdown(result), encoding="utf-8")
    return p