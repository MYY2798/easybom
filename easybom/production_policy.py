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
- 预检结论必须为 PASS；REVIEW 只能导出内部审计包，不再允许用布尔开关放行；
  BLOCKED/INCOMPLETE/未知状态一律拒绝；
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


def parse_manual_review_approved(req: Dict[str, Any]) -> bool:
    """严格解析请求里的 manualReviewApproved。

    仅接受 JSON 布尔 true/false；字符串 "true"/"false"、数字 1/0、空串、null、
    旧新字段冲突都直接拒绝（抛 ValueError），不能用 Python 真值把 "false" 当 True。
    """
    if not isinstance(req, dict):
        return False
    has_new = "manualReviewApproved" in req
    has_old = "manual_review_approved" in req
    if not has_new and not has_old:
        return False
    values = []
    if has_new:
        values.append(("manualReviewApproved", req.get("manualReviewApproved")))
    if has_old:
        values.append(("manual_review_approved", req.get("manual_review_approved")))
    for key, value in values:
        if type(value) is not bool:
            raise ValueError(
                f"{key} 只接受 JSON 布尔值 true/false，不接受 {type(value).__name__} 值 {value!r}"
            )
    if len(values) == 2 and values[0][1] != values[1][1]:
        raise ValueError(
            "manualReviewApproved 与 manual_review_approved 同时传入但值冲突，已拒绝本次预检"
        )
    return bool(values[0][1])


def resolve_delivery_task(profile: str = "", delivery_task: Any = "", assembly_scope: Any = "") -> Dict[str, Any]:
    """根据显式任务类型/装配范围/交付场景模板，解析本次交付任务。

    原则（第六轮）：
    - 显式 deliveryTask 最优先；显式 assemblyScope 与任务类型交叉确认，互相矛盾时记录冲突并阻断；
    - 只有在完全没有显式任务和显式范围时，才由交付场景模板决定默认任务
      （smt/strict/batch → SMT；personal/offline → BOM 采购）；
    - profile=smt 但 assemblyScope=none/manual 时不再静默改成采购任务，而是保留冲突；
    - 未知值不被静默当成安全类型：记录 unknown 并在资格判断中阻断。
    """
    raw_task = _clean(delivery_task)
    raw_scope = _clean(assembly_scope)
    task = normalize_delivery_task(raw_task)
    scope = normalize_assembly_scope(raw_scope)
    conflicts: List[str] = []
    if raw_task and not task:
        conflicts.append(f"未知交付任务类型：{raw_task}")
    if raw_scope and not scope:
        conflicts.append(f"未知装配范围：{raw_scope}")
    prof = _clean(profile).lower() or "personal"
    default_task = ""
    if prof in {"smt", "strict", "batch"}:
        default_task = TASK_SMT
    elif prof in {"personal", "offline"}:
        default_task = TASK_BOM
    else:
        conflicts.append(f"未知交付场景模板：{prof}")
    if not task and default_task and not raw_task:
        # 显式传了无法识别的任务类型时，不再回退成模板默认任务，避免“未知值变成安全类型”
        task = default_task
    # 显式装配范围与任务类型不能自相矛盾；不做静默改写
    if scope == "none" and task == TASK_SMT:
        conflicts.append("交付任务为 SMT 贴片，但装配范围为不贴装（none），互相冲突；请显式改选任务或装配范围")
    elif scope == "none" and task == TASK_MANUAL:
        conflicts.append("交付任务为人工装配，但装配范围为不贴装（none），互相冲突")
    elif scope == "manual" and task == TASK_SMT:
        conflicts.append("交付任务为 SMT 贴片，但装配范围为人工/插件装配（manual），互相冲突")
    elif scope == "smt" and task in {TASK_BOM, TASK_MANUAL}:
        conflicts.append("装配范围为 SMT 贴片（smt），但交付任务为仅采购/人工装配，互相冲突")
    elif scope == "manual" and task == TASK_BOM:
        conflicts.append("交付任务为仅采购 BOM，但装配范围声明为人工装配（manual），互相冲突")
    if scope == "smt" and not task:
        # 未知任务 + 明确 SMT 范围：不静默升级成 SMT，仍由 unknown 冲突阻断
        conflicts.append("装配范围为 SMT 贴片，但交付任务类型无法确认")
    requires_coordinate = (task == TASK_SMT)
    return {
        "deliveryTask": task,
        "assemblyScope": scope or ("smt" if task == TASK_SMT else ("manual" if task == TASK_MANUAL else "none")),
        "requiresCoordinateValidation": bool(requires_coordinate),
        "conflicts": conflicts,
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
    if type(manual_review_approved) is not bool:
        raise ValueError(
            f"manual_review_approved 只接受布尔值，不接受 {type(manual_review_approved).__name__}"
        )
    pf_manual = pf.get("manualReviewApproved", False)
    if type(pf_manual) is not bool:
        raise ValueError("预检结果中的 manualReviewApproved 必须是布尔值")
    manual_approved = manual_review_approved is True or pf_manual is True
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

    conflict_messages = list(resolved["conflicts"])
    recorded_conflicts = pf.get("deliveryTaskConflicts")
    if isinstance(recorded_conflicts, list):
        for msg in recorded_conflicts:
            text = _clean(msg)
            if text and text not in conflict_messages:
                conflict_messages.append(text)
    if conflict_messages:
        for msg in conflict_messages:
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
        # v0.6.7 第六轮保守发布政策：REVIEW 只能导出内部审计包用于诊断/留档，
        # 不再开放一个布尔开关把待人工确认事项直接放行成正式生产资料。
        if manual_approved:
            block("preflight_review_not_production_ready",
                  "预检结论为 REVIEW：即使记录了人工确认，当前发布政策仍不允许直接将 REVIEW 放行成正式生产包；"
                  "请修复待确认事项使预检达到 PASS 后再导出，REVIEW 阶段只能导出内部审计包")
        else:
            block("preflight_review_unapproved",
                  "预检存在待人工确认事项（REVIEW），当前发布政策仅允许内部审计包；"
                  "请修复待确认事项使预检达到 PASS 后再导出正式生产包")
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
        "manualReviewApproved": bool(manual_approved),
    }