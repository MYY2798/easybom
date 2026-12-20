"""v0.6.6 综合审计报告 PDF 渲染。

使用 reportlab 生成真正的 PDF（不是改后缀的 HTML），包含中文 TrueType 字体子集嵌入：
- 优先 Windows 自带微软雅黑/黑体/宋体，其次 Linux Noto CJK，最后退回 PDF 标准 CJK CID 字体；
- 对外生产交付包（mode=production）不输出内部参考价格与成本估算明细；
- 自带页码、页脚、检查清单、阻塞/待确认事项与免责声明。
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set
import os
from xml.sax.saxutils import escape as _xml_escape

PDF_REPORT_VERSION = "1.0"

_FONT_NAME = "EasyBOMCJK"
# 当前嵌入字体实际覆盖的 Unicode 码点；用于把缺字（如微软雅黑缺 U+2194“↔”）
# 替换为 ASCII 等价写法，避免 reportlab 输出豆腐块方框。
_FONT_CMAP: Optional[Set[int]] = None
# 仅当字体确实缺少对应字形时才使用的安全替代；字体本身支持时保持原文。
_PDF_CHAR_FALLBACKS = {
    "↔": "-",
    "↕": "|",
    "⇄": "<->",
    "⇆": "<->",
    "✓": "√",
    "✗": "×",
}
_FONT_CANDIDATES = [
    (r"C:\Windows\Fonts\msyh.ttc", 0),
    (r"C:\Windows\Fonts\msyhbd.ttc", 0),
    (r"C:\Windows\Fonts\simhei.ttf", 0),
    (r"C:\Windows\Fonts\simsun.ttc", 0),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
    ("/System/Library/Fonts/PingFang.ttc", 0),
]


def _ensure_font() -> str:
    global _FONT_CMAP
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont

    if _FONT_NAME in pdfmetrics.getRegisteredFontNames():
        return _FONT_NAME
    for candidate, sub_index in _FONT_CANDIDATES:
        try:
            if not Path(candidate).exists():
                continue
            font = TTFont(_FONT_NAME, candidate, subfontIndex=sub_index)
            pdfmetrics.registerFont(font)
            pdfmetrics.registerFontFamily(
                _FONT_NAME, normal=_FONT_NAME, bold=_FONT_NAME,
                italic=_FONT_NAME, boldItalic=_FONT_NAME,
            )
            # TTFontFace.charToGlyph 是 reportlab 解析出的码点→字形映射；
            # 保留一份码点集合，文本渲染前据此替换字体缺字。
            _FONT_CMAP = set(getattr(font.face, "charToGlyph", {}).keys())
            return _FONT_NAME
        except Exception:
            continue
    # 没有可嵌入 TTF 时退回标准 CJK CID 字体（不嵌入，依赖阅读器字体映射）
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    pdfmetrics.registerFontFamily(
        "STSong-Light", normal="STSong-Light", bold="STSong-Light",
        italic="STSong-Light", boldItalic="STSong-Light",
    )
    _FONT_CMAP = None
    return "STSong-Light"


def _safe_text_with_cmap(text: str, cmap: Optional[Set[int]]) -> str:
    """把当前字体不支持的字符替换为安全占位，避免 PDF 出现方框。"""
    if not text or cmap is None:
        return text
    out: List[str] = []
    for ch in text:
        if ch in "\n\r\t" or ord(ch) in cmap:
            out.append(ch)
        else:
            out.append(_PDF_CHAR_FALLBACKS.get(ch, "?"))
    return "".join(out)


def _esc(value: Any) -> str:
    text = str(value if value is not None else "")
    return _xml_escape(_safe_text_with_cmap(text, _FONT_CMAP))


def _num(value: Any, digits: int = 2) -> str:
    try:
        return f"{float(value):.{digits}f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return "—"


_STATUS_CN = {
    "passed": "通过", "failed": "未通过", "review": "待确认", "missing": "缺失", "skipped": "跳过",
    "PASS": "通过", "REVIEW": "待确认", "BLOCKED": "阻塞", "INCOMPLETE": "不完整",
}


def _status_text(raw: Any) -> str:
    text = str(raw or "")
    cn = _STATUS_CN.get(text)
    return f"{cn}（{text}）" if cn else text


def build_preflight_pdf(
    preflight: Dict[str, Any],
    *,
    mode: str = "production",
    consistency_result: Optional[Dict[str, Any]] = None,
    verify_result: Optional[Dict[str, Any]] = None,
    project_name: str = "",
    bom_name: str = "",
    variant: str = "",
    revision: str = "",
    generated_at: str = "",
) -> bytes:
    """生成综合审计报告 PDF 字节。"""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    font = _ensure_font()
    styles = getSampleStyleSheet()
    style_title = ParagraphStyle(
        "EasyTitle", parent=styles["Title"], fontName=font, fontSize=18, leading=24,
        textColor=colors.HexColor("#111827"), spaceAfter=6,
    )
    style_h1 = ParagraphStyle(
        "EasyH1", parent=styles["Heading1"], fontName=font, fontSize=12.5, leading=17,
        textColor=colors.HexColor("#0f172a"), spaceBefore=10, spaceAfter=5,
    )
    style_h2 = ParagraphStyle(
        "EasyH2", parent=styles["Heading2"], fontName=font, fontSize=10, leading=14,
        textColor=colors.HexColor("#334155"), spaceBefore=6, spaceAfter=3,
    )
    style_body = ParagraphStyle(
        "EasyBody", parent=styles["BodyText"], fontName=font, fontSize=8.8, leading=13,
        textColor=colors.HexColor("#1f2328"), spaceAfter=3,
    )
    style_small = ParagraphStyle(
        "EasySmall", parent=style_body, fontSize=7.4, leading=10.5, textColor=colors.HexColor("#334155"),
    )
    style_cell = ParagraphStyle(
        "EasyCell", parent=style_body, fontSize=7.2, leading=10, spaceAfter=0,
    )
    style_cell_head = ParagraphStyle(
        "EasyCellHead", parent=style_cell, textColor=colors.white,
    )
    style_muted = ParagraphStyle(
        "EasyMuted", parent=style_body, fontSize=7.5, leading=10.5, textColor=colors.HexColor("#57606a"),
    )

    def P(text: Any, style: Any = style_body) -> Paragraph:
        return Paragraph(_esc(text), style)

    def table(headers: Sequence[str], rows: Sequence[Sequence[Any]], widths: Sequence[float]) -> Table:
        data: List[List[Any]] = [[Paragraph(_esc(h), style_cell_head) for h in headers]]
        for row in rows:
            data.append([Paragraph(_esc(c), style_cell) for c in row])
        t = Table(data, colWidths=list(widths), repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        return t

    c = preflight.get("conclusion") or {}
    status = c.get("status") or preflight.get("status") or ""
    status_color = {
        "PASS": "#047857", "REVIEW": "#b45309", "BLOCKED": "#b91c1c", "INCOMPLETE": "#475569",
    }.get(status, "#475569")
    meta_project = project_name or preflight.get("projectName") or bom_name or "—"
    meta_variant = variant or preflight.get("variant") or "—"
    meta_revision = revision or preflight.get("revision") or "—"
    generated = generated_at or preflight.get("generatedAt") or ""
    mode_label = "对外生产交付包" if mode == "production" else "内部工程完整包"

    buf = BytesIO()

    class NumberedCanvas(canvas.Canvas):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            canvas.Canvas.__init__(self, *args, **kwargs)
            self._saved_page_states: List[Dict[str, Any]] = []

        def showPage(self) -> None:  # noqa: N802
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            total_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self._draw_footer(total_pages)
                canvas.Canvas.showPage(self)
            canvas.Canvas.save(self)

        def _draw_footer(self, total_pages: int) -> None:
            self.saveState()
            self.setFont(font, 7)
            self.setFillColor(colors.HexColor("#64748b"))
            footer_project = _safe_text_with_cmap(meta_project[:60], _FONT_CMAP)
            self.drawString(15 * mm, 9 * mm, "EasyBOM 综合审计报告 · " + footer_project)
            self.drawRightString(A4[0] - 15 * mm, 9 * mm, f"第 {self._pageNumber} / {total_pages} 页")
            self.setStrokeColor(colors.HexColor("#cbd5e1"))
            self.setLineWidth(0.4)
            self.line(15 * mm, 12 * mm, A4[0] - 15 * mm, 12 * mm)
            self.restoreState()

    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
        title="EasyBOM 综合审计报告", author="EasyBOM",
    )
    story: List[Any] = []

    story.append(Paragraph("EasyBOM 综合审计报告", style_title))
    meta_rows = [
        ["工程", meta_project, "交付包类型", mode_label],
        ["交付场景", str(preflight.get("profileLabel") or preflight.get("profile") or ""), "变体 / 修订", f"{meta_variant} / {meta_revision}"],
        ["生成时间", generated, "报告版本", PDF_REPORT_VERSION],
    ]
    t = Table(
        [[P(cell, style_cell) for cell in row] for row in meta_rows],
        colWidths=[25 * mm, 65 * mm, 27 * mm, 63 * mm], hAlign="LEFT",
    )
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f1f5f9")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(t)
    story.append(Spacer(1, 5 * mm))
    from reportlab.platypus import Paragraph as _P
    status_style = ParagraphStyle(
        "EasyStatus", parent=style_body, fontSize=12, leading=16,
        textColor=colors.HexColor(status_color), spaceAfter=2,
    )
    story.append(_P(f"交付状态：{_esc(_status_text(status))}　{_esc(c.get('summary') or preflight.get('summary') or '')}", status_style))
    story.append(P(
        f"同时存在状态：{', '.join(c.get('states') or []) or '—'} · "
        f"已完成必需检查：{c.get('completedRequired', 0)} / {c.get('totalRequired', 0)} · "
        f"阻塞问题 {c.get('blockingCount', 0)} 项 · 待确认 {c.get('reviewCount', 0)} 项",
        style_small,
    ))
    story.append(Spacer(1, 3 * mm))

    # 1. 检查总览
    story.append(Paragraph("1. 检查总览", style_h1))
    check_rows = []
    for chk in preflight.get("checklist") or []:
        check_rows.append([
            chk.get("label") or chk.get("key") or "",
            "是" if chk.get("required") else "否",
            _status_text(chk.get("status")),
            chk.get("message") or "",
        ])
    story.append(table(["检查项", "必需", "状态", "说明"], check_rows, [34 * mm, 11 * mm, 24 * mm, 111 * mm]))

    # 2. 阻塞与待确认
    story.append(Paragraph("2. 阻塞问题与待确认事项", style_h1))
    blocking = preflight.get("blockingItems") or []
    review = preflight.get("reviewItems") or []
    if blocking:
        rows = []
        for it in blocking[:100]:
            rows.append([
                it.get("level") or "", it.get("rule") or "",
                ", ".join(it.get("designators") or []) or "—", it.get("message") or "",
            ])
        story.append(Paragraph(f"阻塞问题（{len(blocking)} 项）", style_h2))
        story.append(table(["级别", "规则", "位号", "说明"], rows, [16 * mm, 34 * mm, 30 * mm, 100 * mm]))
        if len(blocking) > 100:
            story.append(P(f"仅列出前 100 项，完整内容见 00_交付说明/检查状态.json。", style_muted))
    else:
        story.append(P("阻塞问题：无。", style_body))
    if review:
        rows = []
        for it in review[:100]:
            rows.append([
                it.get("level") or "", it.get("rule") or "",
                ", ".join(it.get("designators") or []) or "—", it.get("message") or "",
            ])
        story.append(Paragraph(f"待确认事项（{len(review)} 项）", style_h2))
        story.append(table(["级别", "规则", "位号", "说明"], rows, [16 * mm, 34 * mm, 30 * mm, 100 * mm]))
        if len(review) > 100:
            story.append(P("仅列出前 100 项，完整内容见 00_交付说明/检查状态.json。", style_muted))
    else:
        story.append(P("待确认事项：无。", style_body))

    # 3. BOM 审计
    story.append(Paragraph("3. BOM 结构审计", style_h1))
    audit_details = {}
    for chk in preflight.get("checklist") or []:
        if chk.get("key") == "bom_audit":
            audit_details = chk.get("details") or {}
            break
    counts = audit_details.get("counts") or preflight.get("audit", {}).get("counts") or {}
    story.append(P(
        f"物料行数：{audit_details.get('items', preflight.get('bomRows', '—'))}；"
        f"Error：{counts.get('Error', 0)}；Warning：{counts.get('Warning', 0)}；"
        f"Info：{counts.get('Info', 0)}；有效豁免：{len(audit_details.get('waivedIssues') or [])} 项。",
        style_body,
    ))
    audit_issues = audit_details.get("issues") or []
    if audit_issues:
        rows = [
            [x.get("level") or "", x.get("rule") or "",
             ", ".join(x.get("designators") or []) or "—", x.get("message") or ""]
            for x in audit_issues[:120]
        ]
        story.append(table(["级别", "规则", "位号", "说明"], rows, [16 * mm, 36 * mm, 28 * mm, 100 * mm]))
        if len(audit_issues) > 120:
            story.append(P("仅列出前 120 项，完整内容见 00_交付说明/检查状态.json。", style_muted))
    else:
        story.append(P("离线规则未发现 BOM 结构问题。", style_body))

    # 4. 参数核对
    story.append(Paragraph("4. 参数真实性核对", style_h1))
    procurement_check = next((x for x in (preflight.get("checklist") or []) if x.get("key") == "procurement"), {})
    if verify_result is None:
        story.append(P(procurement_check.get("message") or "未提供参数目录或采购核对结果。", style_body))
    else:
        p_sum = verify_result.get("summary") or {}
        p_findings = list(verify_result.get("findings") or [])
        story.append(P(
            f"核对编号：{verify_result.get('verificationId', '—')}；问题数：{len(p_findings)}；"
            f"状态：{_status_text(procurement_check.get('status'))}。",
            style_body,
        ))
        if p_findings:
            rows = [
                [f.get("level") or "", f.get("rule") or "",
                 ", ".join(f.get("designators") or []) or "—", f.get("message") or ""]
                for f in p_findings[:100]
            ]
            story.append(table(["级别", "规则", "位号", "说明"], rows, [16 * mm, 40 * mm, 28 * mm, 96 * mm]))
            if len(p_findings) > 100:
                story.append(P("仅列出前 100 项，完整结果见 03_采购/参数核对结果.csv。", style_muted))
        else:
            story.append(P("采购参数核对未发现冲突。", style_body))

    # 5. 多源一致性
    story.append(Paragraph("5. 多源工程一致性（BOM / 原理图 / PCB / CPL / 采购）", style_h1))
    cons_check = next((x for x in (preflight.get("checklist") or []) if x.get("key") == "consistency"), {})
    cons_details = cons_check.get("details") or {}
    cons_conclusion = (consistency_result or {}).get("conclusion") or {}
    cons_status = cons_conclusion.get("status") or cons_details.get("consistencyStatus") or "—"
    cons_counts = cons_conclusion.get("counts") or cons_details.get("counts") or {}
    story.append(P(
        f"结论：{_status_text(cons_status)}；{cons_check.get('message') or ''}；"
        f"Error：{cons_counts.get('Error', 0)}，Warning：{cons_counts.get('Warning', 0)}。",
        style_body,
    ))
    cons_issues = (consistency_result or {}).get("issues") or cons_details.get("issues") or []
    if cons_issues:
        rows = [
            [x.get("level") or "", x.get("rule") or "",
             ", ".join(x.get("designators") or []) or "—", x.get("message") or ""]
            for x in cons_issues[:100]
        ]
        story.append(table(["级别", "规则", "位号", "说明"], rows, [16 * mm, 38 * mm, 28 * mm, 98 * mm]))
        if len(cons_issues) > 100:
            story.append(P("仅列出前 100 项，完整结果见 04_审计报告/多源一致性报告.html。", style_muted))
    else:
        story.append(P("当前数据源范围内未发现跨源不一致问题。", style_body))

    # 6. 供应链与成本估算
    story.append(Paragraph("6. 供应链与采购成本估算", style_h1))
    supply_check = next((x for x in (preflight.get("checklist") or []) if x.get("key") == "supply"), {})
    estimate_check = next((x for x in (preflight.get("checklist") or []) if x.get("key") == "estimate"), {})
    story.append(P(f"供应链核对：{supply_check.get('message') or '—'}", style_body))
    if mode == "production":
        story.append(P("本报告来自对外生产交付包：不包含内部参考价格、成本估算明细与历史采购记录。", style_body))
    else:
        est = estimate_check.get("details") or {}
        if est.get("referenceTotal") is not None:
            story.append(P(
                f"采购数量与成本估算：{estimate_check.get('message') or ''}；"
                f"参考合计：{_num(est.get('referenceTotal'))} {est.get('currency') or 'CNY'}"
                f"（{est.get('pricedRows', 0)}/{est.get('totalRows', 0)} 行有报价，仅作参考，以供应商页面为准）。",
                style_body,
            ))
        else:
            story.append(P(f"采购数量与成本估算：{estimate_check.get('message') or '未取得参考报价'}。", style_body))

    # 7. 企业批量生产资料（batch 模板时展示）
    if preflight.get("profile") == "batch":
        story.append(Paragraph("7. 企业批量生产资料核对", style_h1))
        approved_check = next((x for x in (preflight.get("checklist") or []) if x.get("key") == "approved"), {})
        change_check = next((x for x in (preflight.get("checklist") or []) if x.get("key") == "change_record"), {})
        waivers_check = next((x for x in (preflight.get("checklist") or []) if x.get("key") == "waivers"), {})
        delivery_check = next((x for x in (preflight.get("checklist") or []) if x.get("key") == "delivery"), {})
        rows = [
            ["批准物料", _status_text(approved_check.get("status")), approved_check.get("message") or ""],
            ["变更记录", _status_text(change_check.get("status")), change_check.get("message") or ""],
            ["豁免记录", _status_text(waivers_check.get("status")), waivers_check.get("message") or ""],
            ["交付完整性", _status_text(delivery_check.get("status")), delivery_check.get("message") or ""],
        ]
        story.append(table(["项目", "状态", "说明"], rows, [30 * mm, 26 * mm, 124 * mm]))

    # 下一步 + 免责声明
    story.append(Paragraph("8. 下一步与免责声明", style_h1))
    for act in preflight.get("actions") or []:
        story.append(P("• " + str(act), style_body))
    story.append(Spacer(1, 2 * mm))
    story.append(P(str(preflight.get("disclaimer") or ""), style_muted))

    doc.build(story, canvasmaker=NumberedCanvas)
    return buf.getvalue()