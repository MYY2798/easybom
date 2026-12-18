"""v0.6.7 第五轮 P0-02：正式生产交付统一资格判断。

单一规则来源，供 /api/preflight、/api/package、CLI package、batch、delivery.build_delivery_zip
与 check_delivery_package 共用，避免网页允许/拒绝与后端不一致。

任务类型（明确决定“是否需要贴片坐标校验”）：
- smt_assembly：SMT 贴片生产，必须完成 CPL ↔ 工程快照坐标校验且 PASSED；
- manual_assembly：人工/插件装配，不要求自动贴片坐标，但若仍携带 CPL 则作为生产资料时
  同样必须通过完整性/坐标校验；
- bom_procurement：只采购 BOM、不贴装，不要求 CPL；不能通过删除 CPL/快照把实际贴片任务
  改成该类型——任务类型由请求/交付场景显式声明并写入 manifest/预检结果。

正式生产包（mode=production）要求：
- 预检结论为 PASS（REVIEW 必须显式人工审批 manualReviewApproved=True；BLOCKED/INCOMPLETE/未知拒绝）；
- 工程快照/BOM 未过期；
- smt_assembly 任务坐标校验必须 PASSED 且 checked=true、compared>0、matched>0、mismatched=0；
- 其他任务若提供 CPL，坐标校验也必须 PASSED（不能把未验证/错误 CPL 当生产资料交付）；
- 传入了 CPL 时导出回读 cplValidation.ok 必须为 true。

内部审计包（mode=internal）始终允许导出用于诊断，但 manifest 标记 productionEligible=false，
不得作为生产资料。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

TASK_SMT = "smt_assembly"
TASK_BOM = "bom_procurement"
TASK_MANUAL = "manual_assembly"
DELIVERY_TASKS = (TASK_SMT, TASK_BOM, TASK_MANUAL)

_TASK_ALIASES = {
    "smt": TASK_SMT, "smt_assembly": TASK_SMT, "smt-assembly": TASK_SMT,
    "贴片": TASK_SMT, "smt贴片": TASK_SMT, "smt贴片生产": TASK_SMT, "production": TASK_SMT,
    "bom": TASK_BOM, "bom_only": TASK_BOM, "bom_procurement": TASK_BOM, "procurement": TASK_BOM,
    "purchase": TASK_BOM, "采购": TASK_BOM, "仅采购": TASK_BOM, "不用贴片": TASK_BOM, "无贴装": TASK_BOM,
    "manual": TASK_MANUAL, "manual_assembly": TASK_MANUAL, "hand": TASK_MANUAL,
    "hand_solder": TASK_MANUAL, "人工": TASK_MANUAL, "人工装配": TASK_MANUAL, "手焊": TASK_MANUAL,
}
_SCOPE_ALIASES = {
    "smt": "smt", "贴片": "smt", "auto": "smt",
    "manual": "manual", "hand": "manual", "tht": "manual", "人工": "manual", "手焊": "manual", "插件": "manual",
    "none": "none", "no_assembly": "none", "bom_only": "none", "无": "none", "不贴装": "none",
}


def _clean(v: Any) -> str:
    return str(v if v is not None else "").strip()


def normalize_delivery_task(value: Any) -> str:
    key = _clean(value).lower()
    return _TASK_ALIASES.get(key, "")


def normalize_assembly_scope(value: Any) -> str:
    key = _clean(value).lower()
    return _SCOPE_ALIASES.get(key, "")


def resolve_delivery_task(profile: str = "", delivery_task: Any = "", assembly_scope: Any = "") -> Dict[str, Any]:
    """根据显式任务类型/装配范围/交付场景模板，解析本次交付任务。

    - 显式 deliveryTask 最优先；显式 assemblyScope 可与任务类型交叉确认；
    - 未显式指定时由交付场景模板决定：smt / strict / batch 属于 SMT 贴片任务，
      personal / offline 属于 BOM 采购/离线核对任务（不要求坐标，但也不能被标成贴片生产）；
    - 未知值不被静默当成安全类型：保留 unknown 并在资格判断中阻断。
    """
    raw_task = _clean(delivery_task)
    raw_scope = _clean(assembly_scope)
    task = normalize_delivery_task(raw_task)
    scope = normalize_assembly_scope(raw_scope)
    unknown: List[str] = []
    if raw_task and not task:
        unknown.append(f"未知交付任务类型：{raw_task}")
    if raw_scope and not scope:
        unknown.append(f"未知装配范围：{raw_scope}")
    prof = _clean(profile).lower() or "personal"
    if not task:
        if prof in {"smt", "strict", "batch"}:
            task = TASK_SMT
        elif prof in {"personal", "offline"}:
            task = TASK_BOM
        else:
            task = ""
            unknown.append(f"未知交付场景模板：{prof}")
    # 显式装配范围与任务类型不能自相矛盾
    if scope == "smt" and task in {TASK_BOM, TASK_MANUAL} and raw_scope:
        if raw_scope:
            # assemblyScope=smt 明确表示需要贴片坐标，升级为 SMT 任务，但保留记录
            task = TASK_SMT
    if scope in {"none", "manual"} and task == TASK_SMT and raw_task:
        unknown.append("交付任务类型为 SMT 贴片，但装配范围声明为不贴装/人工装配，互相冲突")
    if scope == "none" and task in {TASK_SMT, TASK_MANUAL} and not raw_task:
        task = TASK_BOM
    requires_coordinate = task == TASK_SMT or scope == "smt"
    return {
        "deliveryTask": task,
        "assemblyScope": scope or ("smt" if task == TASK_SMT else ("manual" if task == TASK_MANUAL else "none")),
        "requiresCoordinateValidation": bool(requires_coordinate),
        "conflicts": unknown,
        # 是否允许生产包携带/交付 CPL：SMT 必需；其他任务可选，但带了就必须已验证通过
        "cplRequiredForProduction": bool(requires_coordinate),
    }


def _val_status(v: Optional[Dict[str, Any]]) -> str:
    if not isinstance(v, dict) or not v:
        return "MISSING"
    return _clean(v.get("status")).upper() or "MISSING"


def evaluate_production_eligibility(
    *,
    preflight: Optional[Dict[str, Any]],
    snapshot_validation: Optional[Dict[str, Any]],
    cpl_present: bool,
    cpl_validation_ok: bool = True,
    manual_review_approved: bool = False,
) -> Dict[str, Any]:
    """统一生产资格判断。返回 eligible + 机器可读 blockers/reasons。"""
    pf = preflight if isinstance(preflight, dict) else {}
    resolved = resolve_delivery_task(
        pf.get("profile") or "",
        pf.get("deliveryTask") or "",
        pf.get("assemblyScope") or "",
    )
    task = resolved["deliveryTask"]
    requires = bool(resolved["requiresCoordinateValidation"])
    blockers: List[Dict[str, str]] = []
    reasons: List[str] = []

    def block(code: str, message: str) -> None:
        blockers.append({"code": code, "message": message})
        reasons.append(message)

    if resolved["conflicts"]:
        for msg in resolved["conflicts"]:
            block("delivery_task_conflict", msg)
    if not task:
        block("delivery_task_unknown", "交付任务类型无法确认，不能按正式生产包放行")

    # 预检总体状态：未知/不完整/阻塞都不得放行
    pf_status = _clean(pf.get("status")).upper()
    if not pf_status:
        block("preflight_missing", "缺少预检状态，无法确认交付资格（未知状态不得默认放行）")
    elif pf_status == "BLOCKED":
        block("preflight_blocked", "预检结论为 BLOCKED，存在阻塞问题")
    elif pf_status == "INCOMPLETE":
        block("preflight_incomplete", "预检结论为 INCOMPLETE，仍有必需检查未完成")
    elif pf_status == "REVIEW":
        # 人工审批既可由调用方显式传入，也可来自预检结果（request.manualReviewApproved 已写入）
        if manual_review_approved is True or pf.get("manualReviewApproved") is True:
            pass
        else:
            block("preflight_review_unapproved", "预检存在待人工确认事项（REVIEW），需显式人工审批后才能进入正式生产")
    elif pf_status != "PASS":
        block("preflight_status_unknown", f"预检状态无法识别：{pf_status}")
    if pf.get("staleDuringCheck"):
        block("preflight_stale_during_check", "预检期间项目状态发生变化，预检结果已过期")
    if pf.get("projectStale"):
        block("project_stale", "工程快照存在影响 BOM 的变更，当前 BOM 已过期")

    sv = snapshot_validation if isinstance(snapshot_validation, dict) else (pf.get("cplSnapshotValidation") or {})
    status = _val_status(sv)
    checked = bool(sv.get("checked")) if isinstance(sv, dict) else False
    compared = int((sv or {}).get("compared") or 0) if isinstance(sv, dict) else 0
    matched = int((sv or {}).get("matched") or 0) if isinstance(sv, dict) else 0
    mismatched = int((sv or {}).get("mismatched") or 0) if isinstance(sv, dict) else 0
    unverified_count = int((sv or {}).get("unverifiedCount") or 0) if isinstance(sv, dict) else 0
    detail = _clean((sv or {}).get("reason")) if isinstance(sv, dict) else ""

    if requires:
        if not cpl_present:
            block("smt_cpl_required", "SMT 贴片交付任务必须提供 CPL 坐标文件与带坐标基准的工程快照")
        elif status == "PASSED":
            if (not checked or compared <= 0 or matched <= 0 or mismatched != 0
                    or unverified_count != 0 or matched + mismatched + unverified_count != compared):
                block("coordinate_passed_inconsistent",
                      "坐标校验标记 PASSED 但缺少有效比较结果（checked/compared/matched/mismatched/unverified 不一致）")
        elif status == "FAILED":
            block("coordinate_mismatch", "CPL 与工程快照坐标一致性校验失败（cplSnapshotValidation=FAILED）：" + detail)
        elif status == "UNVERIFIED":
            block("coordinate_unverified",
                  "SMT 贴片交付任务要求坐标一致性验证通过，但当前为 UNVERIFIED（未完成验证）：" + detail)
        elif status == "NOT_APPLICABLE":
            block("coordinate_not_applicable",
                  "SMT 贴片任务必需的坐标校验为 NOT_APPLICABLE（缺少必需数据），不能降级放行")
        else:
            block("coordinate_missing", "缺少 CPL 与工程快照坐标一致性校验结果")
    else:
        # 非 SMT 任务：不带 CPL 合法；一旦携带 CPL 作为生产资料，就必须通过验证
        if cpl_present:
            if (status == "PASSED" and checked and compared > 0 and matched > 0
                    and mismatched == 0 and unverified_count == 0
                    and matched + mismatched + unverified_count == compared):
                pass
            elif status == "FAILED":
                block("coordinate_mismatch", "交付包携带的 CPL 与工程快照坐标不一致（FAILED）：" + detail)
            elif status == "UNVERIFIED":
                block("coordinate_unverified", "交付包携带了 CPL，但其坐标尚未完成验证（UNVERIFIED）：" + detail)
            else:
                block("coordinate_not_verified",
                      "交付包携带了 CPL，但缺少可确认的坐标一致性验证结果（" + status + "）")
    if cpl_present and cpl_validation_ok is False:
        block("cpl_readback_failed", "CPL 导出回读校验失败（单位缺失/坐标不完整/字段不符）")

    # 预检清单里显式 failed/missing 的必需检查也不能被其它状态掩盖（防御性）
    for chk in pf.get("checklist") or []:
        if not isinstance(chk, dict):
            continue
        if chk.get("required") and chk.get("status") in {"failed", "missing"}:
            code = "required_check_" + _clean(chk.get("key")) + "_" + _clean(chk.get("status"))
            if not any(b["code"] == code for b in blockers):
                block(code, "必需检查未通过或缺失：" + _clean(chk.get("label") or chk.get("key")))

    eligible = not blockers
    return {
        "eligible": eligible,
        "productionEligible": eligible,
        "deliveryTask": task,
        "assemblyScope": resolved["assemblyScope"],
        "requiresCoordinateValidation": requires,
        "coordinateStatus": status,
        "blockers": blockers,
        "blockingReasons": reasons,
        "manualReviewApproved": bool(manual_review_approved is True or pf.get("manualReviewApproved") is True),
    }