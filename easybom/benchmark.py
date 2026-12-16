"""真实工程 / 注入案例 Benchmark 评测引擎（v0.5.1）。

目标：让每次规则调整后都能回答「原来能发现的还在不在、新规则有没有误报、
正常工程有没有被误伤、CPL/自动修复是否正确」。本模块只读取案例并运行现有
审计/CPL 检查，不修改 BOM，也不把未标注对象当成正常样本。

目录约定（兼容任意嵌套）::

    benchmark/datasets/<type>/<CASE>/
      case.json          # 案例元数据（bom 相对路径、reviewed_rules、injection...）
      annotations.json   # 人工/注入标注（不写则默认无预期问题）
      catalog.json       # 可选，离线供应链目录
      bom.csv / cpl.csv  # 实际文件可放在任意相对位置

指标以「位号级规则命中」为单位做一对一匹配：
- ``confirmed_defect`` / 注入清单项：命中记 TP，未命中记 FN；
- ``false_positive`` / ``confirmed_clean``：命中记 FP；
- ``accepted_exception`` / ``not_applicable``：规则客观命中但按工程策略放行，
  单独记 acceptedExceptions，不计入 FP；
- ``annotation_complete=true`` 时，reviewed_rules 内未被标注解释的命中记 FP；
  否则记入 unreviewedPredictions，不擅自当成正常样本。
"""
from __future__ import annotations

import importlib.util
import json
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import __version__
from .cpl import check_bom_cpl_files
from .io import load_bom
from .rules import (
    RULESET_LEVELS,
    RULESET_VERSION,
    SUPPLY_RULE_LEVEL,
    audit_items,
    rule_title,
)
from .supplier import open_provider
from .verify import VERIFY_RULES

# 参数核对规则与级别（v0.6.1 起纳入统一 Benchmark 评测）
VERIFY_RULE_LEVELS: Dict[str, str] = {k: v["level"] for k, v in VERIFY_RULES.items()}

# CPL 规则与级别（与 easybom/cpl.py 保持一致；benchmark 只做登记，不重复实现规则）
CPL_RULE_LEVELS: Dict[str, str] = {
    "bom_missing_in_cpl": "Error",
    "cpl_missing_in_bom": "Warning",
    "duplicate_cpl_ref": "Error",
    "dnp_in_cpl": "Warning",
    "variant_mismatch": "Warning",
    "through_hole_in_cpl": "Info",
    "mechanical_in_cpl": "Info",
    "invalid_coordinate": "Error",
    "invalid_rotation": "Warning",
    "invalid_layer": "Warning",
    "cpl_package_mismatch": "Warning",
    "assembly_qty_mismatch": "Warning",
}
ALL_RULE_LEVELS: Dict[str, str] = {
    **RULESET_LEVELS,
    **SUPPLY_RULE_LEVEL,
    **CPL_RULE_LEVELS,
    **VERIFY_RULE_LEVELS,
}

DATASET_TYPES = {"real_annotated", "injected", "regression", "public", "holdout"}
ANNOTATION_LABELS = {
    "confirmed_defect",
    "confirmed_clean",
    "accepted_exception",
    "false_positive",
    "unknown",
    "not_applicable",
}

# 指标字段（JSON 输出与 HTML 报告共用）
METRIC_FIELDS = (
    "tp", "fp", "fn", "tn", "precision", "recall", "f1", "fpr", "fnr",
    "coverage", "acceptedExceptions", "unreviewedPredictions", "ignoredPredictions",
)


def _resolve(base: Path, value: Optional[str]) -> Optional[Path]:
    if not value:
        return None
    path = Path(str(value))
    return path if path.is_absolute() else (base / path).resolve()


def _load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def iter_case_dirs(dataset: Path | str) -> List[Path]:
    """列出一个数据集根目录下的全部案例目录（单案例目录也可直接传入）。"""
    root = Path(dataset)
    if (root / "case.json").is_file():
        return [root]
    if not root.is_dir():
        raise FileNotFoundError(f"数据集目录不存在：{root}")
    dirs = []
    for path in sorted(root.rglob("case.json")):
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        dirs.append(path.parent)
    return dirs


