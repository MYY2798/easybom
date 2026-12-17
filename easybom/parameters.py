"""采购参数归一与解析（v0.6）。

集中处理 R/C/L 及常用额定参数的文本解析，作为采购料号参数交叉核对的唯一
数值口径。解析原则：
- 识别不出返回 ``None``，绝不猜测；
- 电阻区分大小写单位前缀：``M`` = 兆欧，``m`` = 毫欧（同时兼容 ``meg``）；
- 输出统一到 SI 基数单位：电阻 Ω、电容 F、电感 H、功率 W、电压 V、电流 A；
  精度输出为小数（1% → 0.01），DCR 输出 Ω。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

# ---------------------------------------------------------------------------
# 基础清洗
# ---------------------------------------------------------------------------

_TOL_TOKEN_RE = re.compile(r"[±]?\s*\d+(?:\.\d+)?\s*%")


def _clean(text: Any) -> str:
    if text is None:
        return ""
    return str(text).strip().replace("\u3000", " ")


def _strip_tolerance_tail(s: str) -> str:
    """去掉文本尾部的 ±1% / 1% 精度标记，只保留主参数。"""
    s = _TOL_TOKEN_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------------------
# 电阻 / 电容 / 电感
# ---------------------------------------------------------------------------

_RES_MULT = {
    "": 1.0, "r": 1.0, "R": 1.0,
    "k": 1e3, "K": 1e3,
    "m": 1e-3, "M": 1e6, "meg": 1e6, "MEG": 1e6,
    "g": 1e9, "G": 1e9,
}


def parse_resistance(text: Any, *, allow_code: bool = True) -> Optional[float]:
    """解析阻值文本为欧姆。支持 10k / 10kΩ / 4.7MΩ / 4R7 / R47 / 4m7 / 103。

    注意：EIA 三位数码法只在没有显式电阻单位的纯数字语境下启用；
    ``100Ω`` / ``103Ω`` 等明确带单位的文本必须按普通数值解析，不能当丝印编码。
    ``allow_code`` 保留给调用方明确声明编码语境（如电阻分类字段）时使用。
    """
    raw = _clean(text)
    if not raw:
        return None
    explicit_resistance_unit = bool(
        re.search(r"(?i)(?:Ω|ω|ohm|欧姆|欧)", raw)
    )
    s = raw.replace("Ω", "ohm").replace("ω", "ohm").replace("欧姆", "").replace("欧", "")
    s = re.sub(r"(?i)ohms?", "", s)
    s = _strip_tolerance_tail(s)
    s = re.sub(r"\s+", "", s)
    if not s:
        return None
    # EIA 三位数码法：103 = 10×10^3 Ω（只对无单位的纯三位数字生效）
    if allow_code and not explicit_resistance_unit and re.fullmatch(r"\d{3}", s):
        sig, exp = int(s[:2]), int(s[2])
        return float(sig * (10 ** exp))
    # 带显式单位的纯数字按普通数值处理（100Ω / 220Ω / 103Ω）
    if explicit_resistance_unit and re.fullmatch(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", s):
        try:
            return float(s)
        except ValueError:
            return None
    # R/K/M 作小数点：4R7 / R47 / 4k7 / 1M2
    m = re.fullmatch(r"(\d*)([rRkKmM])(\d+)", s)
    if m:
        left, unit, right = m.group(1) or "0", m.group(2), m.group(3)
        mult = _RES_MULT.get(unit)
        if mult is None:
            return None
        return float(f"{left}.{right}") * mult
    m = re.fullmatch(r"(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(meg|M|m|k|K|G|g|r|R)?", s)
    if not m:
        return None
    mult = _RES_MULT.get(m.group(2) or "")
    if mult is None:
        return None
    try:
        return float(m.group(1)) * mult
    except ValueError:
        return None


def parse_capacitance(text: Any, *, allow_code: bool = True) -> Optional[float]:
    """解析容值文本为法拉。支持 10uF / 100nF / 4u7 / 100pF / 104 / 1mF。

    与电阻一致：只有无单位的纯三位数字才按 EIA 电容编码解释，明确写有
    F/法/μF 等单位时一律按普通 SI 数值解析（例如 104F 不是 100nF）。
    """
    raw = _clean(text)
    if not raw:
        return None
    explicit_cap_unit = bool(
        re.search(r"(?i)(?:[pnuµm]?\s*f|法拉|法)", raw)
    ) or bool(re.search(r"(?i)(?:p|n|u|µ|μ)\s*f", raw))
    s = raw.replace("μ", "u").replace("µ", "u").replace("μ", "u")
    s = s.replace("法拉", "").replace("法", "")
    s = _strip_tolerance_tail(s)
    s = re.sub(r"\s+", "", s)
    if not s:
        return None
    if allow_code and not explicit_cap_unit and re.fullmatch(r"\d{3}", s):
        sig, exp = int(s[:2]), int(s[2])
        return float(sig * (10 ** exp)) * 1e-12
    # 4u7 / 4n7 / 4p7（允许写成 4u7F）
    compact = s[:-1] if len(s) > 1 and s[-1] in {"f", "F"} else s
    m = re.fullmatch(r"(\d+)([pnu])(\d+)", compact, re.IGNORECASE)
    if m:
        mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6}[m.group(2).lower()]
        return float(f"{m.group(1)}.{m.group(3)}") * mult
    m = re.fullmatch(r"(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(p|n|u|m)?[fF]?", s)
    if not m:
        return None
    mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0}[m.group(2) or ""]
    try:
        return float(m.group(1)) * mult
    except ValueError:
        return None


def parse_inductance(text: Any) -> Optional[float]:
    """解析感值文本为亨利。支持 10uH / 4.7uH / 100nH / 2.2mH / 4R7（默认 µH）。"""
    raw = _clean(text)
    if not raw:
        return None
    s = raw.replace("μ", "u").replace("µ", "u")
    s = _strip_tolerance_tail(s)
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"[hH]$", "", s)
    if not s:
        return None
    # 4R7 / 4R7u / 4R7n / R47
    m = re.fullmatch(r"(\d*)[rR](\d+)([pnu])?", s, re.IGNORECASE)
    if m:
        unit = (m.group(3) or "u").lower()
        mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6}[unit]
        left = m.group(1) or "0"
        return float(f"{left}.{m.group(2)}") * mult
    m = re.fullmatch(r"(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(p|n|u|m)?", s, re.IGNORECASE)
    if not m:
        return None
    unit = (m.group(2) or "").lower()
    if not unit:
        # 电感纯数字必须带 H；去掉 H 后仍无单位时只接受明确带单位前缀的写法，
        # 避免把 "10" 误当 10H。
        if not re.search(r"[hH]$", raw.strip()):
            return None
        mult = 1.0
    else:
        mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3}[unit]
    try:
        return float(m.group(1)) * mult
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 额定参数
# ---------------------------------------------------------------------------

def parse_tolerance(text: Any) -> Optional[float]:
    """解析精度为小数（1% → 0.01，±0.1% → 0.001）。

    只接受带 ``%`` 的明确精度文本，不能从阻容感数值文本里随手抓第一个数字，
    否则 ``10kΩ`` / ``10uF`` 会被当精度参与等价判断。
    """
    raw = _clean(text).replace("％", "%")
    if not raw or "%" not in raw:
        return None
    s = raw.replace("±", "").replace("%", "").strip()
    # 只接受 "1%" / "±1%" / "1% (F)" 这类整段精度写法
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:\([^)]*\))?", s)
    if not m:
        return None
    try:
        value = float(m.group(1))
    except ValueError:
        return None
    return value / 100.0


_FRACTION_W = re.compile(r"^(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*w$", re.IGNORECASE)
_POW_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(mw|w)?$", re.IGNORECASE)


def parse_power(text: Any) -> Optional[float]:
    """解析功率为瓦。支持 0.1W / 100mW / 1/10W / 1/4W。"""
    s = _clean(text).replace("瓦", "W").replace(" ", "")
    if not s:
        return None
    if "/" in s:
        m = _FRACTION_W.match(s)
        if not m:
            return None
        try:
            return float(m.group(1)) / float(m.group(2))
        except (ValueError, ZeroDivisionError):
            return None
    m = _POW_RE.match(s)
    if not m:
        return None
    mult = 1e-3 if (m.group(2) or "").lower() == "mw" else 1.0
    try:
        return float(m.group(1)) * mult
    except ValueError:
        return None


_VOLT_RE = re.compile(r"^(\d+(?:\.\d+)?)(mv|kv|v)?$", re.IGNORECASE)


def parse_voltage(text: Any) -> Optional[float]:
    """解析电压为伏。支持 50V / 6.3V / 50VDC / 100mV / 1kV。"""
    raw = _strip_tolerance_tail(_clean(text))
    s = raw.replace("伏", "V").replace(" ", "")
    if not s:
        return None
    # 去掉尾部 DC/AC 标记
    s = re.sub(r"(?:DC|AC)$", "", s, flags=re.IGNORECASE)
    m = _VOLT_RE.fullmatch(s)
    if not m:
        return None
    unit = (m.group(2) or "v").lower()
    mult = {"mv": 1e-3, "kv": 1e3, "v": 1.0}[unit]
    try:
        return float(m.group(1)) * mult
    except ValueError:
        return None


_CURR_RE = re.compile(r"^(\d+(?:\.\d+)?)(ua|ma|a)?$", re.IGNORECASE)


def parse_current(text: Any) -> Optional[float]:
    """解析电流为安。支持 1A / 500mA / 300uA。"""
    raw = _strip_tolerance_tail(_clean(text))
    s = raw.replace("安", "A").replace("μ", "u").replace("µ", "u").replace(" ", "")
    if not s:
        return None
    m = _CURR_RE.fullmatch(s)
    if not m:
        return None
    unit = (m.group(2) or "a").lower()
    mult = {"ua": 1e-6, "ma": 1e-3, "a": 1.0}[unit]
    try:
        return float(m.group(1)) * mult
    except ValueError:
        return None


def parse_dcr(text: Any) -> Optional[float]:
    """解析电感 DCR 为欧姆（不走三位数码法）。"""
    return parse_resistance(text, allow_code=False)


# ---------------------------------------------------------------------------
# 介质与极性
# ---------------------------------------------------------------------------

_DIELECTRIC_ALIASES = {
    "C0G": "C0G", "NP0": "C0G", "NPO": "C0G", "COG": "C0G",
    "X7R": "X7R", "X5R": "X5R", "X7S": "X7S", "X6S": "X6S",
    "X6T": "X6T", "X8R": "X8R", "Y5V": "Y5V", "Z5U": "Z5U",
}
_DIELECTRIC_RE = re.compile(r"(C0G|NP0|NPO|COG|X7R|X5R|X7S|X6S|X6T|X8R|Y5V|Z5U)", re.IGNORECASE)


def parse_dielectric(text: Any) -> Optional[str]:
    """归一电容介质：C0G/NP0/COG 等价，返回大写主名。"""
    s = _clean(text)
    if not s:
        return None
    found = _DIELECTRIC_RE.findall(s)
    if not found:
        return None
    # 文本可能写 "X7R/NP0"：取第一个主介质即可做等价比对
    return _DIELECTRIC_ALIASES[found[0].upper()]


_POLARIZED_KEYS = ("polarized", "polar", "electrolytic", "tantalum", "有极性", "极性", "钽", "电解")
_NONPOLAR_KEYS = ("nonpolar", "non-polar", "unpolarized", "un-polar", "mlcc", "ceramic",
                  "无极性", "非极性", "陶瓷", "薄膜", "film")


def parse_polarity(text: Any) -> Optional[str]:
    """把极性描述归一为 ``polarized`` / ``nonpolarized``；判断不出返回 None。"""
    if isinstance(text, bool):
        return "polarized" if text else "nonpolarized"
    s = _clean(text).lower()
    if not s:
        return None
    if any(k in s for k in _NONPOLAR_KEYS):
        return "nonpolarized"
    if any(k in s for k in _POLARIZED_KEYS):
        return "polarized"
    return None


# ---------------------------------------------------------------------------
# 展示格式化
# ---------------------------------------------------------------------------

def format_value(parameter: str, value: Any) -> str:
    """把归一后的数值格式化为给工程师看的文本；无法格式化时原样返回。"""
    if value is None:
        return "—"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)

    def _eng(base: float, units: list[tuple[str, float]]) -> str:
        if v == 0:
            return f"0{units[-1][0]}"
        for suffix, factor in units:
            if abs(v) >= factor:
                return f"{v / factor:.4g}{suffix}"
        return f"{v:.4g}{units[-1][0]}"

    if parameter == "resistance" or parameter == "dcr":
        return _eng(v, [("MΩ", 1e6), ("kΩ", 1e3), ("Ω", 1.0), ("mΩ", 1e-3)]) if abs(v) >= 1e-3 or v == 0 else f"{v * 1e3:.4g}mΩ"
    if parameter == "capacitance":
        return _eng(v, [("F", 1.0), ("mF", 1e-3), ("uF", 1e-6), ("nF", 1e-9), ("pF", 1e-12)])
    if parameter == "inductance":
        return _eng(v, [("H", 1.0), ("mH", 1e-3), ("uH", 1e-6), ("nH", 1e-9)])
    if parameter == "power":
        return f"{v * 1e3:.4g}mW" if v < 1 else f"{v:.4g}W"
    if parameter == "voltage":
        return f"{v:.4g}V"
    if parameter == "current":
        return f"{v * 1e3:.4g}mA" if v < 1 else f"{v:.4g}A"
    if parameter == "tolerance":
        return f"±{v * 100:.4g}%"
    return f"{v:.4g}"


def parse_parameter(parameter: str, text: Any) -> Any:
    """按参数名调用对应解析器；未知参数尝试电容/阻值/电感顺序（仅内部工具用）。"""
    key = parameter.strip().lower()
    if key == "resistance":
        return parse_resistance(text)
    if key == "capacitance":
        return parse_capacitance(text)
    if key == "inductance":
        return parse_inductance(text)
    if key == "tolerance":
        return parse_tolerance(text)
    if key in {"power", "power_rating"}:
        return parse_power(text)
    if key in {"voltage", "rated_voltage"}:
        return parse_voltage(text)
    if key in {"isat", "irms", "current"}:
        return parse_current(text)
    if key == "dcr":
        return parse_dcr(text)
    if key == "dielectric":
        return parse_dielectric(text)
    if key == "polarity":
        return parse_polarity(text)
    return _clean(text) or None