"""v0.6.7 PDF 字形回归：嵌入中文字体缺字时不得输出豆腐块。"""
from __future__ import annotations

from io import BytesIO

from easybom.pdf_report import _safe_text_with_cmap, build_preflight_pdf


def test_pdf_safe_text_replaces_missing_glyph_when_font_lacks_it():
    # 微软雅黑（msyh.ttc）不含 U+2194“↔”；字体缺字时应降级为 ASCII 连字符。
    cmap = {ord(ch) for ch in "CPL 工程快照坐标校验"} | set(range(32, 127))
    assert _safe_text_with_cmap("CPL ↔ 工程快照坐标校验", cmap) == "CPL - 工程快照坐标校验"
    # 字体本身支持该字符时保持原文，不做无谓替换。
    assert _safe_text_with_cmap("CPL ↔ 工程", cmap | {ord("↔")}) == "CPL ↔ 工程"
    # 其他未覆盖字符也不能原样穿进 PDF。
    assert _safe_text_with_cmap("A↕B⇄C✓D✗E", cmap) == "A|B<->C√D×E"
    assert _safe_text_with_cmap("X☃Y", cmap) == "X?Y"


def test_pdf_report_with_arrow_checklist_label_builds_cleanly():
    preflight = {
        "conclusion": {
            "status": "PASS",
            "summary": "全部必需检查通过",
            "states": ["PASS"],
            "completedRequired": 1,
            "totalRequired": 1,
            "blockingCount": 0,
            "reviewCount": 0,
        },
        "checklist": [
            {
                "key": "cpl_snapshot",
                "label": "CPL ↔ 工程快照坐标校验",
                "required": True,
                "status": "passed",
                "message": "24/24 位号一致",
            }
        ],
        "blockingItems": [],
        "reviewItems": [],
        "actions": ["可以导出正式生产交付包"],
        "disclaimer": "工程资料辅助检查，不替代 DRC/LVS、工艺审核和工程师最终确认。",
    }
    pdf = build_preflight_pdf(preflight, mode="production", project_name="PDF 字形测试")
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")

    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover - 开发环境可能未装 pypdf
        return
    text = "".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf)).pages)
    assert "CPL" in text
    assert "工程快照坐标校验" in text
    # 若本机字体确实缺 ↔，提取文本中不应再出现该字符；若字体支持则允许原文。
    if "↔" in text:
        assert "CPL ↔ 工程快照坐标校验" in text
    else:
        assert "CPL - 工程快照坐标校验" in text