"""v0.6.7 第四轮评审任务 05：生产包备注脱敏回归与字段级脱敏。

保留 EASYF3-7Q9Z + 12.3456 探针，并新增：
- <6 字英文短备注、中文短备注；
- Comment 与正常 MPN 完全相同 / 包含正常 MPN 子串 / 等于正常阻容值；
- 多物料使用相同备注；
- 正常生产参数（型号/参数值/封装/位号/料号）不因备注脱敏被替换；
- 同时核查 production 与 internal 的 BOM、预检 JSON、一致性报告、审计 HTML、
  参数证据、PDF 正文及元数据。
"""
from __future__ import annotations

import csv
import io
import json
import re
import sys
import zipfile
import zlib
from pathlib import Path

import pytest

from easybom import server
from easybom.delivery import _is_remark_protected_key, _scrub_remarks, _scrub_remarks_tree, build_delivery_zip

MARKER = "EASYF3-7Q9Z"
PRICE = "12.3456"
SHORT_ASCII = "Q7X"
SHORT_CN = "特急"
PLACEHOLDER = "（内部备注已脱敏）"

BOM = (
    "位号,值,封装,制造商,料号,供应商料号,数量,分类,单价,备注\n"
    f"R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,{PRICE},内部备注 {MARKER}\n"
    f"R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,{PRICE},RC0603\n"
    f"C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容,{PRICE},100nF\n"
    f"R3,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,{PRICE},{SHORT_CN}\n"
    f"C2,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容,{PRICE},{SHORT_ASCII}\n"
    f"R4,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,{PRICE},RC0603-10K\n"
)

CATALOG = {
    "name": "脱敏参数目录",
    "entries": {
        "C25804": {
            "mpn": "RC0603-10K",
            "manufacturer": "YAGEO",
            "category": "电阻",
            "package": "0603",
            "parameters": {"resistance": "10kΩ", "tolerance": "±1%", "power": "0.1W"},
        },
        "C14663": {
            "mpn": "CC0603-100N",
            "manufacturer": "YAGEO",
            "category": "电容",
            "package": "0603",
            "parameters": {
                "capacitance": "100nF", "voltage": "50V", "tolerance": "±10%",
                "dielectric": "X7R", "polarity": "nonpolarized",
            },
        },
    },
}


def _reset_server_state() -> None:
    server._SESSIONS.clear()
    server._AUDIT_SESSIONS.clear()
    server._CURRENT["key"] = ""
    server._VERIFY_RESULTS.clear()
    server._VERIFY_LATEST.clear()
    server._REQ.audit_id = ""


def _build_production_package(bom_text: str, name: str) -> tuple[bytes, dict]:
    """隔离测试交付层脱敏：保留真实预检数据，仅把 REVIEW 状态替换成 PASS。

    第六轮起 REVIEW 即使人工确认也不能导出正式生产包；本文件验证的是 build_delivery_zip
    的脱敏边界，因此直接调用交付层，不经过服务端的生产资格入口。
    """
    pf = server.run_preflight_check({"profile": "personal"})
    assert pf["status"] == "REVIEW", pf["summary"]
    pf_pass = dict(pf, status="PASS")
    items = server._parse_items_from_text(bom_text, name)
    data, manifest = build_delivery_zip(
        pf_pass, items, bom_text=bom_text, bom_name=name,
        verify_result=server.latest_verification(), mode="production",
    )
    return data, manifest


def _build_packages() -> dict:
    _reset_server_state()
    server.audit_text(BOM, "redaction.csv", context={"projectName": "脱敏验收", "projectId": "PRJ-REDACT"})
    server.run_parameter_verification({"catalog": CATALOG})
    packages = {}
    for mode in ("production", "internal"):
        if mode == "production":
            # 备注会形成待确认审计提示（REVIEW），脱敏回归直接走交付层验证 production 脱敏路径
            data, manifest = _build_production_package(BOM, "redaction.csv")
        else:
            data, manifest, _ = server.run_package_request({"mode": "internal"})
        packages[mode] = (data, manifest)
    return packages


def _rel_name(name: str) -> str:
    parts = name.split("/", 1)
    return parts[1] if len(parts) == 2 else name


