"""BOM 数据模型与字段归一。"""
from __future__ import annotations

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


@dataclass
class BomItem:
    """一行 BOM 物料。"""

    designators: List[str] = field(default_factory=list)
    value: str = ""
    footprint: str = ""
    manufacturer: str = ""
    mpn: str = ""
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
            value=self.value,
            footprint=self.footprint,
            manufacturer=self.manufacturer,
            mpn=self.mpn,
            quantity=self.quantity,
            category=self.category,
            unit_price=self.unit_price,
            source_file=self.source_file,
            row_number=self.row_number,
            raw=dict(self.raw),
        )