def validate_case(case_dir: Path) -> Dict[str, Any]:
    """校验单个案例；返回缺失字段/文件与未知规则，供 `benchmark validate` 使用。"""
    case_dir = Path(case_dir)
    errors: List[str] = []
    warnings: List[str] = []
    meta = _load_json(case_dir / "case.json")
    if not isinstance(meta, dict):
        return {"case": case_dir.name, "ok": False, "errors": ["case.json 缺失或不是 JSON 对象"], "warnings": []}
    case_id = str(meta.get("case_id") or case_dir.name)
    if not meta.get("case_id"):
        errors.append("缺少 case_id")
    dtype = str(meta.get("dataset_type") or "")
    if dtype not in DATASET_TYPES:
        errors.append(f"dataset_type 必须是 {sorted(DATASET_TYPES)} 之一，当前为 {dtype or '空'}")
    bom = _resolve(case_dir, meta.get("bom"))
    if not meta.get("bom"):
        errors.append("缺少 bom 路径")
    elif not bom or not bom.exists():
        errors.append(f"BOM 文件不存在：{meta.get('bom')}")
    for key in ("cpl", "catalog", "verify_catalog", "annotations"):
        if meta.get(key):
            p = _resolve(case_dir, meta.get(key))
            if not p or not p.exists():
                errors.append(f"{key} 文件不存在：{meta.get(key)}")
    injection = meta.get("injection")
    if injection and not isinstance(injection, dict):
        errors.append("injection 必须是对象，例如 {\"plan\": \"board1\"}")
    rules = meta.get("reviewed_rules")
    if rules is not None:
        if not isinstance(rules, list):
            errors.append("reviewed_rules 必须是规则 ID 列表或 [\"*\"]")
        else:
            unknown = [r for r in rules if r != "*" and r not in ALL_RULE_LEVELS]
            if unknown:
                warnings.append(f"reviewed_rules 包含未登记规则：{unknown}")
    ann_meta = meta.get("annotations") or "annotations.json"
    ann_path = _resolve(case_dir, ann_meta)
    if ann_path and ann_path.exists():
        data = _load_json(ann_path, {})
        findings = data.get("findings") if isinstance(data, dict) else data
        if not isinstance(findings, list):
            errors.append("annotations.json 需包含 findings 数组")
        else:
            for idx, f in enumerate(findings):
                if not isinstance(f, dict):
                    errors.append(f"findings[{idx}] 不是对象")
                    continue
                if not f.get("rule_id"):
                    errors.append(f"findings[{idx}] 缺少 rule_id")
                label = f.get("label") or "confirmed_defect"
                if label not in ANNOTATION_LABELS:
                    errors.append(f"findings[{idx}] label 非法：{label}")
                rid = f.get("rule_id")
                if rid and rid not in ALL_RULE_LEVELS:
                    warnings.append(f"findings[{idx}] 规则 ID 未登记：{rid}")
    if not meta.get("reviewed_rules") and not injection and not (ann_path and ann_path.exists()):
        warnings.append("未声明 reviewed_rules 且没有 annotations/injection，命中不会参与评分")
    return {"case": case_id, "ok": not errors, "errors": errors, "warnings": warnings}


def validate_dataset(dataset: Path | str) -> Dict[str, Any]:
    """校验整个数据集目录，汇总每个案例的结果。"""
    root = Path(dataset)
    if not root.is_dir():
        return {"ok": False, "dataset": str(root), "cases": [], "errors": [f"数据集目录不存在：{root}"]}
    dirs = iter_case_dirs(root)
    results = [validate_case(d) for d in dirs]
    if not dirs:
        results = []
    ok = bool(dirs) and all(r["ok"] for r in results)
    if not dirs:
        return {"ok": False, "dataset": str(root), "cases": [], "errors": ["没有找到任何 case.json"]}
    return {
        "ok": ok,
        "dataset": str(root),
        "cases": len(results),
        "invalid": sum(1 for r in results if not r["ok"]),
        "warnings": sum(len(r["warnings"]) for r in results),
        "results": results,
    }


def _load_injector():
    """加载仓库自带的 tools/inject_defects.py（保持同一份注入方案，不复制规则）。"""
    root = Path(__file__).resolve().parent.parent
    script = root / "tools" / "inject_defects.py"
    if not script.exists():
        raise FileNotFoundError(f"找不到缺陷注入器：{script}")
    spec = importlib.util.spec_from_file_location("easybom_inject_defects", script)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _catalog_provider(catalog: Optional[Path]):
    if not catalog or not catalog.exists():
        return None
    return open_provider(catalog)


def _issue_dicts_from_audit(issues: Iterable[Any], source: str = "bom") -> List[Dict[str, Any]]:
    out = []
    for issue in issues:
        if isinstance(issue, dict):
            out.append({
                "rule": str(issue.get("rule") or ""),
                "level": str(issue.get("level") or "Info"),
                "designators": [str(x) for x in (issue.get("designators") or []) if str(x).strip()],
                "row": int(issue.get("row") or 0),
                "message": str(issue.get("message") or ""),
                "source": source,
            })
        else:
            out.append({
                "rule": str(getattr(issue, "rule", "") or ""),
                "level": str(getattr(issue, "level", "Info") or "Info"),
                "designators": [str(x) for x in (getattr(issue, "designators", None) or []) if str(x).strip()],
                "row": int(getattr(issue, "row_number", 0) or 0),
                "message": str(getattr(issue, "message", "") or ""),
                "source": source,
            })
    return out


def _refs_overlap(expected_refs: Sequence[str], predicted_refs: Sequence[str]) -> bool:
    """位号集合匹配：任一交集；任一侧为空时按规则级匹配。"""
    exp = {str(x).strip().upper() for x in expected_refs if str(x).strip()}
    got = {str(x).strip().upper() for x in predicted_refs if str(x).strip()}
    if not exp:
        return True  # 规则级/板级期望（如 CPL 数量不一致）
    if not got:
        return False
    return bool(exp & got)


def _norm_expected(findings: Any) -> List[Dict[str, Any]]:
    out = []
    if isinstance(findings, dict):
        findings = findings.get("findings") or []
    for item in findings or []:
        if not isinstance(item, dict):
            continue
        rule = str(item.get("rule_id") or item.get("rule") or "").strip()
        if not rule:
            continue
        refs = item.get("designators") or []
        if isinstance(refs, str):
            refs = [x.strip() for x in refs.replace(" ", ",").split(",") if x.strip()]
        out.append({
            "rule": rule,
            "designators": [str(x).strip() for x in refs if str(x).strip()],
            "label": str(item.get("label") or "confirmed_defect"),
            "reason": str(item.get("reason") or ""),
            "row": int(item.get("row") or 0),
            "raw": item,
        })
    return out