def _zip_files(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {_rel_name(n): zf.read(n) for n in zf.namelist() if not n.endswith("/")}


def _pdf_reader_module():
    try:
        import pypdf  # type: ignore
        return pypdf
    except Exception:
        pass
    lib = Path(__file__).resolve().parents[1] / "output" / "v067_final_review" / "_pylibs"
    if lib.exists():
        sys.path.insert(0, str(lib))
        try:
            import pypdf  # type: ignore
            return pypdf
        except Exception:
            return None
    return None


def _pdf_fallback_strings(blob: bytes) -> str:
    parts = [blob.decode("latin-1", "ignore")]
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", blob, re.S):
        try:
            parts.append(zlib.decompress(m.group(1)).decode("latin-1", "ignore"))
        except Exception:
            continue
    return "\n".join(parts)


def _scan_pdf(blob: bytes) -> tuple[str, str]:
    """返回 (正文, 元数据)；优先 pypdf，缺失时退回原始+zlib 扫描。"""
    pypdf = _pdf_reader_module()
    if pypdf is not None:
        reader = pypdf.PdfReader(io.BytesIO(blob))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        meta = json.dumps(dict(reader.metadata or {}), ensure_ascii=False, default=str)
        return text, meta
    raw = _pdf_fallback_strings(blob)
    return raw, raw


def _scan_packages(packages: dict) -> dict:
    """返回每个包每种文件的文本内容与 PDF 扫描结果。"""
    out = {}
    for mode, (data, _manifest) in packages.items():
        files = _zip_files(data)
        text_files = {}
        pdfs = {}
        for rel, blob in files.items():
            low = rel.lower()
            if low.endswith(".pdf"):
                body, meta = _scan_pdf(blob)
                pdfs[rel] = {"body": body, "meta": meta}
            elif low.endswith((".csv", ".json", ".html", ".txt", ".md")):
                text_files[rel] = blob.decode("utf-8-sig", "ignore")
        out[mode] = {"files": files, "text": text_files, "pdf": pdfs}
    return out


def _hits(files: dict, markers: list[str], exclude_pdf: bool = False) -> list[str]:
    hits = []
    for rel, content in files["text"].items():
        for marker in markers:
            if marker in content:
                hits.append(f"{rel}: {marker}")
    if not exclude_pdf:
        for rel, scanned in files["pdf"].items():
            combined = scanned["body"] + "\n" + scanned["meta"]
            for marker in markers:
                if marker in combined:
                    hits.append(f"{rel}: {marker}")
    return hits


def _walk_protected_strings(node, out: list[tuple[str, str]], *, protect=False):
    if isinstance(node, dict):
        for k, v in node.items():
            child_protect = _is_remark_protected_key(k)
            if isinstance(v, str) and child_protect:
                out.append((str(k), v))
            elif isinstance(v, (dict, list)):
                _walk_protected_strings(v, out, protect=child_protect)
    elif isinstance(node, list):
        if protect:
            for v in node:
                if isinstance(v, str):
                    out.append(("[]", v))
                else:
                    _walk_protected_strings(v, out, protect=protect)
        else:
            for v in node:
                _walk_protected_strings(v, out, protect=protect)


def test_production_and_internal_marker_probe_and_short_remarks():
    packages = _build_packages()
    scanned = _scan_packages(packages)
    unique_markers = [MARKER, PRICE, SHORT_ASCII, SHORT_CN]

    prod = scanned["production"]
    internal = scanned["internal"]

    # 探针与短备注（英文 3 字、中文 2 字）不得出现在 production 的任意文本/PDF 正文与元数据
    assert _hits(prod, unique_markers) == []
    # production 仍会以统一占位符替换审计消息中被引用的备注原文
    assert PLACEHOLDER in prod["text"]["04_审计报告/BOM审计报告.html"]
    assert PLACEHOLDER in prod["text"]["00_交付说明/检查状态.json"]
    # 内部包保留原始备注（证明探针有效，不是没检查）
    assert MARKER in internal["text"]["01_BOM/BOM_原始.csv"]
    assert MARKER in internal["text"]["00_交付说明/检查状态.json"]
    assert MARKER in internal["text"]["04_审计报告/BOM审计报告.html"]
    assert SHORT_ASCII in internal["text"]["01_BOM/BOM_原始.csv"]
    assert SHORT_CN in internal["text"]["01_BOM/BOM_原始.csv"]
    # internal PDF 正文包含备注（PDF 可被解析时核查；metadata 也必须可读）
    internal_pdf = internal["pdf"]["04_审计报告/综合审计报告.pdf"]
    assert "EasyBOM" in internal_pdf["meta"]
    if _pdf_reader_module() is not None:
        assert MARKER in internal_pdf["body"]
        assert SHORT_ASCII in internal_pdf["body"]
    prod_pdf = prod["pdf"]["04_审计报告/综合审计报告.pdf"]
    assert MARKER not in prod_pdf["body"] and MARKER not in prod_pdf["meta"]
    assert SHORT_ASCII not in prod_pdf["body"]


def test_bom_comment_columns_removed_but_normal_material_fields_preserved():
    packages = _build_packages()
    scanned = _scan_packages(packages)
    prod_files = scanned["production"]["files"]
    internal_files = scanned["internal"]["files"]

    prod_raw = prod_files["01_BOM/BOM_原始.csv"].decode("utf-8-sig")
    prod_rev = prod_files["01_BOM/BOM_修订.csv"].decode("utf-8-sig")
    rows_raw = list(csv.reader(io.StringIO(prod_raw)))
    rows_rev = list(csv.reader(io.StringIO(prod_rev)))
    # 原始 BOM 脱敏副本剔除单价/备注列，但保留正常生产字段与料号
    assert "备注" not in rows_raw[0] and "单价" not in rows_raw[0]
    assert "料号" in rows_raw[0]
    assert "备注" not in rows_rev[0]
    # 内部包保留原始备注/价格列
    internal_raw = internal_files["01_BOM/BOM_原始.csv"].decode("utf-8-sig")
    assert "备注" in internal_raw.splitlines()[0] and PRICE in internal_raw

    # 正常生产参数不因备注（含 MPN 子串、与 MPN/值相同）被错误替换
    rev_text = prod_rev
    for expected in (
        "RC0603-10K", "CC0603-100N",
        "10k", "100nF", "0603", "C25804", "C14663",
    ):
        assert expected in rev_text
    assert PLACEHOLDER not in rev_text
    assert f"{PLACEHOLDER}-10K" not in prod_rev
    # BOM 修订中两行 R2/R4 的料号保持完整原值（备注 RC0603/RC0603-10K 不污染 MPN）
    by_ref = {row[0]: row for row in rows_rev[1:]}
    assert by_ref["R2"][4] == "RC0603-10K"
    assert by_ref["R4"][4] == "RC0603-10K"
    assert by_ref["C1"][1] == "100nF"
    assert by_ref["R1"][1] == "10k"


def test_production_structured_fields_not_corrupted_by_remark_redaction():
    packages = _build_packages()
    scanned = _scan_packages(packages)
    prod = scanned["production"]
    internal = scanned["internal"]

    # 预检 JSON / 检查状态：受保护字段（型号、参数值、位号、封装等）不含占位符
    for rel in ("00_交付说明/检查状态.json", "06_证据/evidence.json", "06_证据/verification.json"):
        obj = json.loads(prod["text"][rel])
        protected: list[tuple[str, str]] = []
        _walk_protected_strings(obj, protected)
        assert protected, f"{rel} 应包含生产字段"
        bad = [(k, v) for k, v in protected if PLACEHOLDER in v or MARKER in v or SHORT_ASCII in v]
        assert bad == [], f"{rel} 正常生产字段被误替换：{bad[:3]}"

    # 参数证据：目录 MPN/参数与 BOM 正常字段仍在，未被备注替换
    prod_verify = json.loads(prod["text"]["06_证据/verification.json"])
    internal_verify = json.loads(internal["text"]["06_证据/verification.json"])
    for verify in (prod_verify, internal_verify):
        items = verify.get("items") or []
        mpns = {it.get("mpn") for it in items}
        assert "RC0603-10K" in mpns and "CC0603-100N" in mpns
        assert not any(PLACEHOLDER in str(it.get("mpn") or "") for it in items)
        comparisons = [c for it in items for c in (it.get("comparisons") or [])]
        assert any(str(c.get("parameter")) == "resistance" or str(c.get("required") or "") for c in comparisons)
        assert not any(PLACEHOLDER in json.dumps(c, ensure_ascii=False) for c in comparisons)

    # 一致性报告（HTML）与审计 HTML：正常 MPN/值保留，生产包不含备注原文
    # 注：一致性报告只有在存在工程快照/CPL/参数冲突时才列出位号；本夹具验证无备注泄漏，
    # 正常 MPN 保留由审计 HTML、参数证据与 BOM 修订 CSV 覆盖。
    for rel in ("04_审计报告/多源一致性报告.html", "04_审计报告/BOM审计报告.html"):
        html = prod["text"][rel]
        assert f"{PLACEHOLDER}-10K" not in html
        assert MARKER not in html and SHORT_ASCII not in html and SHORT_CN not in html
    audit_html = prod["text"]["04_审计报告/BOM审计报告.html"]
    assert "RC0603-10K" in audit_html and "CC0603-100N" in audit_html
    # 未提供 CPL 时的贴片一致性报告是明确缺数据提示，同样不得夹带备注原文或破坏占位
    cpl_html = prod["text"]["02_贴片装配/贴片一致性报告.html"]
    assert "未提供 CPL" in cpl_html
    assert MARKER not in cpl_html and SHORT_ASCII not in cpl_html and SHORT_CN not in cpl_html
    # 内部审计 HTML 保留备注原文
    assert MARKER in internal["text"]["04_审计报告/BOM审计报告.html"]

    # PDF 正文：正常生产参数 intact，备注原文不泄漏（综合报告只汇总检查状态，不列全部 MPN；
    # MPN 保留已在审计 HTML、verification.json 和 BOM 修订 CSV 中核对）
    prod_pdf = prod["pdf"]["04_审计报告/综合审计报告.pdf"]
    assert "10k" in prod_pdf["body"] or "100nF" in prod_pdf["body"]
    assert f"{PLACEHOLDER}-10K" not in prod_pdf["body"]
    assert MARKER not in prod_pdf["body"]
    assert SHORT_ASCII not in prod_pdf["body"] and SHORT_CN not in prod_pdf["body"]


def test_scrub_helpers_are_field_aware_and_token_bounded():
    # 备注 RC0603 是正常型号 RC0603-10K 的子串：型号字段受保护，消息字段按 token 边界替换
    secrets = ["RC0603", "10k", "特急"]
    node = {
        "mpn": "RC0603-10K",
        "value": "10k",
        "designators": ["R2"],
        "expected": "10kΩ",
        "message": "备注/型号为 `RC0603`，参数值为 `10k`，备注 特急，正常型号 RC0603-10K 不受影响",
        "nested": [{"mpn": "RC0603-10K", "note": "特急"}],
    }
    out = _scrub_remarks_tree(node, secrets)
    assert out["mpn"] == "RC0603-10K"
    assert out["value"] == "10k"
    assert out["designators"] == ["R2"]
    assert out["expected"] == "10kΩ"
    assert out["message"].count(PLACEHOLDER) >= 3
    assert "RC0603-10K" in out["message"]  # 正常型号 token 不被子串备注破坏
    assert "特急" not in out["message"]
    assert out["nested"][0]["mpn"] == "RC0603-10K"
    assert out["nested"][0]["note"] == PLACEHOLDER
    # 短中文备注（2 字）按边界替换；不误伤无备注的其他文本
    assert _scrub_remarks("内部备注：特急。", ["特急"]) == f"内部备注：{PLACEHOLDER}。"
    assert _scrub_remarks("正常工作说明", ["急"]) == "正常工作说明"


def test_multiple_materials_share_same_remark_and_comment_equals_mpn():
    # 多物料共用同一备注 + Comment 与正常 MPN 完全相同：均不得出现在 production 备注位置
    bom = (
        "位号,值,封装,制造商,料号,供应商料号,数量,分类,备注\n"
        "R1,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,产线共用备注ZZ9\n"
        "R2,10k,0603,YAGEO,RC0603-10K,C25804,1,电阻,产线共用备注ZZ9\n"
        "C1,100nF,0603,YAGEO,CC0603-100N,C14663,1,电容,CC0603-100N\n"
    )
    _reset_server_state()
    server.audit_text(bom, "multi.csv", context={"projectName": "多物料备注", "projectId": "PRJ-MULTI"})
    server.run_parameter_verification({"catalog": CATALOG})
    data, _manifest = _build_production_package(bom, "multi.csv")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        files = {_rel_name(n): zf.read(n) for n in zf.namelist() if not n.endswith("/")}
    # 共用短备注在所有文本/PDF 中零命中（占位符可出现在审计消息中）
    scanned = {"text": {k: v.decode("utf-8-sig", "ignore") for k, v in files.items()
                        if k.lower().endswith((".csv", ".json", ".html", ".txt", ".md"))},
               "pdf": {}}
    for k, v in files.items():
        if k.lower().endswith(".pdf"):
            b, m = _scan_pdf(v)
            scanned["pdf"][k] = {"body": b, "meta": m}
    assert "产线共用备注ZZ9" not in "\n".join(scanned["text"].values())
    assert all("产线共用备注ZZ9" not in v["body"] + v["meta"] for v in scanned["pdf"].values())
    # Comment 与 MPN 完全相同：MPN 正常保留，备注列已剔除
    revised = files["01_BOM/BOM_修订.csv"].decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(revised)))
    assert "备注" not in rows[0]
    c1 = next(r for r in rows[1:] if r[0] == "C1")
    assert c1[4] == "CC0603-100N"
    raw = files["01_BOM/BOM_原始.csv"].decode("utf-8-sig")
    assert "备注" not in raw.splitlines()[0]
    assert "CC0603-100N" in raw  # 料号列正常保留