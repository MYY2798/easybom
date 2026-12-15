"""把模型返回的固定格式文本拆成「文字段 / 表格段」。

模型按提示词输出「结论概览一行 + 一张 Markdown 表格」。报告里的 Markdown 载体
可直接保留表格语法，但 Word 与 HTML 需要真实表格对象，因此在渲染前统一切分，
避免三份报告各自写一遍解析。

约定：形如 ``| a | b |`` 的连续行视为一个表格；其中只含 ``-`` 与 ``:`` 的行
是 Markdown 对齐分隔行，不产出数据。其余非空行按文字段落处理。
"""
from __future__ import annotations

from typing import List, Tuple

# 段类型：("text", 文本) 或 ("table", 表头列表, 行列表)
Segment = Tuple


def _split_cells(line: str) -> List[str]:
    """按竖线切分单元格；去掉首尾空段，保留中间空单元格以免列错位。"""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [cell.strip() for cell in text.split("|")]


def _is_separator(cells: List[str]) -> bool:
    """判断是否为 Markdown 表格的对齐分隔行（如 --- 或 :---:）。"""
    if not cells:
        return False
    for cell in cells:
        stripped = cell.strip()
        if not stripped or set(stripped) - set("-:"):
            return False
    return True


def split_summary(text: str) -> List[Segment]:
    """把模型输出切成有序的段列表，供各报告载体分别渲染。"""
    segments: List[Segment] = []
    table_lines: List[str] = []

    def flush_table() -> None:
        """把缓存的表格行转成一段 table；不足两行则退回文字段落。"""
        if not table_lines:
            return
        rows = [_split_cells(line) for line in table_lines]
        header = rows[0]
        body = [row for row in rows[1:] if not _is_separator(row)]
        if header and body:
            segments.append(("table", header, body))
        else:
            # 只有表头没有数据行时，按文字输出，避免生成空表。
            segments.extend(("text", line.strip()) for line in table_lines)
        table_lines.clear()

    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if line.strip().startswith("|"):
            table_lines.append(line)
            continue
        flush_table()
        if line.strip():
            segments.append(("text", line.strip()))
    flush_table()
    return segments