def _empty_counts() -> Dict[str, int]:
    return {
        "tp": 0, "fp": 0, "fn": 0, "tn": 0,
        "expectedDefects": 0, "predicted": 0,
        "acceptedExceptions": 0, "unreviewedPredictions": 0, "ignoredPredictions": 0,
        "cleanAlarms": 0, "cleanRows": 0,
    }


def _pct(num: float, den: float) -> Optional[float]:
    if den <= 0:
        return None
    return round(num * 100.0 / den, 2)


def _finalize_metrics(counts: Dict[str, int]) -> Dict[str, Any]:
    tp, fp, fn, tn = counts["tp"], counts["fp"], counts["fn"], counts["tn"]
    # 有“未审核命中”说明没有完整枚举正常样本：精确率/N/A，避免把未知当成无误报
    precision = _pct(tp, tp + fp) if counts.get("unreviewedPredictions", 0) == 0 else None
    recall = _pct(tp, tp + fn)
    f1 = None
    if precision is not None and recall is not None:
        if precision + recall > 0:
            f1 = round(2 * precision * recall / (precision + recall), 2)
        else:
            f1 = 0.0
    fpr = _pct(fp, fp + tn) if (fp + tn) > 0 else None
    fnr = _pct(fn, tp + fn)
    rows = counts.get("cleanRows") or 0
    clean_alarms = counts.get("cleanAlarms") or 0
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "fpr": fpr,
        "fnr": fnr,
        "coverage": None,
        "acceptedExceptions": counts["acceptedExceptions"],
        "unreviewedPredictions": counts["unreviewedPredictions"],
        "ignoredPredictions": counts["ignoredPredictions"],
        "expectedDefects": counts["expectedDefects"],
        "predicted": counts["predicted"],
        "falseAlarmsPer100Rows": _pct(clean_alarms, rows) if rows > 0 else None,
    }


def _matches(expected: Dict[str, Any], predicted: Dict[str, Any]) -> bool:
    """期望项与预测项匹配：位号交集，或注入项行号一致（如重复位号、分类丢失）。"""
    if _refs_overlap(expected.get("designators") or [], predicted.get("designators") or []):
        return True
    exp_row = int(expected.get("row") or 0)
    pred_row = int(predicted.get("row") or 0)
    return bool(exp_row and pred_row and exp_row == pred_row)


def _score_predictions(
    predictions: List[Dict[str, Any]],
    expected: List[Dict[str, Any]],
    reviewed_rules: Optional[set],
) -> Dict[str, Any]:
    """按规则 + 位号交集做一对一匹配，返回命中/误报/漏报明细与计数。"""
    used_pred: set[int] = set()
    details: List[Dict[str, Any]] = []
    counts = _empty_counts()

    filtered: List[Tuple[int, Dict[str, Any]]] = []
    ignored = 0
    for idx, pred in enumerate(predictions):
        rule = pred["rule"]
        if reviewed_rules is not None and "*" not in reviewed_rules and rule not in reviewed_rules:
            ignored += 1
            continue
        filtered.append((idx, pred))
    counts["ignoredPredictions"] = ignored
    counts["predicted"] = len(filtered)

    # 先处理例外/误报/正常标注，让它们占用对应预测，避免被 defect 匹配走
    non_defects = [e for e in expected if e["label"] != "confirmed_defect" and e["label"] != "unknown"]
    defects = [e for e in expected if e["label"] == "confirmed_defect"]
    unknown = [e for e in expected if e["label"] == "unknown"]
    counts["expectedDefects"] = len(defects)

    for exp in non_defects:
        label = exp["label"]
        matched_idx: Optional[int] = None
        for idx, pred in filtered:
            if idx in used_pred:
                continue
            if pred["rule"] == exp["rule"] and _matches(exp, pred):
                matched_idx = idx
                used_pred.add(idx)
                break
        if label in ("accepted_exception", "not_applicable"):
            if matched_idx is not None:
                counts["acceptedExceptions"] += 1
            details.append({
                "rule": exp["rule"], "designators": exp["designators"], "label": label,
                "outcome": "accepted_exception" if matched_idx is not None else "not_triggered",
                "matched": matched_idx is not None,
                "reason": exp.get("reason") or "",
            })
        else:  # false_positive / confirmed_clean
            if matched_idx is not None:
                pred = predictions[matched_idx]
                counts["fp"] += 1
                counts["cleanAlarms"] += 1
                details.append({
                    "rule": exp["rule"], "designators": pred["designators"], "label": label,
                    "outcome": "fp", "matched": True,
                    "message": pred.get("message") or "", "reason": exp.get("reason") or "",
                })
            else:
                # 预登记的误报没有实际触发：规则已收敛，不计分
                details.append({
                    "rule": exp["rule"], "designators": exp["designators"], "label": label,
                    "outcome": "not_triggered", "matched": False,
                    "reason": exp.get("reason") or "",
                })
    for exp in unknown:
        for idx, pred in filtered:
            if idx not in used_pred and pred["rule"] == exp["rule"] and _refs_overlap(exp["designators"], pred["designators"]):
                used_pred.add(idx)
                counts["unreviewedPredictions"] += 1
                break

    for exp in defects:
        matched_idx: Optional[int] = None
        for idx, pred in filtered:
            if idx in used_pred:
                continue
            if pred["rule"] == exp["rule"] and _matches(exp, pred):
                matched_idx = idx
                used_pred.add(idx)
                break
        # 注入清单允许按规则级兜底（例如 designator_gap 注入目标行是 R1，
        # 但实际被删位号是 R3，审计结果只报 R3 与板级行号 0）
        if matched_idx is None and exp.get("injected"):
            for idx, pred in filtered:
                if idx not in used_pred and pred["rule"] == exp["rule"]:
                    matched_idx = idx
                    used_pred.add(idx)
                    break
        if matched_idx is not None:
            pred = predictions[matched_idx]
            counts["tp"] += 1
            details.append({
                "rule": exp["rule"], "designators": pred["designators"], "label": "confirmed_defect",
                "outcome": "tp", "matched": True, "message": pred.get("message") or "",
                "reason": exp.get("reason") or "",
            })
        else:
            counts["fn"] += 1
            details.append({
                "rule": exp["rule"], "designators": exp["designators"], "label": "confirmed_defect",
                "outcome": "fn", "matched": False, "message": "", "reason": exp.get("reason") or "",
            })

    # 剩余未匹配预测：完整标注才记 FP，否则绝不擅自当成正常样本
    for idx, pred in filtered:
        if idx in used_pred:
            continue
        counts["unreviewedPredictions"] += 1
        details.append({
            "rule": pred["rule"], "designators": pred["designators"],
            "label": "", "outcome": "unreviewed_prediction", "matched": False,
            "message": pred.get("message") or "", "reason": "",
        })
    return {"counts": counts, "details": details}


