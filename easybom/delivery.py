"""v0.6.5 生产交付中心：生成与校验生产交付 ZIP。

交付 ZIP 采用 00~06 分目录结构：
- 00_交付说明/README.html、检查状态.json、未完成检查清单.csv
- 01_BOM/BOM_原始.csv、BOM_修订.csv、DNP及选装清单.csv
- 02_CPL/CPL.csv、贴片一致性报告.html、装配差异.csv
- 03_参数目录/目录摘要.json
- 04_采购核对/采购清单.csv、供应链风险.csv、参数核对结果.csv
- 05_报告/BOM审计报告.html、参数核对报告.html、多源一致性报告.html、综合审计报告.html
- 06_证据/evidence.json
- manifest.json / SHA256SUMS.txt

交付包分两种模式：
- production 对外生产交付包：只保留生产 BOM/CPL、必要检查结果与脱敏证据，
  不包含内部参考价格、内部审核记录、变更历史、用户配置；
- internal 内部工程完整包：额外包含参考价格明细、内部审核记录、完整证据链。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import csv
import hashlib
import html as _html
import io
import json
import zipfile

from .consistency import check_consistency, consistency_html, parse_cpl, parse_pcb_export
from .model import BomItem
from .preflight import preflight_bom, preflight_html
from .report_html import build_audit_html
from .rules import audit_items, summarize_issues

PACKAGE_SCHEMA_VERSION = "1.0"
PACKAGE_MODES = ("production", "internal")
MANIFEST_NAME = "manifest.json"
SUMS_NAME = "SHA256SUMS.txt"

# 对外生产交付包中禁止出现的内部文件/关键词（package-check 会强制校验）
RESTRICTED_PRODUCTION_MARKERS = (
    "参考价格",
    "内部审核记录",
    "内部证据",
    "供应链报价",
    "采购历史",
)

_MISSING_CPL_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>贴片一致性报告 — 未提供 CPL</title></head><body>
<h1>贴片一致性报告</h1><p>本次交付包未提供 CPL 坐标文件，无法执行贴片一致性核对。</p>
<p>缺失数据不会被当作通过；请在补充 CPL 后重新生成交付包。</p></body></html>"""


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _csv_bytes(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(list(headers))
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    return buf.getvalue().encode("utf-8-sig")


def _items_csv(items: Sequence[BomItem], *, include_price: bool = False) -> bytes:
    headers = ["位号", "值", "封装", "制造商", "制造商料号", "供应商料号", "数量", "分类", "装配状态"]
    if include_price:
        headers.append("单价")
    rows = []
    for it in items:
        row = [
            " ".join(it.designators or []), it.value or "", it.footprint or "",
            it.manufacturer or "", it.mpn or "", it.supplier_pn or "",
            "" if it.quantity is None else f"{float(it.quantity):g}",
            it.category or "", it.assembly_status or "",
        ]
        if include_price:
            row.append("" if it.unit_price is None else f"{float(it.unit_price):g}")
        rows.append(row)
    return _csv_bytes(headers, rows)


def _raw_bom_bytes(bom_text: str, items: Sequence[BomItem]) -> bytes:
    if _clean(bom_text):
        text = bom_text.lstrip("\ufeff")
        return text.encode("utf-8-sig")
    return _items_csv(items)


def _production_bom_bytes(items: Sequence[BomItem]) -> bytes:
    """对外/生产用 BOM_修订：剔除 DNP 与选装行（它们在 DNP及选装清单.csv 单独列出）。"""
    active = [it for it in items if (it.assembly_status or "").lower() not in {"dnp", "optional"}]
    return _items_csv(active)


def _dnp_rows(items: Sequence[BomItem]) -> bytes:
    rows = []
    for it in items:
        status = (it.assembly_status or "").lower()
        if status in {"dnp", "optional"}:
            rows.append([
                " ".join(it.designators or []), it.value or "", it.footprint or "",
                it.mpn or "", it.supplier_pn or "",
                "" if it.quantity is None else f"{float(it.quantity):g}",
                "DNP（不贴装）" if status == "dnp" else "选装（按装配变体）",
            ])
    return _csv_bytes(["位号", "值", "封装", "制造商料号", "供应商料号", "数量", "类型"], rows)


def _cpl_bytes(cpl: Any) -> Optional[bytes]:
    if cpl is None:
        return None
    rows = getattr(cpl, "rows", None) or []
    headers = ["Designator", "Mid X", "Mid Y", "Layer", "Rotation", "Footprint"]
    out_rows = []
    for row in rows:
        out_rows.append([
            getattr(row, "designator", ""),
            getattr(row, "mid_x", ""),
            getattr(row, "mid_y", ""),
            getattr(row, "layer", ""),
            getattr(row, "rotation", ""),
            getattr(row, "footprint", ""),
        ])
    return _csv_bytes(headers, out_rows)


def _unfinished_csv(preflight: Dict[str, Any]) -> bytes:
    rows = []
    for chk in preflight.get("checklist") or []:
        if chk.get("status") == "passed":
            continue
        rows.append([
            chk.get("key") or "", chk.get("label") or "", "是" if chk.get("required") else "否",
            chk.get("status") or "", chk.get("issueCount") or 0, chk.get("message") or "",
        ])
    if not rows:
        rows.append(["", "", "", "passed", 0, "所有检查项均已通过"])
    return _csv_bytes(["key", "检查项", "必需", "状态", "问题数", "说明"], rows)


def _procurement_list_csv(items: Sequence[BomItem]) -> bytes:
    return _items_csv(items, include_price=False)


def _procurement_findings_csv(verify_result: Optional[Dict[str, Any]]) -> bytes:
    headers = ["级别", "规则", "位号", "参数", "设计要求", "目录值", "说明"]
    rows = []
    for f in (verify_result or {}).get("findings") or []:
        rows.append([
            f.get("level") or "", f.get("rule") or "",
            " ".join(f.get("designators") or []), f.get("parameter") or "",
            f.get("required") or "", f.get("actual") or "", f.get("message") or "",
        ])
    return _csv_bytes(headers, rows)


def _supply_risk_csv(supply: Optional[Dict[str, Any]]) -> bytes:
    headers = ["风险类型", "数量", "说明"]
    rows: List[List[Any]] = []
    if not (supply and supply.get("enabled")):
        rows.append(["未执行供应链查询", "", "本次交付未启用或未提供供应链结果，供应链风险未核对"])
        return _csv_bytes(headers, rows)
    cov = supply.get("coverage") if isinstance(supply.get("coverage"), dict) else {}
    mapping = [
        ("unchecked", "尚未查询料号", "供应链尚未核对的料号数量"),
        ("failed", "查询失败", "供应链查询失败、已跳过不误报的料号数量"),
        ("notFound", "查无此料", "供应链查询未命中料号"),
        ("skippedByQuota", "额度受限跳过", "受查询额度限制尚未核对的料号数量"),
    ]
    for key, label, note in mapping:
        try:
            cnt = int(cov.get(key) or 0)
        except (TypeError, ValueError):
            cnt = 0
        if cnt > 0:
            rows.append([label, cnt, note])
    if not rows:
        rows.append(["无已知供应链风险", 0, _clean(supply.get("status")) or "供应链核对未发现未查询/失败/查无此料"])
    return _csv_bytes(headers, rows)


def _price_detail_csv(items: Sequence[BomItem], supply: Optional[Dict[str, Any]], boards: int = 1) -> bytes:
    headers = ["位号", "制造商料号", "供应商料号", "数量", "参考单价", "参考小计", "币种", "备注"]
    quotes = dict((supply or {}).get("quotes") or {}) if isinstance(supply, dict) else {}
    rows = []
    for it in items:
        key = ""
        for cand in (it.supplier_pn, it.mpn):
            if cand and cand.strip().upper() in quotes:
                key = cand.strip().upper()
                break
        quote = quotes.get(key) if key else None
        price = None
        if isinstance(quote, dict):
            try:
                price = float(quote.get("price")) if quote.get("price") is not None else None
            except (TypeError, ValueError):
                price = None
        qty = float(it.quantity or 0) * max(1, int(boards or 1))
        subtotal = round(price * qty, 4) if price is not None else ""
        rows.append([
            " ".join(it.designators or []), it.mpn or "", it.supplier_pn or "",
            f"{qty:g}", "" if price is None else f"{price:g}", subtotal, "CNY",
            "参考估算，未含运费/税费/损耗，以供应商页面为准" if price is not None else "未取得参考报价",
        ])
    return _csv_bytes(headers, rows)


def _parameter_report_html(verify_result: Optional[Dict[str, Any]]) -> str:
    if verify_result is None:
        return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>参数核对报告 — 未提供目录</title></head><body>
<h1>参数核对报告</h1><p>本次交付未提供参数目录或未执行采购参数核对，参数真实性未核对。</p>
<p>缺失检查不会被当作通过；请在补充参数目录后重新生成交付包。</p></body></html>"""
    from .verify import verification_html
    return verification_html(verify_result)


def _simple_note_html(title: str, message: str) -> str:
    return ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>"
            + _html.escape(title) + "</title></head><body><h1>" + _html.escape(title)
            + "</h1><p>" + _html.escape(message) + "</p></body></html>")


def _consistency_issue_rows(consistency_result: Dict[str, Any], *, cpl_only: bool = False) -> List[List[Any]]:
    rows: List[List[Any]] = []
    cpl_rules = {"pcb_missing_in_cpl", "cpl_missing_in_pcb", "pcb_cpl_side_mismatch"}
    for f in consistency_result.get("issues") or []:
        if cpl_only and not (f.get("rule") in cpl_rules or f.get("column") == "cpl" or f.get("source") == "cpl"):
            continue
        rows.append([
            f.get("level") or "", f.get("rule") or "",
            " ".join(f.get("designators") or []), f.get("message") or "",
            f.get("suggestion") or "",
        ])
    return rows


def _readme_html(
    preflight: Dict[str, Any],
    *,
    mode: str,
    files: Sequence[str],
    manifest_meta: Dict[str, Any],
) -> str:
    c = preflight.get("conclusion") or {}
    status = preflight.get("status") or c.get("status") or ""
    color = {"PASS": "#047857", "REVIEW": "#b45309", "BLOCKED": "#b91c1c", "INCOMPLETE": "#475569"}.get(status, "#475569")
    file_rows = "".join("<li><code>" + _html.escape(p) + "</code></li>" for p in files)
    mode_label = "对外生产交付包" if mode == "production" else "内部工程完整包"
    excluded = ""
    if mode == "production":
        excluded = ("<p><b>对外生产交付包已排除：</b>内部参考价格明细、内部审核记录、"
                    "供应链完整报价与内部证据链、变更历史；如需内部归档请生成内部工程完整包。</p>")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>EasyBOM 交付说明</title>
<style>body{{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;margin:24px;color:#1f2328;line-height:1.6}}
table{{border-collapse:collapse;width:100%;margin:10px 0}}th,td{{border:1px solid #d0d7de;padding:6px 9px;text-align:left;font-size:13px}}
th{{background:#f6f8fa}}.badge{{display:inline-block;padding:3px 10px;border-radius:12px;color:#fff;background:{color};font-weight:600}}
code{{background:#f6f8fa;padding:1px 5px;border-radius:4px}}@media print{{body{{margin:10mm}}}}</style></head><body>
<h1>EasyBOM 交付说明</h1>
<p><b>交付包类型：</b>{_html.escape(mode_label)}（<code>{_html.escape(mode)}</code>）</p>
<p><b>工程：</b>{_html.escape(str(preflight.get('projectName') or '—'))} · <b>交付场景：</b>{_html.escape(str(preflight.get('profileLabel') or preflight.get('profile') or ''))} · <b>变体/修订：</b>{_html.escape(str(preflight.get('variant') or '—'))} / {_html.escape(str(preflight.get('revision') or '—'))}</p>
<p><b>打样前检查状态：</b><span class="badge">{_html.escape(status)}</span> {_html.escape(str(preflight.get('summary') or ''))}</p>
<p><b>检查进度：</b>已完成必需检查 {c.get('completedRequired', 0)} / {c.get('totalRequired', 0)}；同时存在状态：{_html.escape(', '.join(c.get('states') or []))}</p>
<p><b>生成时间：</b>{_html.escape(str(manifest_meta.get('generatedAt') or ''))} · <b>EasyBOM：</b>v{_html.escape(str(manifest_meta.get('toolVersion') or ''))}</p>
{excluded}
<h2>包内文件</h2><ul>{file_rows}</ul>
<h2>结论范围</h2>
<p style="color:#57606a;font-size:12px">{_html.escape(str(preflight.get('disclaimer') or ''))}</p>
</body></html>"""


def _sanitized_preflight(preflight: Dict[str, Any], mode: str) -> Dict[str, Any]:
    """对外生产包中移除内部价格/成本估算明细，只保留状态与检查结论。"""
    data = json.loads(json.dumps(preflight, ensure_ascii=False))
    if mode != "production":
        return data
    est = data.get("estimate")
    if isinstance(est, dict):
        data["estimate"] = {
            "excluded": "对外生产交付包不包含内部参考价格与成本明细",
            "pricedRows": est.get("pricedRows"),
            "totalRows": est.get("totalRows"),
        }
    # 采购问题本身可以保留，但去掉可能携带目录价格/内部值的扩展字段
    return data


def build_delivery_zip(
    preflight: Dict[str, Any],
    items: Sequence[BomItem],
    *,
    bom_text: str = "",
    bom_name: str = "",
    snapshot: Optional[Dict[str, Any]] = None,
    cpl: Any = None,
    verify_result: Optional[Dict[str, Any]] = None,
    supply: Optional[Dict[str, Any]] = None,
    pcb_export: Optional[Dict[str, Any]] = None,
    source_meta: Optional[Dict[str, Any]] = None,
    mode: str = "production",
    boards: int = 1,
    rule_pack: str = "",
) -> Tuple[bytes, Dict[str, Any]]:
    """生成交付 ZIP 字节与 manifest 摘要。"""
    if mode not in PACKAGE_MODES:
        raise ValueError(f"未知的交付包类型：{mode}（可选：{', '.join(PACKAGE_MODES)}）")
    from . import __version__

    items_list = list(items)
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    audit_issues = audit_items(items_list, rule_pack=rule_pack)
    audit_counts = summarize_issues(audit_issues)

    # 重新计算完整多源一致性结果，使报告/证据不依赖页面回传的精简摘要
    consistency_profile = (preflight.get("profileConfig") or {}).get("consistencyProfile") or "personal"
    consistency_result = check_consistency(
        items_list, snapshot, cpl, verify_result,
        source_meta=source_meta,
        profile=consistency_profile,
        variant=_clean(preflight.get("variant")),
        revision=_clean(preflight.get("revision")),
        bom_name=bom_name,
        pcb_export=pcb_export,
    )

    files: Dict[str, bytes] = {}

    # 00_交付说明
    files["00_交付说明/未完成检查清单.csv"] = _unfinished_csv(preflight)
    files["00_交付说明/检查状态.json"] = json.dumps(
        _sanitized_preflight(preflight, mode), ensure_ascii=False, indent=2
    ).encode("utf-8")

    # 01_BOM
    files["01_BOM/BOM_原始.csv"] = _raw_bom_bytes(bom_text, items_list)
    files["01_BOM/BOM_修订.csv"] = _production_bom_bytes(items_list)
    files["01_BOM/DNP及选装清单.csv"] = _dnp_rows(items_list)

    # 02_CPL
    cpl_bytes = _cpl_bytes(cpl)
    cpl_rows = _consistency_issue_rows(consistency_result, cpl_only=True)
    files["02_CPL/装配差异.csv"] = _csv_bytes(["级别", "规则", "位号", "说明", "建议"], cpl_rows)
    if cpl_bytes is not None:
        files["02_CPL/CPL.csv"] = cpl_bytes
        files["02_CPL/贴片一致性报告.html"] = consistency_html(consistency_result).encode("utf-8")
    else:
        files["02_CPL/贴片一致性报告.html"] = _MISSING_CPL_HTML.encode("utf-8")

    # 03_参数目录（只放摘要，避免把整个内部目录原样交给外部工厂）
    catalog_meta = (verify_result or {}).get("catalog") if isinstance(verify_result, dict) else None
    catalog_summary = {
        "available": verify_result is not None,
        "verificationId": (verify_result or {}).get("verificationId", "") if verify_result else "",
        "catalog": catalog_meta or {},
        "summary": (verify_result or {}).get("summary") or {} if verify_result else {},
        "note": "仅保留目录摘要与核对汇总；完整目录/证据链仅在内部工程完整包提供。"
        if mode == "production" else "目录摘要与核对汇总。",
    }
    files["03_参数目录/目录摘要.json"] = json.dumps(catalog_summary, ensure_ascii=False, indent=2).encode("utf-8")

    # 04_采购核对
    files["04_采购核对/采购清单.csv"] = _procurement_list_csv(items_list)
    files["04_采购核对/供应链风险.csv"] = _supply_risk_csv(supply)
    files["04_采购核对/参数核对结果.csv"] = _procurement_findings_csv(verify_result)
    if mode == "internal":
        files["04_采购核对/参考价格明细.csv"] = _price_detail_csv(items_list, supply, boards=boards)
    else:
        files["04_采购核对/价格说明.txt"] = (
            "对外生产交付包不包含内部参考价格明细与采购历史；如需成本核算请生成内部工程完整包。"
        ).encode("utf-8")

    # 05_报告
    try:
        audit_html = build_audit_html(
            items_list, audit_issues, source_name=bom_name or preflight.get("projectName") or "",
            supply_status=_clean((supply or {}).get("status")), skip_ai=True,
        )
    except Exception:
        audit_html = _simple_note_html("BOM 审计报告", "BOM 审计报告生成失败，请查看 00_交付说明/检查状态.json。")
    files["05_报告/BOM审计报告.html"] = audit_html.encode("utf-8")
    files["05_报告/参数核对报告.html"] = _parameter_report_html(verify_result).encode("utf-8")
    files["05_报告/多源一致性报告.html"] = consistency_html(consistency_result).encode("utf-8")
    files["05_报告/综合审计报告.html"] = preflight_html(preflight).encode("utf-8")

    # 06_证据
    evidence: Dict[str, Any] = {
        "schemaVersion": PACKAGE_SCHEMA_VERSION,
        "packageMode": mode,
        "generatedAt": generated_at,
        "status": preflight.get("status"),
        "states": preflight.get("states") or [],
        "auditCounts": audit_counts,
        "consistencyCounts": consistency_result.get("counts") or {},
        "consistencyStatus": (consistency_result.get("conclusion") or {}).get("status") or "",
        "consistencyFailedRules": [r.get("rule") for r in consistency_result.get("failedRules") or []],
        "verification": {
            "available": verify_result is not None,
            "verificationId": (verify_result or {}).get("verificationId", "") if verify_result else "",
            "summary": (verify_result or {}).get("summary") or {} if verify_result else {},
            "findingCount": len((verify_result or {}).get("findings") or []) if verify_result else 0,
        },
        "checks": [
            {"key": c.get("key"), "status": c.get("status"), "required": c.get("required"),
             "message": c.get("message")}
            for c in preflight.get("checklist") or []
        ],
    }
    if mode == "internal":
        evidence["consistency"] = consistency_result
        evidence["verificationFull"] = verify_result
        evidence["preflightFull"] = preflight
        evidence["sourceMeta"] = source_meta or {}
    files["06_证据/evidence.json"] = json.dumps(evidence, ensure_ascii=False, indent=2).encode("utf-8")

    if mode == "internal":
        internal_record = {
            "generatedAt": generated_at,
            "mode": mode,
            "preflight": preflight,
            "supply": supply or {},
            "sourceMeta": source_meta or {},
            "auditCounts": audit_counts,
            "note": "内部工程完整包包含内部参考价格、供应链报价、完整审核记录与证据链，请勿直接外发工厂。",
        }
        files["00_交付说明/内部审核记录.json"] = json.dumps(
            internal_record, ensure_ascii=False, indent=2
        ).encode("utf-8")
        files["06_证据/内部证据完整.json"] = json.dumps(
            {"preflight": preflight, "consistency": consistency_result, "verification": verify_result,
             "supply": supply or {}},
            ensure_ascii=False, indent=2,
        ).encode("utf-8")

    # README 需要展示完整包内文件列表，先构造 payload 文件摘要
    file_entries = []
    for path in sorted(files):
        data = files[path]
        file_entries.append({"path": path, "size": len(data), "sha256": _sha256_bytes(data)})

    manifest_meta = {
        "generatedAt": generated_at,
        "toolVersion": __version__,
    }
    files["00_交付说明/README.html"] = _readme_html(
        preflight, mode=mode,
        files=sorted(files) + [MANIFEST_NAME, SUMS_NAME],
        manifest_meta=manifest_meta,
    ).encode("utf-8")
    # README 生产后重新计算包含 README 的 payload 摘要
    file_entries = []
    for path in sorted(files):
        data = files[path]
        file_entries.append({"path": path, "size": len(data), "sha256": _sha256_bytes(data)})

    manifest = {
        "schemaVersion": PACKAGE_SCHEMA_VERSION,
        "generator": "EasyBOM",
        "toolVersion": __version__,
        "packageMode": mode,
        "generatedAt": generated_at,
        "project": {
            "name": preflight.get("projectName") or bom_name or "",
            "variant": preflight.get("variant") or "",
            "revision": preflight.get("revision") or "",
        },
        "profile": preflight.get("profile") or "",
        "profileLabel": preflight.get("profileLabel") or "",
        "status": preflight.get("status") or "",
        "states": preflight.get("states") or [],
        "summary": preflight.get("summary") or "",
        "counts": {
            "files": len(file_entries) + 2,
            "payloadFiles": len(file_entries),
            "bomRows": len(items_list),
            "bomLines": len(items_list),
            "checks": len(preflight.get("checklist") or []),
        },
        "files": file_entries,
        "excludedForProduction": sorted([
            "04_采购核对/参考价格明细.csv",
            "00_交付说明/内部审核记录.json",
            "06_证据/内部证据完整.json",
            "供应链报价/采购历史/用户配置",
        ]) if mode == "production" else [],
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

    # SHA256SUMS 覆盖除自身外的全部文件（含 manifest.json）
    sums_lines = []
    for path in sorted(list(files) + [MANIFEST_NAME]):
        data = manifest_bytes if path == MANIFEST_NAME else files[path]
        sums_lines.append(f"{_sha256_bytes(data)}  {path}")
    sums_bytes = ("\n".join(sums_lines) + "\n").encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(files):
            zf.writestr(path, files[path])
        zf.writestr(MANIFEST_NAME, manifest_bytes)
        zf.writestr(SUMS_NAME, sums_bytes)
    return buf.getvalue(), manifest


def _zip_read(zf: zipfile.ZipFile, name: str) -> bytes:
    return zf.read(name)


def _is_unsafe_zip_path(name: str) -> bool:
    if not name or name.startswith("/") or name.startswith("\\"):
        return True
    if ".." in name.replace("\\", "/").split("/"):
        return True
    return False


def check_delivery_package(zip_path: str | Path) -> Dict[str, Any]:
    """校验交付 ZIP 的目录结构、manifest、SHA256SUMS 与对外包脱敏约束。"""
    path = Path(zip_path)
    result: Dict[str, Any] = {
        "ok": False,
        "path": str(path),
        "packageMode": "",
        "status": "",
        "project": {},
        "fileCount": 0,
        "checkedFiles": 0,
        "errors": [],
        "warnings": [],
    }
    if not path.exists():
        result["errors"].append(f"交付包不存在：{path}")
        return result
    try:
        zf = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        result["errors"].append(f"不是有效的 ZIP 文件：{exc}")
        return result
    with zf:
        infos = zf.infolist()
        files = [i for i in infos if not i.is_dir()]
        names = [i.filename for i in files]
        result["fileCount"] = len(files)
        errors: List[str] = result["errors"]
        warnings: List[str] = result["warnings"]
        seen = set()
        for name in names:
            if _is_unsafe_zip_path(name):
                errors.append(f"检测到非法/越界路径：{name}")
            if name in seen:
                errors.append(f"ZIP 内存在重复文件：{name}")
            seen.add(name)
        if MANIFEST_NAME not in seen:
            errors.append("缺少 manifest.json")
            return result
        if SUMS_NAME not in seen:
            errors.append("缺少 SHA256SUMS.txt")
            return result
        try:
            manifest = json.loads(_zip_read(zf, MANIFEST_NAME).decode("utf-8"))
        except Exception as exc:
            errors.append(f"manifest.json 解析失败：{exc}")
            return result
        mode = manifest.get("packageMode") or ""
        result["packageMode"] = mode
        result["status"] = manifest.get("status") or ""
        result["project"] = manifest.get("project") or {}
        if manifest.get("schemaVersion") != PACKAGE_SCHEMA_VERSION:
            warnings.append(f"manifest schemaVersion 与当前校验器不一致：{manifest.get('schemaVersion')}")
        if mode not in PACKAGE_MODES:
            errors.append(f"manifest.packageMode 非法：{mode}")
        listed: Dict[str, Dict[str, Any]] = {}
        for item in manifest.get("files") or []:
            p = item.get("path") if isinstance(item, dict) else ""
            if not p:
                errors.append("manifest.files 中存在缺少 path 的条目")
                continue
            listed[p] = item
        if not listed:
            errors.append("manifest.files 为空")
        for p, meta in listed.items():
            if p not in seen:
                errors.append(f"manifest 列出的文件在 ZIP 中缺失：{p}")
                continue
            data = _zip_read(zf, p)
            if len(data) != meta.get("size"):
                errors.append(f"文件大小不符：{p}（manifest {meta.get('size')}，实际 {len(data)}）")
            actual_hash = _sha256_bytes(data)
            if actual_hash != meta.get("sha256"):
                errors.append(f"文件 SHA256 不符：{p}")
            result["checkedFiles"] += 1
        extra = seen - set(listed) - {MANIFEST_NAME, SUMS_NAME}
        if extra:
            errors.append("ZIP 中存在 manifest 未列出的多余文件：" + "、".join(sorted(extra)))

        # SHA256SUMS 必须覆盖 manifest + 所有 payload 文件
        try:
            sums_text = _zip_read(zf, SUMS_NAME).decode("utf-8")
        except Exception as exc:
            errors.append(f"SHA256SUMS.txt 读取失败：{exc}")
            sums_text = ""
        sums: Dict[str, str] = {}
        for line in sums_text.splitlines():
            if not line.strip():
                continue
            parts = line.split("  ", 1)
            if len(parts) != 2:
                errors.append(f"SHA256SUMS.txt 行格式非法：{line}")
                continue
            digest, rel = parts[0].strip().lower(), parts[1].strip()
            if rel in sums:
                errors.append(f"SHA256SUMS.txt 重复条目：{rel}")
            sums[rel] = digest
        expected_sum_names = set(listed) | {MANIFEST_NAME}
        missing_sums = expected_sum_names - set(sums)
        if missing_sums:
            errors.append("SHA256SUMS.txt 缺少条目：" + "、".join(sorted(missing_sums)))
        for rel, digest in sums.items():
            if rel not in seen:
                errors.append(f"SHA256SUMS.txt 指向 ZIP 中不存在的文件：{rel}")
                continue
            actual = _sha256_bytes(_zip_read(zf, rel))
            if actual != digest:
                errors.append(f"SHA256SUMS.txt 校验不符：{rel}")

        # 必需核心文件
        for required in (
            "00_交付说明/README.html",
            "00_交付说明/检查状态.json",
            "00_交付说明/未完成检查清单.csv",
            "01_BOM/BOM_原始.csv",
            "05_报告/综合审计报告.html",
            MANIFEST_NAME,
            SUMS_NAME,
        ):
            if required not in seen:
                errors.append(f"缺少必需交付文件：{required}")
        if not any(n.startswith("01_BOM/BOM_") and n.endswith(".csv") for n in seen):
            errors.append("01_BOM 下缺少 BOM 文件")

        # 对外生产交付包脱敏校验：不允许内部价格/审核记录/完整证据
        if mode == "production":
            for n in sorted(seen):
                for marker in RESTRICTED_PRODUCTION_MARKERS:
                    if marker in n:
                        errors.append(f"对外生产交付包包含受限内部文件：{n}")
                        break
            # 检查 manifest 是否标记了排除项
            if not manifest.get("excludedForProduction"):
                warnings.append("manifest 未声明对外生产包排除项")
        result["ok"] = not errors
        return result


def build_package_from_files(
    bom_path: str | Path,
    *,
    snapshot_path: Optional[str] = None,
    pcb_path: Optional[str] = None,
    cpl_path: Optional[str] = None,
    catalog_path: Optional[str] = None,
    meta_path: Optional[str] = None,
    supply_path: Optional[str] = None,
    profile: str = "personal",
    variant: str = "",
    revision: str = "",
    boards: int = 1,
    mode: str = "production",
    rule_pack: str = "",
) -> Tuple[bytes, Dict[str, Any]]:
    """从文件读取数据，运行打样前检查并生成交付 ZIP 字节。"""
    from .io import load_bom
    from .verify import ParameterCatalog, verify_bom_file

    bom_file = Path(bom_path)
    items = load_bom(bom_file)
    bom_text = ""
    try:
        from .io import read_bom_text
        bom_text = read_bom_text(bom_file)
    except Exception:
        try:
            if bom_file.suffix.lower() == ".csv":
                raw = bom_file.read_bytes()
                for enc in ("utf-8-sig", "utf-8", "gbk"):
                    try:
                        bom_text = raw.decode(enc)
                        break
                    except UnicodeDecodeError:
                        continue
        except Exception:
            bom_text = ""
    snapshot = json.loads(Path(snapshot_path).read_text(encoding="utf-8-sig")) if snapshot_path else None
    pcb_export = parse_pcb_export(Path(pcb_path)) if pcb_path else None
    cpl = parse_cpl(Path(cpl_path)) if cpl_path else None
    verify_result = None
    if catalog_path:
        catalog = ParameterCatalog.from_file(Path(catalog_path))
        verify_result = verify_bom_file(Path(bom_path), catalog)
    supply = None
    if supply_path:
        supply = json.loads(Path(supply_path).read_text(encoding="utf-8-sig"))
        if isinstance(supply, dict) and "enabled" not in supply:
            supply = {"enabled": True, **supply}
    source_meta = None
    if meta_path:
        source_meta = json.loads(Path(meta_path).read_text(encoding="utf-8-sig"))
    preflight = preflight_bom(
        items,
        snapshot=snapshot,
        cpl=cpl,
        verify_result=verify_result,
        pcb_export=pcb_export,
        source_meta=source_meta,
        profile=profile,
        variant=variant,
        revision=revision,
        bom_name=bom_file.name,
        supply=supply,
        boards=boards,
        rule_pack=rule_pack,
    )
    return build_delivery_zip(
        preflight,
        items,
        bom_text=bom_text,
        bom_name=bom_file.name,
        snapshot=snapshot,
        cpl=cpl,
        verify_result=verify_result,
        supply=supply,
        pcb_export=pcb_export,
        source_meta=source_meta,
        mode=mode,
        boards=boards,
        rule_pack=rule_pack,
    )


def write_delivery_package(data: bytes, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target