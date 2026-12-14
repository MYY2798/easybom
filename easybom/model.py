"""BOM 数据模型与字段归一。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _clean_text(value: Any) -> str:
    """去掉空白、零宽字符和常见空值标记。"""
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() in {"-", "--", "n/a", "na", "none", "null", "/"}:
        return ""
    return text


def split_designators(value: Any) -> List[str]:
    """把位号字符串拆成列表，兼容逗号、分号、空格和斜杠分隔。"""
    text = _clean_text(value)
    if not text:
        return []
    for sep in [";", "/", " ", "\t", "\n", ","]:
        text = text.replace(sep, ",")
    return [part.strip() for part in text.split(",") if part.strip()]


def parse_quantity(value: Any) -> Optional[float]:
    """解析数量；无法识别时返回 None。"""
    text = _clean_text(value)
    if not text:
        return None
    text = text.replace("pcs", "").replace("PCS", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


PREFIX_CATEGORY = {
    "R": "电阻",
    "C": "电容",
    "L": "电感",
    "D": "二极管",
    "Q": "三极管",
    "U": "集成电路/模块",
    "LED": "发光二极管",
    "SW": "按键/开关",
    "S": "按键/开关",
    "H": "连接器/排针",
    "J": "连接器",
    "X": "晶振",
    "Y": "晶振",
    "P": "电源接口",
    "F": "保险丝",
    "K": "继电器",
    "BUZZER": "蜂鸣器",
}


def infer_category(designators: List[str], comment: str = "", value: str = "") -> str:
    """根据位号前缀和常见关键词推断器件分类；推断不出时返回空字符串。"""
    text = f"{comment} {value}".lower()
    if "buzzer" in text or "蜂鸣" in text:
        return "蜂鸣器"
    if "led" in text or "发光" in text:
        return "发光二极管"
    if "switch" in text or "按键" in text or "开关" in text:
        return "按键/开关"
    if "connector" in text or "排针" in text or "母" in text or "header" in text:
        return "连接器/排针"

    for designator in designators:
        match = re.match(r"^([A-Za-z]+)", designator)
        if not match:
            continue
        prefix = match.group(1).upper()
        if prefix in PREFIX_CATEGORY:
            return PREFIX_CATEGORY[prefix]
    return ""


@dataclass
class BomItem:
    """一行 BOM 物料。"""

    designators: List[str] = field(default_factory=list)
    comment: str = ""
    value: str = ""
    footprint: str = ""
    manufacturer: str = ""
    mpn: str = ""
    supplier_pn: str = ""
    quantity: Optional[float] = None
    category: str = ""
    unit_price: Optional[float] = None
    source_file: str = ""
    row_number: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def designator_text(self) -> str:
        return ", ".join(self.designators)

    @property
    def line_key(self) -> str:
        """用于对比的保守主键：料号优先，其次值+封装。"""
        if self.mpn:
            return f"mpn:{self.mpn.lower()}"
        return f"desc:{self.value.lower()}|{self.footprint.lower()}"

    def normalized_copy(self) -> "BomItem":
        return BomItem(
            designators=list(self.designators),
            comment=self.comment,
            value=self.value,
            footprint=self.footprint,
            manufacturer=self.manufacturer,
            mpn=self.mpn,
            supplier_pn=self.supplier_pn,
            quantity=self.quantity,
            category=self.category,
            unit_price=self.unit_price,
            source_file=self.source_file,
            row_number=self.row_number,
            raw=dict(self.raw),
        )