def _case_meta(case_dir: Path) -> Dict[str, Any]:
    meta = _load_json(case_dir / "case.json") or {}
    if not isinstance(meta, dict):
        raise ValueError("case.json 不是对象")
    return meta


def _prepare_case(case_dir: Path) -> Dict[str, Any]:
    """加载一个案例：返回 BOM/CPL 路径、期望标注、reviewed_rules，支持注入动态生成。"""
    meta = _case_meta(case_dir)
    case_id = str(meta.get("case_id") or case_dir.name)
    dtype = str(meta.get("dataset_type") or "regression")
    bom_path = _resolve(case_dir, meta.get("bom"))
    if not bom_path or not bom_path.exists():
        raise FileNotFoundError(f"BOM 文件不存在：{meta.get('bom')}")
    cpl_path = _resolve(case_dir, meta.get("cpl"))
    catalog = _resolve(case_dir, meta.get("catalog"))
    verify_catalog = _resolve(case_dir, meta.get("verify_catalog"))
    injection = meta.get("injection")
    tmp_ctx = None
    manifest = None
    if injection:
        injector = _load_injector()
        tmp_ctx = tempfile.TemporaryDirectory(prefix="easybom_bench_")
        out_dir = Path(tmp_ctx.name)
        plan = injection.get("plan") or meta.get("plan")
        manifest = injector.inject(bom_path, out_dir, plan)
        bom_path = out_dir / manifest["output_xlsx"]
    ann_rel = meta.get("annotations") or "annotations.json"
    ann_path = _resolve(case_dir, ann_rel)
    annotations = _load_json(ann_path, {"findings": []}) if ann_path and ann_path.exists() else {"findings": []}
    findings = annotations.get("findings") if isinstance(annotations, dict) else annotations
    expected = _norm_expected(findings)
    if manifest is not None:
        expected = []
        seen_injected: set[tuple[str, str]] = set()
        for item in manifest.get("items") or []:
            rule = str(item.get("rule") or "")
            target = str(item.get("target") or "").strip()
            if not rule or (rule, target) in seen_injected:
                continue
            seen_injected.add((rule, target))
            expected.append({
                "rule": rule,
                "designators": [target] if target else [],
                "label": "confirmed_defect",
                "reason": str(item.get("reason") or "缺陷注入器预置缺陷"),
                "row": int(item.get("row") or 0),
                "injected": True,
            })
    reviewed = meta.get("reviewed_rules")
    reviewed_set = set(reviewed) if isinstance(reviewed, list) and reviewed else None
    return {
        "case_id": case_id,
        "case_dir": case_dir,
        "dataset_type": dtype,
        "meta": meta,
        "bom_path": bom_path,
        "cpl_path": cpl_path,
        "catalog": catalog,
        "verify_catalog": verify_catalog,
        "expected": expected,
        "reviewed_rules": reviewed_set,
        "annotation_complete": bool(meta.get("annotation_complete", False)),
        "tmp_ctx": tmp_ctx,
        "manifest": manifest,
    }


def evaluate_case(case_dir: Path | str) -> Dict[str, Any]:
    """评测单个案例，返回案例结果（含预测明细、指标、耗时）。"""
    case_dir = Path(case_dir)
    started = time.perf_counter()
    ctx = _prepare_case(case_dir)
    try:
        items = load_bom(ctx["bom_path"])
        provider = _catalog_provider(ctx["catalog"])
        try:
            audit_issues = audit_items(items, provider=provider)
        finally:
            close = getattr(provider, "close", None)
            if callable(close):
                close()
        predictions = _issue_dicts_from_audit(audit_issues, "bom")
        verify_summary = None
        if ctx.get("verify_catalog"):
            from .verify import ParameterCatalog, verify_items

            verify_cat = ParameterCatalog.from_file(ctx["verify_catalog"])
            verify_result = verify_items(items, verify_cat, name=str(ctx["bom_path"]))
            predictions.extend(_issue_dicts_from_audit(verify_result.get("findings") or [], "verify"))
            verify_summary = {
                "findings": len(verify_result.get("findings") or []),
                "metrics": verify_result.get("summary", {}).get("metrics") or {},
                "parameterChecks": verify_result.get("summary", {}).get("parameterCheckCount", 0),
            }
        cpl_summary = None
        if ctx["cpl_path"]:
            cpl_result = check_bom_cpl_files(ctx["bom_path"], ctx["cpl_path"])
            cpl_summary = {
                "ok": cpl_result.get("ok"),
                "counts": cpl_result.get("counts") or {},
                "smtExpected": cpl_result.get("smtExpected", 0),
                "cplUnique": cpl_result.get("cplUnique", 0),
                "matched": cpl_result.get("matched", 0),
            }
            predictions.extend(_issue_dicts_from_audit(cpl_result.get("issues") or [], "cpl"))
        reviewed = ctx["reviewed_rules"]
        expected = ctx["expected"]
        # 未声明 reviewed_rules 时：注入案例用注入规则集合，普通案例用标注里出现的规则集合
        if reviewed is None and expected:
            reviewed = {e["rule"] for e in expected}
        scored = _score_predictions(predictions, expected, reviewed)
        counts = scored["counts"]
        # 完整标注案例：声明 reviewed_rules 内无标注的正常命中记 FP；不完整则已归入 unreviewed
        if ctx["annotation_complete"]:
            fixed_counts = _empty_counts()
            # 重新做一次：把未匹配预测记 FP（完整标注语义）
            for key in ("tp", "fp", "fn", "acceptedExceptions", "cleanAlarms"):
                fixed_counts[key] = counts[key]
            # tp/fn/fp 已在上面；这里按完整标注把 unreviewed_prediction 转成 FP，保持细节可追溯。
            for d in scored["details"]:
                if d["outcome"] == "unreviewed_prediction":
                    d["outcome"] = "fp"
                    d["label"] = "unlabeled_hit"
                    fixed_counts["fp"] += 1
                    fixed_counts["cleanAlarms"] += 1
                    counts["unreviewedPredictions"] -= 1
            fixed_counts["unreviewedPredictions"] = counts["unreviewedPredictions"]
            fixed_counts["ignoredPredictions"] = counts["ignoredPredictions"]
            fixed_counts["expectedDefects"] = counts["expectedDefects"]
            fixed_counts["predicted"] = counts["predicted"]
            fixed_counts["cleanRows"] = len(items)
            counts = fixed_counts
        metrics = _finalize_metrics(counts)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        return {
            "caseId": ctx["case_id"],
            "datasetType": ctx["dataset_type"],
            "status": "scored",
            "board": ctx["meta"].get("board") or "",
            "variant": ctx["meta"].get("variant") or "",
            "rows": len(items),
            "predicted": counts["predicted"],
            "reviewedRules": sorted(reviewed) if reviewed else ["*"],
            "annotationComplete": ctx["annotation_complete"],
            "injection": bool(ctx["manifest"]),
            "cpl": cpl_summary,
            "verify": verify_summary,
            "metrics": metrics,
            "counts": counts,
            "details": scored["details"],
            "expected": len(expected),
            "runtimeMs": elapsed_ms,
            "evaluatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    except Exception as exc:  # 单个案例失败不拖垮整套，但结果明确标 skipped + error
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        return {
            "caseId": ctx["case_id"],
            "datasetType": ctx["dataset_type"],
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
            "runtimeMs": elapsed_ms,
            "metrics": _finalize_metrics(_empty_counts()),
        }
    finally:
        tmp = ctx.get("tmp_ctx")
        if tmp is not None:
            tmp.cleanup()


def _aggregate(cases: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    counts = _empty_counts()
    for case in cases:
        if case.get("status") != "scored":
            continue
        c = case.get("counts") or {}
        for key in counts:
            counts[key] += int(c.get(key) or 0)
    return _finalize_metrics(counts)


def _rule_table(cases: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    stats: Dict[str, Dict[str, int]] = {}
    for case in cases:
        if case.get("status") != "scored":
            continue
        for d in case.get("details") or []:
            rule = d.get("rule") or ""
            if not rule:
                continue
            row = stats.setdefault(rule, _empty_counts())
            outcome = d.get("outcome")
            if outcome == "tp":
                row["tp"] += 1
            elif outcome == "fp":
                row["fp"] += 1
            elif outcome == "fn":
                row["fn"] += 1
            elif outcome == "accepted_exception" and d.get("matched"):
                row["acceptedExceptions"] += 1
            elif outcome == "unreviewed_prediction":
                row["unreviewedPredictions"] += 1
    rows = []
    for rule, counts in sorted(stats.items()):
        m = _finalize_metrics(counts)
        rows.append({
            "rule": rule,
            "title": rule_title(rule),
            "level": ALL_RULE_LEVELS.get(rule, ""),
            **{k: m[k] for k in ("tp", "fp", "fn", "precision", "recall", "f1", "acceptedExceptions", "unreviewedPredictions")},
        })
    return rows


def run_benchmark(dataset: Path | str, output: Optional[Path | str] = None,
                  dataset_types: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """运行目录下全部案例，汇总总指标、分类型指标、规则排行与案例明细。"""
    started = time.perf_counter()
    dirs = iter_case_dirs(dataset)
    wanted = set(dataset_types or [])
    cases: List[Dict[str, Any]] = []
    for case_dir in dirs:
        if wanted:
            meta = _case_meta(case_dir)
            if str(meta.get("dataset_type") or "") not in wanted:
                continue
        cases.append(evaluate_case(case_dir))
    scored = [c for c in cases if c.get("status") == "scored"]
    by_type: Dict[str, Any] = {}
    for dtype in sorted({c["datasetType"] for c in cases}):
        subset = [c for c in cases if c.get("datasetType") == dtype]
        by_type[dtype] = {
            "cases": len(subset),
            "scoredCases": sum(1 for c in subset if c.get("status") == "scored"),
            "errorCases": sum(1 for c in subset if c.get("status") == "error"),
            "metrics": _aggregate(subset),
        }
    rules = _rule_table(cases)
    runtime_ms = round((time.perf_counter() - started) * 1000, 1)
    report = {
        "schemaVersion": 1,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "toolVersion": __version__,
        "ruleSetVersion": RULESET_VERSION,
        "dataset": str(dataset),
        "summary": {
            "cases": len(cases),
            "scoredCases": len(scored),
            "errorCases": sum(1 for c in cases if c.get("status") == "error"),
            "metrics": _aggregate(cases),
            "byDatasetType": by_type,
            "runtimeMs": runtime_ms,
            "avgCaseRuntimeMs": round(
                sum(float(c.get("runtimeMs") or 0) for c in scored) / len(scored), 1
            ) if scored else None,
        },
        "rules": rules,
        "rankings": {
            "falsePositive": [
                {"rule": r["rule"], "title": r["title"], "fp": r["fp"]}
                for r in sorted((x for x in rules if x["fp"] > 0), key=lambda x: -x["fp"])
            ],
            "missed": [
                {"rule": r["rule"], "title": r["title"], "fn": r["fn"]}
                for r in sorted((x for x in rules if x["fn"] > 0), key=lambda x: -x["fn"])
            ],
        },
        "cases": cases,
    }
    if output:
        out = Path(output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _fmt_pct(value: Optional[float]) -> str:
    if value is None:
        return "N/A"
    return f"{value:.2f}%"


def _metric_row(label: str, m: Dict[str, Any]) -> str:
    return (
        f"| {label} | {m['tp']} | {m['fp']} | {m['fn']} | "
        f"{_fmt_pct(m['precision'])} | {_fmt_pct(m['recall'])} | {_fmt_pct(m['f1'])} |"
    )


def report_markdown(report: Dict[str, Any]) -> str:
    """把 benchmark 结果渲染为可打印 Markdown。"""
    s = report["summary"]
    m = s["metrics"]
    lines = [
        "# EasyBOM Benchmark 评测报告",
        "",
        f"- 数据集：`{report.get('dataset')}`",
        f"- 工具版本：{report.get('toolVersion')}（规则集 v{report.get('ruleSetVersion')}）",
        f"- 生成时间：{report.get('generatedAt')}",
        f"- 案例：{s['scoredCases']}/{s['cases']} 成功，错误 {s['errorCases']}；"
        f"总耗时 {s['runtimeMs']} ms，平均 {s.get('avgCaseRuntimeMs')} ms/案例",
        "",
        "## 总览",
        "",
        "| 范围 | TP | FP | FN | 精确率 | 召回率 | F1 |",
        "|---|---:|---:|---:|---:|---:|---:|",
        _metric_row("全部案例", m),
    ]
    for dtype, group in (s.get("byDatasetType") or {}).items():
        lines.append(_metric_row(f"{dtype}（{group['scoredCases']} 例）", group["metrics"]))
    lines.extend([
        "",
        f"- 已接受例外：{m['acceptedExceptions']} 条；未审核命中：{m['unreviewedPredictions']} 条；"
        f"不参与评分：{m['ignoredPredictions']} 条",
        "",
        "## 按规则",
        "",
        "| 规则 | 规则名 | 级别 | TP | FP | FN | 精确率 | 召回率 | F1 |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ])
    for r in report.get("rules") or []:
        lines.append(
            f"| `{r['rule']}` | {r.get('title') or ''} | {r.get('level') or ''} | {r['tp']} | {r['fp']} | "
            f"{r['fn']} | {_fmt_pct(r['precision'])} | {_fmt_pct(r['recall'])} | {_fmt_pct(r['f1'])} |"
        )
    fp_rank = (report.get("rankings") or {}).get("falsePositive") or []
    fn_rank = (report.get("rankings") or {}).get("missed") or []
    if fp_rank:
        lines.extend(["", "### 误报排行", "", "| 规则 | 误报数 |", "|---|---:|"])
        lines.extend(f"| `{x['rule']}` {x.get('title') or ''} | {x['fp']} |" for x in fp_rank)
    if fn_rank:
        lines.extend(["", "### 漏报排行", "", "| 规则 | 漏报数 |", "|---|---:|"])
        lines.extend(f"| `{x['rule']}` {x.get('title') or ''} | {x['fn']} |" for x in fn_rank)
    lines.extend([
        "",
        "## 案例明细",
        "",
        "| 案例 | 类型 | 状态 | 行数 | TP | FP | FN | 未审核 | 耗时 ms |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ])
    for c in report.get("cases") or []:
        cm = c.get("metrics") or {}
        lines.append(
            f"| {c.get('caseId')} | {c.get('datasetType')} | {c.get('status')} | {c.get('rows', 0)} | "
            f"{cm.get('tp', 0)} | {cm.get('fp', 0)} | {cm.get('fn', 0)} | "
            f"{cm.get('unreviewedPredictions', 0)} | {c.get('runtimeMs', 0)} |"
        )
    lines.extend([
        "",
        "> 说明：未完成人工全量标注的案例，未知命中记为“未审核”而不计作误报；"
        "真实工程准确率/误报率需在人工标注后才能发布。",
    ])
    return "\n".join(lines) + "\n"


def _html_escape(text: Any) -> str:
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def report_html(report: Dict[str, Any]) -> str:
    """生成单文件 HTML 报告（可打印/离线查看）。"""
    s = report["summary"]
    m = s["metrics"]
    rows = []
    for dtype, group in (s.get("byDatasetType") or {}).items():
        gm = group["metrics"]
        rows.append(
            f"<tr><td>{_html_escape(dtype)}（{group['scoredCases']} 例）</td>"
            f"<td>{gm['tp']}</td><td>{gm['fp']}</td><td>{gm['fn']}</td>"
            f"<td>{_fmt_pct(gm['precision'])}</td><td>{_fmt_pct(gm['recall'])}</td><td>{_fmt_pct(gm['f1'])}</td></tr>"
        )
    rule_rows = "".join(
        f"<tr><td><code>{_html_escape(r['rule'])}</code></td><td>{_html_escape(r.get('title'))}</td>"
        f"<td>{_html_escape(r.get('level'))}</td><td>{r['tp']}</td><td>{r['fp']}</td><td>{r['fn']}</td>"
        f"<td>{_fmt_pct(r['precision'])}</td><td>{_fmt_pct(r['recall'])}</td><td>{_fmt_pct(r['f1'])}</td></tr>"
        for r in report.get("rules") or []
    )
    case_rows = "".join(
        f"<tr><td>{_html_escape(c.get('caseId'))}</td><td>{_html_escape(c.get('datasetType'))}</td>"
        f"<td>{_html_escape(c.get('status'))}</td><td>{c.get('rows', 0)}</td>"
        f"<td>{(c.get('metrics') or {}).get('tp', 0)}</td><td>{(c.get('metrics') or {}).get('fp', 0)}</td>"
        f"<td>{(c.get('metrics') or {}).get('fn', 0)}</td><td>{c.get('runtimeMs', 0)}</td></tr>"
        for c in report.get("cases") or []
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>EasyBOM Benchmark 报告</title>
<style>
body{{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;margin:28px;color:#1f2937;background:#f8fafc}}
h1{{font-size:22px}} h2{{font-size:17px;margin-top:24px}}
.card{{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:16px;margin:12px 0}}
table{{border-collapse:collapse;width:100%;background:#fff;font-size:13px;margin:8px 0}}
th,td{{border:1px solid #e2e8f0;padding:6px 9px;text-align:left}} th{{background:#f1f5f9}}
.muted{{color:#64748b;font-size:12px}} code{{background:#f1f5f9;padding:1px 5px;border-radius:4px}}
</style></head><body>
<h1>EasyBOM Benchmark 评测报告</h1>
<div class="card">
<p>数据集：<code>{_html_escape(report.get('dataset'))}</code> · 工具版本 {_html_escape(report.get('toolVersion'))} · 规则集 v{_html_escape(report.get('ruleSetVersion'))} · {_html_escape(report.get('generatedAt'))}</p>
<p><b>案例 {s['scoredCases']}/{s['cases']} 成功</b>，错误 {s['errorCases']}，总耗时 {s['runtimeMs']} ms（平均 {s.get('avgCaseRuntimeMs')} ms/案例）</p>
<table><thead><tr><th>范围</th><th>TP</th><th>FP</th><th>FN</th><th>精确率</th><th>召回率</th><th>F1</th></tr></thead>
<tbody><tr><td><b>全部案例</b></td><td>{m['tp']}</td><td>{m['fp']}</td><td>{m['fn']}</td><td>{_fmt_pct(m['precision'])}</td><td>{_fmt_pct(m['recall'])}</td><td>{_fmt_pct(m['f1'])}</td></tr>{''.join(rows)}</tbody></table>
<p class="muted">已接受例外 {m['acceptedExceptions']} 条 · 未审核命中 {m['unreviewedPredictions']} 条 · 不参与评分 {m['ignoredPredictions']} 条</p>
</div>
<h2>按规则</h2><table><thead><tr><th>规则</th><th>规则名</th><th>级别</th><th>TP</th><th>FP</th><th>FN</th><th>精确率</th><th>召回率</th><th>F1</th></tr></thead><tbody>{rule_rows}</tbody></table>
<h2>案例明细</h2><table><thead><tr><th>案例</th><th>类型</th><th>状态</th><th>行数</th><th>TP</th><th>FP</th><th>FN</th><th>耗时 ms</th></tr></thead><tbody>{case_rows}</tbody></table>
<p class="muted">未完成人工全量标注的案例，未知命中记为“未审核”而不计作误报；真实工程准确率/误报率需在人工标注后才能发布。</p>
</body></html>
"""


def write_report(report: Dict[str, Any], output: Path | str) -> Path:
    """按扩展名写 JSON / Markdown / HTML 报告。"""
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    suffix = out.suffix.lower()
    if suffix == ".json":
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    elif suffix in (".html", ".htm"):
        out.write_text(report_html(report), encoding="utf-8")
    else:
        out.write_text(report_markdown(report), encoding="utf-8")
    return out


def compare_reports(baseline: Dict[str, Any], current: Dict[str, Any]) -> Dict[str, Any]:
    """对比基线与当前结果：总体指标变化 + 逐规则新增/修复项。"""
    def _rules(rep: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        return {r["rule"]: r for r in rep.get("rules") or []}

    b_rules, c_rules = _rules(baseline), _rules(current)
    bm = (baseline.get("summary") or {}).get("metrics") or {}
    cm = (current.get("summary") or {}).get("metrics") or {}

    def _delta(field: str):
        if bm.get(field) is None or cm.get(field) is None:
            return None
        return round(float(cm[field]) - float(bm[field]), 2)

    overall = {
        "deltaTp": int(cm.get("tp", 0)) - int(bm.get("tp", 0)),
        "deltaFp": int(cm.get("fp", 0)) - int(bm.get("fp", 0)),
        "deltaFn": int(cm.get("fn", 0)) - int(bm.get("fn", 0)),
        "deltaPrecision": _delta("precision"),
        "deltaRecall": _delta("recall"),
        "deltaF1": _delta("f1"),
    }
    per_rule = []
    for rule in sorted(set(b_rules) | set(c_rules)):
        b = b_rules.get(rule) or {}
        c = c_rules.get(rule) or {}
        btp, bfp, bfn = int(b.get("tp", 0)), int(b.get("fp", 0)), int(b.get("fn", 0))
        ctp, cfp, cfn = int(c.get("tp", 0)), int(c.get("fp", 0)), int(c.get("fn", 0))
        d_tp, d_fp, d_fn = ctp - btp, cfp - bfp, cfn - bfn
        if d_fp > 0 or d_fn > 0 or d_tp < 0:
            status = "regressed"
        elif d_fp < 0 or d_fn < 0 or d_tp > 0:
            status = "improved"
        elif rule not in b_rules:
            status = "new"
        elif rule not in c_rules:
            status = "removed"
        else:
            status = "unchanged"
        per_rule.append({
            "rule": rule,
            "title": c.get("title") or b.get("title") or rule_title(rule),
            "baselineTp": btp, "baselineFp": bfp, "baselineFn": bfn,
            "currentTp": ctp, "currentFp": cfp, "currentFn": cfn,
            "deltaTp": d_tp, "deltaFp": d_fp, "deltaFn": d_fn,
            "status": status,
        })
    regressions = [r for r in per_rule if r["status"] == "regressed"]
    improvements = [r for r in per_rule if r["status"] == "improved"]
    return {
        "schemaVersion": 1,
        "baselineGeneratedAt": baseline.get("generatedAt"),
        "currentGeneratedAt": current.get("generatedAt"),
        "baselineVersion": baseline.get("toolVersion"),
        "currentVersion": current.get("toolVersion"),
        "overall": overall,
        "perRule": per_rule,
        "regressions": regressions,
        "improvements": improvements,
        "hasRegression": bool(regressions),
    }


def compare_markdown(diff: Dict[str, Any]) -> str:
    o = diff["overall"]
    lines = [
        "# EasyBOM Benchmark 基线对比",
        "",
        f"- 基线：{diff.get('baselineVersion')}（{diff.get('baselineGeneratedAt')}）",
        f"- 当前：{diff.get('currentVersion')}（{diff.get('currentGeneratedAt')}）",
        f"- 总体变化：TP {o['deltaTp']:+d}，FP {o['deltaFp']:+d}，FN {o['deltaFn']:+d}；"
        f"精确率 {o['deltaPrecision'] if o['deltaPrecision'] is not None else 'N/A'} pp，"
        f"召回率 {o['deltaRecall'] if o['deltaRecall'] is not None else 'N/A'} pp",
        "",
        "| 规则 | 基线 TP/FP/FN | 当前 TP/FP/FN | 变化（TP/FP/FN） | 结论 |",
        "|---|---|---|---|---|",
    ]
    for r in diff.get("perRule") or []:
        lines.append(
            f"| `{r['rule']}` | {r['baselineTp']}/{r['baselineFp']}/{r['baselineFn']} | "
            f"{r['currentTp']}/{r['currentFp']}/{r['currentFn']} | "
            f"{r['deltaTp']:+d}/{r['deltaFp']:+d}/{r['deltaFn']:+d} | {r['status']} |"
        )
    lines.append("")
    if diff.get("regressions"):
        lines.append(f"发现 {len(diff['regressions'])} 条规则回退，请先排查再发布。")
    else:
        lines.append("未发现回退。")
    return "\n".join(lines) + "\n"