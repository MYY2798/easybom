"""v0.6.2 工程元器件实例模型、工程变化同步与问题状态管理。

定位：
- 把 BOM 物料行（一行多个位号）重新关联到工程里的独立器件实例；
- 每个实例保留它在原理图图页、PCB、BOM、CPL 中的引用；
- 工程快照发生变化时，比较出变更位号并标记旧审计结果已过期（Stale）；
- 支持只重新核对受影响器件（全局规则仍全量重算），并与全量审计做一致性校验；
- 记录问题生命周期状态：Open / Resolved / Changed / Stale / Removed / Waived / Unverified。

边界：
- 只做只读建模与比较，不修改 EDA 工程、不写回器件；
- 多板位号重名时保留全部候选并标记歧义，不默认选择第一块板；
- 增量复审结果默认与全量离线审计做一致性检查，不一致时回退到全量结果。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .model import BomItem
from .rules import RULESET_LEVELS, AuditIssue, audit_items

INSTANCE_SCHEMA_VERSION = "2.0"
ISSUE_STATUSES = ("Open", "Resolved", "Changed", "Stale", "Removed", "Waived", "Unverified")

# 依赖整块 BOM 才能判定的规则：增量复审时仍必须全量重算，不能只算受影响行。
GLOBAL_RULES = frozenset({
    "duplicate_designator",
    "designator_gap",
    "duplicate_part_row",
    "mpn_conflict",
    "quantity_ref_mismatch",
    "invalid_designator",
})

ROLE_ELECTRICAL = "电气元器件"
ROLE_TESTPOINT = "测试点"
ROLE_MECHANICAL = "机械器件"
ROLE_MOUNTING = "安装孔"
ROLE_FIDUCIAL = "光学定位点"
ROLE_DOCUMENT = "文档对象"
ROLE_UNKNOWN = "未识别"
ROLES = (ROLE_ELECTRICAL, ROLE_TESTPOINT, ROLE_MECHANICAL, ROLE_MOUNTING,
         ROLE_FIDUCIAL, ROLE_DOCUMENT, ROLE_UNKNOWN)

ASSEMBLY_SMT = "SMT"
ASSEMBLY_THT = "THT"
ASSEMBLY_HAND = "手焊"
ASSEMBLY_MECHANICAL = "机械装配"
ASSEMBLY_PURCHASED = "外购组件"
ASSEMBLY_DNP = "DNP"
ASSEMBLY_OPTIONAL = "选装"
ASSEMBLY_UNKNOWN = "未识别"
ASSEMBLY_METHODS = (ASSEMBLY_SMT, ASSEMBLY_THT, ASSEMBLY_HAND, ASSEMBLY_MECHANICAL,
                    ASSEMBLY_PURCHASED, ASSEMBLY_DNP, ASSEMBLY_OPTIONAL, ASSEMBLY_UNKNOWN)

_THROUGH_HOLE_HINTS = (
    "dip", "through hole", "through-hole", "thru hole", "thru-hole", "tht", "pth",
    "to-92", "to-220", "to-247", "to-126", "to-3p", "hc-49", "res_1/4w", "res_1/2w",
    "axial", "轴向导", "径向引线", "radial",
    "-th_", "_th_", "-th-", "-th ", "插件", "直插", "排针", "排母", "通孔",
)
_HAND_SOLDER_HINTS = ("手焊", "手工焊", "手工焊接", "hand solder", "hand-solder")
_MECHANICAL_CATEGORIES = {"结构件", "机械件", "机械器件", "外壳", "螺丝", "螺母", "铜柱", "包装", "线材"}
_PURCHASED_CATEGORIES = {"模块", "成品", "外购件", "外购组件", "屏幕", "传感器模块"}


def _clean(value: Any) -> str:
    return str(value if value is not None else "").strip()


def norm_designator(value: Any) -> str:
    """位号归一：去空白、转大写，保留原有字符结构（不做模糊匹配）。"""
    return re.sub(r"\s+", "", _clean(value)).upper()


def _prefix(designator: str) -> str:
    match = re.match(r"^([A-Za-z]+)", designator or "")
    return match.group(1).upper() if match else ""


def infer_role(designator: str = "", category: str = "", footprint: str = "",
               comment: str = "", value: str = "", add_into_bom: Optional[bool] = None) -> str:
    """按位号前缀 + 类别/封装/描述推断器件角色。保守优先：无法确认时算电气或未识别。"""
    ref = norm_designator(designator)
    prefix = _prefix(ref)
    cat = _clean(category)
    fp = _clean(footprint).lower()
    text = " ".join([_clean(comment), _clean(value), _clean(category)]).lower()

    if prefix in {"TP", "TEST"} or cat == "测试点" or "test point" in text or "testpoint" in text:
        return ROLE_TESTPOINT
    if prefix in {"FID", "FIDUCIAL", "MK"} or "fiducial" in text or "光学定位" in text or "mark point" in fp:
        return ROLE_FIDUCIAL
    if prefix in {"MH", "MT", "MOUNT"} or cat in {"安装孔", "定位孔"} or "mounting hole" in text:
        return ROLE_MOUNTING
    if prefix in {"DOC", "TXT", "LOGO"} or cat in {"文档", "文档对象", "标注", "标识"}:
        return ROLE_DOCUMENT
    if cat in _MECHANICAL_CATEGORIES or prefix in {"M", "SCREW", "STANDOFF"}:
        return ROLE_MECHANICAL
    if prefix or add_into_bom is True:
        return ROLE_ELECTRICAL
    if add_into_bom is False:
        return ROLE_MECHANICAL
    return ROLE_UNKNOWN


def infer_assembly(role: str = "", assembly_status: str = "", quantity: Optional[float] = None,
                   footprint: str = "", category: str = "", comment: str = "", value: str = "",
                   raw_text: str = "", explicit: str = "") -> str:
    """推断装配方式；DNP/选装优先，其次显式字段、手焊/通孔、机械角色。"""
    explicit_text = _clean(explicit)
    if explicit_text:
        low = explicit_text.lower()
        if "dnp" in low or "不贴" in explicit_text:
            return ASSEMBLY_DNP
        if "选装" in explicit_text or "可选" in explicit_text or "optional" in low:
            return ASSEMBLY_OPTIONAL
        if "手焊" in explicit_text or "hand" in low:
            return ASSEMBLY_HAND
        if "tht" in low or "直插" in explicit_text or "插件" in explicit_text or "通孔" in explicit_text:
            return ASSEMBLY_THT
        if "机械" in explicit_text:
            return ASSEMBLY_MECHANICAL
        if "外购" in explicit_text:
            return ASSEMBLY_PURCHASED
        if "smt" in low:
            return ASSEMBLY_SMT
    status = _clean(assembly_status).lower()
    if status == "dnp" or (quantity is not None and quantity == 0):
        return ASSEMBLY_DNP
    if status == "optional":
        return ASSEMBLY_OPTIONAL
    hay = " ".join([_clean(comment), _clean(value), _clean(category), _clean(raw_text)]).lower()
    if "dnp" in hay or "不贴" in hay:
        return ASSEMBLY_DNP
    if any(h in hay for h in _HAND_SOLDER_HINTS):
        return ASSEMBLY_HAND
    if any(h in _clean(footprint).lower() for h in _THROUGH_HOLE_HINTS):
        return ASSEMBLY_THT
    if "选装" in hay or "可选" in hay or "可选贴装" in hay:
        return ASSEMBLY_OPTIONAL
    if role in {ROLE_MOUNTING, ROLE_MECHANICAL}:
        return ASSEMBLY_MECHANICAL
    if _clean(category) in _PURCHASED_CATEGORIES:
        return ASSEMBLY_PURCHASED
    if role in {ROLE_ELECTRICAL, ROLE_TESTPOINT, ROLE_FIDUCIAL}:
        return ASSEMBLY_SMT
    return ASSEMBLY_UNKNOWN


def _obj_get(obj: Any, *names: str, default: Any = "") -> Any:
    """从 dataclass/对象或 dict 里按多个候选字段名取值。"""
    if isinstance(obj, dict):
        for name in names:
            if name in obj and obj[name] is not None:
                return obj[name]
        return default
    for name in names:
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                return value
    return default


def _footprint_name(value: Any) -> str:
    if isinstance(value, dict):
        return _clean(value.get("name") or value.get("title") or value.get("footprint") or "")
    if isinstance(value, str):
        return _clean(value)
    name = _clean(getattr(value, "name", ""))
    return name


def _layer_label(value: Any) -> str:
    text = _clean(value)
    low = text.lower()
    if low in {"1", "top", "t", "front", "顶层", "顶面", "正面"}:
        return "Top"
    if low in {"2", "bottom", "b", "back", "底层", "底面", "背面"}:
        return "Bottom"
    return text


# v0.6.7 补强：PCB 坐标单位归一（与 cpl._UNIT_ALIASES 保持同一套写法）。
# 快照只有在明确声明单位（如 tools/export_project_snapshot.js 的 pcb.unit = "mil"）时
# 才参与 CPL 坐标比对；不认识或未声明一律视为空串，不做默认猜测。
_PCB_UNIT_ALIASES = {"mm": "mm", "mil": "mil", "in": "in", "inch": "in", "inches": "in"}


def _pcb_coord_unit(value: Any) -> str:
    return _PCB_UNIT_ALIASES.get(_clean(value).lower(), "")


# v0.6.7 第四轮评审任务 01：坐标基准语义归一表。只接受明确写出的约定，
# 任何缺失/未知字段保持空串（由 CPL 坐标比对判 UNVERIFIED），不隐式补默认值。
_COORD_VALUE_ALIASES = {
    "system": {"cartesian-2d": "cartesian-2d", "cartesian": "cartesian-2d"},
    "frame": {"board-absolute": "board-absolute", "absolute": "board-absolute", "board_absolute": "board-absolute"},
    "origin": {"board-origin": "board-origin", "board_origin": "board-origin"},
    "yAxis": {"up": "up", "y-up": "up"},
    "rotationUnit": {"deg": "deg", "degree": "deg", "degrees": "deg", "°": "deg"},
    "rotationDirection": {"ccw": "ccw", "counterclockwise": "ccw", "counter-clockwise": "ccw"},
    "rotationConvention": {"mod360": "mod360", "mod-360": "mod360", "0-360": "mod360"},
    "layerConvention": {"top-bottom": "top-bottom", "topbottom": "top-bottom", "top/bottom": "top-bottom"},
}


def _canonical_coordinate(raw_coord: Any, fallback_unit: Any = "") -> Dict[str, str]:
    """把快照里的 PCB 坐标基准声明归一；缺失字段留空串，不做默认猜测。"""
    coord = raw_coord if isinstance(raw_coord, dict) else {}
    out: Dict[str, str] = {}
    for key, aliases in _COORD_VALUE_ALIASES.items():
        out[key] = aliases.get(_clean(coord.get(key)).lower(), "")
    out["unit"] = _pcb_coord_unit(coord.get("unit") or fallback_unit)
    out["unitSource"] = _clean(coord.get("unitSource") or coord.get("unit_source") or "")
    return out


def _empty_coordinate() -> Dict[str, str]:
    return {key: "" for key in list(_COORD_VALUE_ALIASES) + ["unit", "unitSource"]}


def _normalize_component(comp: Any, *, kind: str, board: str = "", page: str = "",
                         sheet_id: str = "", doc_id: str = "") -> Optional[Dict[str, Any]]:
    """把页面采集 / CLI 导出的单个器件统一成快照内部结构。"""
    if not isinstance(comp, dict):
        return None
    designator = norm_designator(comp.get("designator") or comp.get("ref") or comp.get("位号"))
    if not designator:
        return None
    other = comp.get("otherProperty") or comp.get("other_property") or comp.get("properties")
    if not isinstance(other, dict):
        other = {}
    value = _clean(comp.get("value") or comp.get("comment") or comp.get("name") or comp.get("值") or comp.get("名称"))
    footprint = _footprint_name(comp.get("footprint") or comp.get("package") or comp.get("封装"))
    out: Dict[str, Any] = {
        "designator": designator,
        "componentId": _clean(comp.get("componentId") or comp.get("primitiveId") or comp.get("id") or comp.get("component_id")),
        "value": value,
        "footprint": footprint,
        "addIntoBom": comp.get("addIntoBom") if isinstance(comp.get("addIntoBom"), bool) else None,
        "mpn": _clean(comp.get("mpn") or other.get("MPN") or other.get("制造商料号") or other.get("Manufacturer Part")),
        "supplier_pn": _clean(comp.get("supplier_pn") or comp.get("supplierPn") or other.get("供应商料号") or other.get("Supplier Part")),
        "manufacturer": _clean(comp.get("manufacturer") or other.get("制造商") or other.get("Manufacturer")),
        "raw": dict(comp.get("raw") or {}),
    }
    if kind == "sch":
        out["page"] = _clean(comp.get("page") or page)
        out["sheetId"] = _clean(comp.get("sheetId") or comp.get("sheet_id") or sheet_id)
        out["pageUuid"] = _clean(comp.get("pageUuid") or doc_id)
    else:
        out["board"] = _clean(comp.get("board") or board)
        out["docName"] = _clean(comp.get("docName") or page)
        out["docUuid"] = _clean(comp.get("docUuid") or doc_id)
        out["layer"] = _layer_label(comp.get("layer"))
        for key in ("x", "y", "rotation"):
            val = comp.get(key)
            if isinstance(val, (int, float)):
                out[key] = float(val)
            elif _clean(val) != "":
                try:
                    out[key] = float(_clean(val))
                except ValueError:
                    out[key] = None
    return out


def normalize_snapshot(raw: Any, *, source: str = "") -> Dict[str, Any]:
    """归一工程快照，兼容 EDA 页面采集结构、CLI 导出结构和平铺 components 列表。

    输出结构：
    ``{schemaVersion, projectId, projectName, variant, revision, generatedAt, source,
       boards: [{boardId, name, pages: [{sheetId, name, uuid, components}],
                  pcb: {docId, name, uuid, unit, components}}], digest}``
    ``pcb.unit`` 为快照声明的 PCB 坐标单位（mm/mil/in），用于 CPL 坐标↔快照坐标校验；
    未声明时为空串，不做默认猜测。
    """
    data: Dict[str, Any] = {}
    if isinstance(raw, list):
        data = {"components": raw}
    elif isinstance(raw, dict):
        data = raw
    else:
        raise ValueError("工程快照应为 JSON 对象或数组")

    project_name = _clean(data.get("projectName") or data.get("project_name") or data.get("name"))
    project_id = _clean(data.get("projectId") or data.get("project_id") or data.get("uuid"))
    variant = _clean(data.get("variant") or data.get("assemblyVariant") or "STANDARD") or "STANDARD"
    revision = _clean(data.get("revision") or data.get("manufacturingRevision") or data.get("version"))
    boards_out: List[Dict[str, Any]] = []

    raw_boards = data.get("boards")
    if isinstance(raw_boards, list) and raw_boards:
        for b_idx, board in enumerate(raw_boards):
            if not isinstance(board, dict):
                continue
            board_name = _clean(board.get("name") or board.get("board") or f"BOARD-{b_idx + 1}")
            board_id = _clean(board.get("boardId") or board.get("id") or board.get("board_id")
                              or f"BOARD-{b_idx + 1:02d}")
            pages_out: List[Dict[str, Any]] = []
            raw_pages = board.get("pages") or board.get("schematic", {}).get("page") \
                if isinstance(board.get("schematic"), dict) else board.get("pages")
            for p_idx, page in enumerate(raw_pages or []):
                if isinstance(page, str):
                    page = {"name": page}
                if not isinstance(page, dict):
                    continue
                page_name = _clean(page.get("name") or page.get("title") or f"PAGE-{p_idx + 1}")
                page_uuid = _clean(page.get("uuid") or page.get("id") or "")
                sheet_id = _clean(page.get("sheetId") or page.get("sheet_id") or page_uuid
                                  or f"SHEET-{len(pages_out) + 1:02d}")
                comps = []
                for comp in page.get("components") or page.get("primitives") or []:
                    norm = _normalize_component(comp, kind="sch", board=board_name, page=page_name,
                                                sheet_id=sheet_id, doc_id=page_uuid)
                    if norm:
                        comps.append(norm)
                pages_out.append({"sheetId": sheet_id, "name": page_name, "uuid": page_uuid,
                                  "components": comps})
            pcb_raw = board.get("pcb") if isinstance(board.get("pcb"), dict) else {}
            # 快照 PCB 坐标单位声明（mm/mil/in）与坐标基准语义；未声明为空串/空字段，比对时判 UNVERIFIED
            pcb_coordinate = _canonical_coordinate(
                pcb_raw.get("coordinate"),
                pcb_raw.get("unit") or pcb_raw.get("pcbUnit") or pcb_raw.get("coordUnit") or board.get("pcbUnit"),
            )
            pcb_comps = []
            for comp in pcb_raw.get("components") or board.get("pcbComponents") or []:
                norm = _normalize_component(comp, kind="pcb", board=board_name,
                                            page=_clean(pcb_raw.get("name") or "PCB"),
                                            doc_id=_clean(pcb_raw.get("uuid") or ""))
                if norm:
                    pcb_comps.append(norm)
            boards_out.append({
                "boardId": board_id,
                "name": board_name,
                "pages": pages_out,
                "pcb": {
                    "docId": _clean(pcb_raw.get("docId") or pcb_raw.get("uuid") or ""),
                    "name": _clean(pcb_raw.get("name") or board.get("pcbName") or "PCB"),
                    "uuid": _clean(pcb_raw.get("uuid") or ""),
                    "unit": pcb_coordinate.get("unit", ""),
                    "coordinate": pcb_coordinate,
                    "components": pcb_comps,
                },
            })

    # 平铺 components 列表：按 kind + board/page 归组（页面采集失败时可走这条兜底）
    flat = data.get("components") if isinstance(data.get("components"), list) else []
    if flat:
        board_map: Dict[str, Dict[str, Any]] = {}

        def ensure_board(name: str) -> Dict[str, Any]:
            name = _clean(name) or project_name or "默认板"
            if name not in board_map:
                idx = len(board_map) + 1
                board_map[name] = {
                    "boardId": f"BOARD-{idx:02d}", "name": name, "pages": [],
                    "pcb": {"docId": f"PCB-{idx:02d}", "name": f"{name} PCB", "uuid": "", "unit": "",
                            "coordinate": _empty_coordinate(), "components": []},
                }
            return board_map[name]

        for comp in flat:
            if not isinstance(comp, dict):
                continue
            kind = "pcb" if _clean(comp.get("kind") or comp.get("source")).lower() in {"pcb", "board"} else "sch"
            board = ensure_board(_clean(comp.get("board") or comp.get("boardName")))
            if kind == "pcb":
                norm = _normalize_component(comp, kind="pcb", board=board["name"],
                                            page=_clean(comp.get("docName") or board["pcb"]["name"]),
                                            doc_id=_clean(comp.get("docUuid") or board["pcb"].get("uuid")))
                if norm:
                    board["pcb"]["components"].append(norm)
                    # 平铺结构里若元件自带单位声明，回填到所在板的 pcb.unit
                    unit = _pcb_coord_unit(comp.get("unit") or comp.get("pcbUnit") or comp.get("coordUnit"))
                    if unit and not board["pcb"].get("unit"):
                        board["pcb"]["unit"] = unit
                        board["pcb"]["coordinate"]["unit"] = unit
            else:
                page_name = _clean(comp.get("page") or comp.get("pageName") or "主图页")
                page = next((p for p in board["pages"] if p["name"] == page_name), None)
                if page is None:
                    idx = len(board["pages"]) + 1
                    page = {"sheetId": _clean(comp.get("sheetId") or f"SHEET-{idx:02d}"),
                            "name": page_name, "uuid": _clean(comp.get("pageUuid") or ""),
                            "components": []}
                    board["pages"].append(page)
                norm = _normalize_component(comp, kind="sch", board=board["name"], page=page_name,
                                            sheet_id=page["sheetId"], doc_id=page["uuid"])
                if norm:
                    page["components"].append(norm)
        for board in board_map.values():
            existing = next((b for b in boards_out if b["name"] == board["name"]), None)
            if existing:
                existing["pages"].extend(board["pages"])
                existing["pcb"]["components"].extend(board["pcb"]["components"])
                if not existing["pcb"].get("unit") and board["pcb"].get("unit"):
                    existing["pcb"]["unit"] = board["pcb"]["unit"]
            else:
                boards_out.append(board)

    snapshot = {
        "schemaVersion": INSTANCE_SCHEMA_VERSION,
        "projectId": project_id,
        "projectName": project_name,
        "variant": variant,
        "revision": revision,
        "generatedAt": _clean(data.get("generatedAt")) or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": _clean(data.get("source") or source),
        # 输入快照版本与 EDA 版本如实保留，便于识别历史缺基准快照；缺失不猜测。
        # 真实 EDA 页面/CLI 导出的原始字段是 snapshotSchemaVersion，旧接口才叫 schemaVersion；
        # 已归一化的快照自身一定带 inputSchemaVersion。必须优先保留该字段（哪怕为空），
        # 否则二次 normalize 会把归一化结果里的 schemaVersion=2.0 误当“原始输入版本”，
        # 导致同一快照第一次 digest 与第二次不同：CPL 校验绑定的是二次 digest，而预检附带
        # 新鲜原始快照只归一化一次，会被误判为“工程已变化”并清掉刚通过的坐标验证。
        "inputSchemaVersion": _clean(
            data.get("inputSchemaVersion")
            if "inputSchemaVersion" in data
            else (data.get("snapshotSchemaVersion") or data.get("schemaVersion") or "")
        ),
        "edaVersion": _clean(data.get("edaVersion") or data.get("eda_version") or ""),
        "boards": boards_out,
    }
    snapshot["digest"] = snapshot_digest(snapshot)
    return snapshot


def _snapshot_flatten(snapshot: Optional[Dict[str, Any]]) -> Tuple[Dict[Tuple[str, str, str], Dict[str, Any]], Dict[str, Any]]:
    """把快照摊平成 {(kind, board, designator): component} 及文档名映射。"""
    flat: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    meta: Dict[str, Any] = {"boards": [], "pages": []}
    if not snapshot:
        return flat, meta
    for board in snapshot.get("boards") or []:
        board_name = _clean(board.get("name"))
        meta["boards"].append({
            "boardId": _clean(board.get("boardId")), "name": board_name,
            "pages": [], "pcb": _clean((board.get("pcb") or {}).get("name")),
        })
        for page in board.get("pages") or []:
            page_name = _clean(page.get("name"))
            meta["pages"].append({"board": board_name, "name": page_name,
                                   "sheetId": _clean(page.get("sheetId")),
                                   "uuid": _clean(page.get("uuid"))})
            for comp in page.get("components") or []:
                key = ("sch", board_name, norm_designator(comp.get("designator")))
                if key[2]:
                    flat[key] = dict(comp, kind="sch", board=board_name,
                                     page=page_name, sheetId=_clean(page.get("sheetId")))
        pcb = board.get("pcb") or {}
        for comp in pcb.get("components") or []:
            key = ("pcb", board_name, norm_designator(comp.get("designator")))
            if key[2]:
                flat[key] = dict(comp, kind="pcb", board=board_name,
                                 page=_clean(pcb.get("name")), docId=_clean(pcb.get("docId")))
    return flat, meta


def snapshot_digest(snapshot: Any) -> str:
    if not isinstance(snapshot, dict):
        return ""
    payload = {k: v for k, v in snapshot.items() if k not in {"digest", "generatedAt"}}
    return hashlib.sha256(
        __import__("json").dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:16]


def compare_snapshots(previous: Optional[Dict[str, Any]], current: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """比较两次工程快照，返回变化位号与逐字段变化。"""
    prev_flat, prev_meta = _snapshot_flatten(previous)
    curr_flat, curr_meta = _snapshot_flatten(current)
    changes: List[Dict[str, Any]] = []
    comparison_fields = ("value", "footprint", "mpn", "supplier_pn", "manufacturer", "layer", "x", "y", "rotation")
    added_refs: set = set()
    removed_refs: set = set()
    changed_refs: set = set()
    for key in sorted(set(prev_flat) | set(curr_flat), key=lambda x: (x[1], x[2], x[0])):
        kind, board, ref = key
        before = prev_flat.get(key)
        after = curr_flat.get(key)
        if before is None and after is not None:
            added_refs.add(ref)
            changes.append({"kind": kind, "board": board, "designator": ref, "status": "added",
                            "fields": {k: {"before": None, "after": after.get(k)} for k in comparison_fields}})
            continue
        if before is not None and after is None:
            removed_refs.add(ref)
            changes.append({"kind": kind, "board": board, "designator": ref, "status": "removed",
                            "fields": {k: {"before": before.get(k), "after": None} for k in comparison_fields}})
            continue
        fields: Dict[str, Dict[str, Any]] = {}
        for field in comparison_fields:
            b, a = _clean(before.get(field)), _clean(after.get(field))
            if b != a:
                fields[field] = {"before": before.get(field), "after": after.get(field)}
        if fields:
            changed_refs.add(ref)
            changes.append({"kind": kind, "board": board, "designator": ref, "status": "changed",
                            "fields": fields})
    # 同一个位号在原理图与 PCB 都变化时合并成一条给用户看
    merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for ch in changes:
        mkey = (ch["board"], ch["designator"])
        if mkey not in merged:
            merged[mkey] = {"board": ch["board"], "designator": ch["designator"],
                            "statuses": [ch["status"]], "kinds": [ch["kind"]],
                            "fields": dict(ch["fields"])}
        else:
            row = merged[mkey]
            if ch["status"] not in row["statuses"]:
                row["statuses"].append(ch["status"])
            if ch["kind"] not in row["kinds"]:
                row["kinds"].append(ch["kind"])
            for field, delta in ch["fields"].items():
                row["fields"].setdefault(field, delta)
    merged_list = list(merged.values())
    affected = sorted({ch["designator"] for ch in changes})
    return {
        "changed": bool(changes),
        "changes": merged_list,
        "details": changes,
        "affectedDesignators": affected,
        "addedDesignators": sorted(added_refs),
        "removedDesignators": sorted(removed_refs),
        "modifiedDesignators": sorted(changed_refs),
        "summary": {
            "changeCount": len(merged_list),
            "detailCount": len(changes),
            "addedCount": len(added_refs),
            "removedCount": len(removed_refs),
            "modifiedCount": len(changed_refs),
        },
        "previousDigest": previous.get("digest", "") if isinstance(previous, dict) else "",
        "currentDigest": current.get("digest", "") if isinstance(current, dict) else "",
        "projectName": _clean((current or {}).get("projectName") or (previous or {}).get("projectName")),
        "boards": curr_meta.get("boards") if curr_meta.get("boards") else prev_meta.get("boards") or [],
    }


def _item_row_id(item: Any, index: int) -> str:
    row_number = _obj_get(item, "row_number", "row", default=0)
    try:
        num = int(row_number or 0)
    except (TypeError, ValueError):
        num = 0
    return f"ROW-{num:03d}" if num else f"ROW-{index:03d}"


def _item_get(item: Any, name: str, default: Any = "") -> Any:
    return _obj_get(item, name, default=default)


def build_instance_index(items: Sequence[Any], snapshot: Any = None, *,
                         cpl_rows: Optional[Sequence[Any]] = None,
                         project_id: str = "", variant: str = "") -> Dict[str, Any]:
    """建立统一工程元器件实例索引。

    ``snapshot`` 可以是未归一的工程快照；``items`` 是 BomItem 或兼容对象。
    BOM 一行多个位号会拆成多个实例引用，保留原始 ``bom.rowId``。
    """
    norm_snapshot = normalize_snapshot(snapshot) if snapshot else {
        "schemaVersion": INSTANCE_SCHEMA_VERSION, "projectId": project_id, "projectName": "",
        "variant": variant or "STANDARD", "revision": "", "generatedAt": "", "source": "",
        "boards": [], "digest": "",
    }
    if project_id and not norm_snapshot.get("projectId"):
        norm_snapshot["projectId"] = project_id
    if variant:
        norm_snapshot["variant"] = variant
    flat, meta = _snapshot_flatten(norm_snapshot)

    instances: Dict[str, Dict[str, Any]] = {}
    key_to_id: Dict[Tuple[str, str], str] = {}

    def ensure_instance(board_name: str = "", designator: str = "") -> Dict[str, Any]:
        board_key = board_name or ""
        key = (board_key, norm_designator(designator))
        if key in key_to_id:
            return instances[key_to_id[key]]
        return None  # 占位，实际创建在下方统一排序后分配 ID

    # 先收集全部实例种子，保证 INST 编号稳定（按板、位号排序）
    seeds: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for (kind, board, ref), comp in flat.items():
        key = (board, ref)
        inst = seeds.setdefault(key, {
            "board": board, "designator": ref,
            "schematicCandidates": [], "pcbCandidates": [],
        })
        if kind == "sch":
            inst["schematicCandidates"].append({
                "sheetId": _clean(comp.get("sheetId")),
                "page": _clean(comp.get("page")),
                "pageUuid": _clean(comp.get("pageUuid")),
                "componentId": _clean(comp.get("componentId")),
                "value": _clean(comp.get("value")),
                "footprint": _clean(comp.get("footprint")),
                "mpn": _clean(comp.get("mpn")),
                "supplier_pn": _clean(comp.get("supplier_pn")),
                "manufacturer": _clean(comp.get("manufacturer")),
                "addIntoBom": comp.get("addIntoBom"),
            })
        else:
            inst["pcbCandidates"].append({
                "componentId": _clean(comp.get("componentId")),
                "docId": _clean(comp.get("docId")),
                "docName": _clean(comp.get("docName") or comp.get("page")),
                "footprint": _clean(comp.get("footprint")),
                "layer": _clean(comp.get("layer")),
                "x": comp.get("x"), "y": comp.get("y"), "rotation": comp.get("rotation"),
                "mpn": _clean(comp.get("mpn")),
                "supplier_pn": _clean(comp.get("supplier_pn")),
                "manufacturer": _clean(comp.get("manufacturer")),
                "addIntoBom": comp.get("addIntoBom"),
            })

    # BOM 位号集合（未在快照里的也建实例，便于定位时报告“只存在于 BOM”）
    bom_entries: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    seen_bom_refs: set = set()
    for index, item in enumerate(items or []):
        row_id = _item_row_id(item, index + 1)
        refs_raw = _item_get(item, "designators", default=[])
        if isinstance(refs_raw, str):
            refs = [x.strip() for x in re.split(r"[,，;；\s]+", refs_raw) if x.strip()]
        else:
            refs = list(refs_raw or [])
        for raw_ref in refs:
            ref = norm_designator(raw_ref)
            if not ref:
                continue
            seen_bom_refs.add(ref)
            matches = [k for k in seeds if k[1] == ref]
            if not matches:
                seeds[("", ref)] = {
                    "board": "", "designator": ref,
                    "schematicCandidates": [], "pcbCandidates": [],
                }
                matches = [("", ref)]
            for mkey in matches:
                raw_map = _item_get(item, "raw", default={}) or {}
                raw_value = _clean(_item_get(item, "value"))
                comment_value = _clean(_item_get(item, "comment"))
                # P1-01：EDA 导出的 BOM 可能显式有 Value 列但为空，此时 Comment 是料号/MPN/占位符，
                # 不能当作器件参数值去和原理图 Value 比较；记录来源供一致性规则区分。
                has_value_header = isinstance(raw_map, dict) and any(
                    str(k).strip().lower() in {"value", "值"} for k in raw_map.keys()
                )
                explicit_blank = bool(has_value_header and not raw_value and comment_value)
                bom_entries.append((mkey, {
                    "rowId": row_id,
                    "rowNumber": _obj_get(item, "row_number", "row", default=index + 1),
                    "value": raw_value or comment_value,
                    "valueRaw": raw_value,
                    "valueSource": "value" if raw_value else ("comment" if comment_value else ""),
                    "valueExplicitBlank": explicit_blank,
                    "comment": comment_value,
                    "footprint": _clean(_item_get(item, "footprint")),
                    "mpn": _clean(_item_get(item, "mpn")),
                    "manufacturer": _clean(_item_get(item, "manufacturer")),
                    "supplier_pn": _clean(_item_get(item, "supplier_pn")),
                    "quantity": _item_get(item, "quantity", default=None),
                    "category": _clean(_item_get(item, "category")),
                    "assembly_status": _clean(_item_get(item, "assembly_status")),
                    "raw": _item_get(item, "raw", default={}) or {},
                    "designators": refs,
                }))

    # 按 (板, 位号) 排序后生成稳定实例 ID
    ordered_keys = sorted(seeds.keys(), key=lambda k: (k[0] or "", k[1] or ""))
    by_designator: Dict[str, List[str]] = {}
    by_bom_row: Dict[str, List[str]] = {}
    for idx, key in enumerate(ordered_keys, start=1):
        inst_id = f"INST-{idx:06d}"
        key_to_id[key] = inst_id
        seed = seeds[key]
        board_name, ref = key
        sch_cands = seed["schematicCandidates"]
        pcb_cands = seed["pcbCandidates"]
        first_sch = sch_cands[0] if sch_cands else None
        first_pcb = pcb_cands[0] if pcb_cands else None
        inst = {
            "instanceId": inst_id,
            "projectId": norm_snapshot.get("projectId") or project_id or "",
            "boardId": next((b["boardId"] for b in (norm_snapshot.get("boards") or [])
                             if _clean(b.get("name")) == board_name), ""),
            "board": board_name,
            "variant": norm_snapshot.get("variant") or variant or "STANDARD",
            "designator": ref,
            "schematic": ({
                "sheetId": first_sch.get("sheetId", ""),
                "sheetName": first_sch.get("page", ""),
                "componentId": first_sch.get("componentId", ""),
                "value": first_sch.get("value", ""),
                "footprint": first_sch.get("footprint", ""),
                "mpn": first_sch.get("mpn", ""),
                "supplier_pn": first_sch.get("supplier_pn", ""),
                "manufacturer": first_sch.get("manufacturer", ""),
                "addIntoBom": first_sch.get("addIntoBom"),
            } if first_sch else None),
            "schematicCandidates": sch_cands,
            "pcb": ({
                "docId": first_pcb.get("docId", ""),
                "docName": first_pcb.get("docName", ""),
                "componentId": first_pcb.get("componentId", ""),
                "footprint": first_pcb.get("footprint", ""),
                "layer": first_pcb.get("layer", ""),
                "x": first_pcb.get("x"), "y": first_pcb.get("y"),
                "rotation": first_pcb.get("rotation"),
                "mpn": first_pcb.get("mpn", ""),
                "supplier_pn": first_pcb.get("supplier_pn", ""),
                "manufacturer": first_pcb.get("manufacturer", ""),
                "addIntoBom": first_pcb.get("addIntoBom"),
            } if first_pcb else None),
            "pcbCandidates": pcb_cands,
            "bom": None,
            "bomCandidates": [],
            "cpl": None,
            "supplier": {"supplier_pn": "", "mpn": "", "manufacturer": ""},
            "role": ROLE_UNKNOWN,
            "assembly": ASSEMBLY_UNKNOWN,
            "issues": [],
            "flags": [],
        }
        if len(sch_cands) > 1:
            inst["flags"].append("multiple_schematic_candidates")
        if len(pcb_cands) > 1:
            inst["flags"].append("multiple_pcb_candidates")
        instances[inst_id] = inst
        by_designator.setdefault(ref, []).append(inst_id)

    # 回填 BOM 与 CPL
    for key, bom_ref in bom_entries:
        inst_id = key_to_id.get(key)
        if not inst_id:
            continue
        inst = instances[inst_id]
        inst["bomCandidates"].append(bom_ref)
        if inst["bom"] is None:
            inst["bom"] = dict(bom_ref)
        else:
            # 同一实例关联到多行 BOM：保留第一行并标记，后续由一致性检查报重复
            if "multiple_bom_rows" not in inst["flags"]:
                inst["flags"].append("multiple_bom_rows")
        by_bom_row.setdefault(bom_ref["rowId"], [])
        if inst_id not in by_bom_row[bom_ref["rowId"]]:
            by_bom_row[bom_ref["rowId"]].append(inst_id)
        inst["supplier"] = {
            "supplier_pn": bom_ref.get("supplier_pn") or inst["supplier"].get("supplier_pn", ""),
            "mpn": bom_ref.get("mpn") or inst["supplier"].get("mpn", ""),
            "manufacturer": bom_ref.get("manufacturer") or inst["supplier"].get("manufacturer", ""),
        }

    # CPL 行（可选）：按位号挂到实例上；同一 CPL 行只挂一次
    cpl_by_designator: Dict[str, List[Any]] = {}
    for idx, row in enumerate(cpl_rows or [], start=1):
        ref = norm_designator(_obj_get(row, "designator", "ref", default=""))
        if not ref:
            continue
        cpl_by_designator.setdefault(ref, []).append((row, idx))
    for ref, rows in cpl_by_designator.items():
        for iid in by_designator.get(ref, []):
            inst = instances[iid]
            row, row_idx = rows[0]
            inst["cpl"] = {
                "rowId": f"CPL-{getattr(row, 'source_row', 0) or row_idx:03d}",
                "x": getattr(row, "x", None), "y": getattr(row, "y", None),
                "layer": _clean(getattr(row, "layer", "")),
                "rotation": getattr(row, "rotation", None),
                "package": _clean(getattr(row, "package", "")),
                "count": len(rows),
            }

    # 角色/装配方式/问题挂接
    ambiguous_refs = sorted({ref for ref, ids in by_designator.items() if len(ids) > 1})
    for inst in instances.values():
        bom = inst.get("bom") or {}
        sch = inst.get("schematic") or {}
        pcb = inst.get("pcb") or {}
        add_bom = None
        if inst.get("schematicCandidates"):
            add_bom = inst["schematicCandidates"][0].get("addIntoBom")
        if add_bom is None and inst.get("pcbCandidates"):
            add_bom = inst["pcbCandidates"][0].get("addIntoBom")
        role = infer_role(
            inst["designator"], bom.get("category", ""),
            bom.get("footprint") or pcb.get("footprint") or sch.get("footprint") or "",
            bom.get("comment", ""), bom.get("value", ""), add_bom,
        )
        inst["role"] = role
        raw_dict = bom.get("raw") if isinstance(bom.get("raw"), dict) else {}
        raw_text = " ".join(str(v) for v in raw_dict.values() if isinstance(v, (str, int, float)))
        inst["assembly"] = infer_assembly(
            role=role, assembly_status=bom.get("assembly_status", ""),
            quantity=bom.get("quantity"), footprint=bom.get("footprint") or pcb.get("footprint") or "",
            category=bom.get("category", ""), comment=bom.get("comment", ""),
            value=bom.get("value", ""), raw_text=raw_text,
        )
        if len(inst["schematicCandidates"]) > 1 or len(inst["pcbCandidates"]) > 1 \
                or len(by_designator.get(inst["designator"], [])) > 1:
            if "component_identity_ambiguous" not in inst["flags"]:
                inst["flags"].append("component_identity_ambiguous")
        if not inst.get("bom") and (inst.get("schematic") or inst.get("pcb")):
            inst["flags"].append("not_in_bom")
        if inst.get("bom") and not inst.get("schematic") and snapshot and (norm_snapshot.get("boards")):
            inst["flags"].append("not_in_schematic")

    summary = {
        "instanceCount": len(instances),
        "bomRowCount": len({b["rowId"] for _, b in bom_entries}),
        "mappedBomRowCount": len([rid for rid, ids in by_bom_row.items() if ids]),
        "boardCount": len(norm_snapshot.get("boards") or []),
        "schematicComponentCount": sum(len(x["schematicCandidates"]) for x in instances.values()),
        "pcbComponentCount": sum(len(x["pcbCandidates"]) for x in instances.values()),
        "ambiguousDesignators": ambiguous_refs,
        "bomOnlyDesignators": sorted({r for r in seen_bom_refs
                                       if not any(instances[i].get("schematic") or instances[i].get("pcb")
                                                  for i in by_designator.get(r, []))}),
        "projectOnlyDesignators": sorted({x["designator"] for x in instances.values()
                                          if "not_in_bom" in x["flags"]}),
        "roleCounts": {},
        "assemblyCounts": {},
    }
    for inst in instances.values():
        summary["roleCounts"][inst["role"]] = summary["roleCounts"].get(inst["role"], 0) + 1
        summary["assemblyCounts"][inst["assembly"]] = summary["assemblyCounts"].get(inst["assembly"], 0) + 1
    return {
        "schemaVersion": INSTANCE_SCHEMA_VERSION,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "projectId": norm_snapshot.get("projectId") or project_id or "",
        "projectName": norm_snapshot.get("projectName") or "",
        "variant": norm_snapshot.get("variant") or variant or "STANDARD",
        "revision": norm_snapshot.get("revision") or "",
        "snapshotDigest": norm_snapshot.get("digest") or "",
        "snapshot": norm_snapshot,
        "instances": list(instances.values()),
        "byDesignator": by_designator,
        "byBomRow": by_bom_row,
        "summary": summary,
    }


def index_projection(index: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """给前端/接口返回精简索引：不把每个候选的完整 raw 全塞进页面。"""
    if not index:
        return {}
    return {
        "projectName": index.get("projectName") or "",
        "projectId": index.get("projectId") or "",
        "variant": index.get("variant") or "STANDARD",
        "revision": index.get("revision") or "",
        "snapshotDigest": index.get("snapshotDigest") or "",
        "summary": index.get("summary") or {},
        "instances": [{
            "instanceId": x.get("instanceId"), "board": x.get("board"),
            "designator": x.get("designator"), "role": x.get("role"),
            "assembly": x.get("assembly"),
            "schematic": x.get("schematic"), "pcb": x.get("pcb"),
            "bom": ({k: v for k, v in (x.get("bom") or {}).items() if k != "raw"} if x.get("bom") else None),
            "cpl": x.get("cpl"), "supplier": x.get("supplier"), "flags": x.get("flags") or [],
        } for x in index.get("instances") or []],
    }


def _bool_field(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return _clean(value).lower()


def _instance_signature(inst: Dict[str, Any]) -> Dict[str, Any]:
    bom = inst.get("bom") or {}
    sch = inst.get("schematic") or {}
    pcb = inst.get("pcb") or {}
    return {
        "schematic.value": _clean(sch.get("value")),
        "schematic.footprint": _clean(sch.get("footprint")),
        "schematic.mpn": _clean(sch.get("mpn")),
        "schematic.supplier_pn": _clean(sch.get("supplier_pn")),
        "schematic.manufacturer": _clean(sch.get("manufacturer")),
        "schematic.addIntoBom": _bool_field(sch.get("addIntoBom")),
        "pcb.footprint": _clean(pcb.get("footprint")),
        "pcb.layer": _clean(pcb.get("layer")),
        "pcb.x": _clean(pcb.get("x")),
        "pcb.y": _clean(pcb.get("y")),
        "pcb.rotation": _clean(pcb.get("rotation")),
        "pcb.mpn": _clean(pcb.get("mpn")),
        "pcb.supplier_pn": _clean(pcb.get("supplier_pn")),
        "pcb.manufacturer": _clean(pcb.get("manufacturer")),
        "pcb.addIntoBom": _bool_field(pcb.get("addIntoBom")),
        "bom.value": _clean(bom.get("value")),
        "bom.footprint": _clean(bom.get("footprint")),
        "bom.mpn": _clean(bom.get("mpn")),
        "bom.supplier_pn": _clean(bom.get("supplier_pn")),
        "bom.quantity": _clean(bom.get("quantity")),
        "bom.assembly_status": _clean(bom.get("assembly_status")),
    }


# 仅 PCB 放置位置/角度/层别变化不影响 BOM 物料口径，其余字段变化必须刷新 BOM。
_PCB_ONLY_CHANGE_FIELDS = {"pcb.layer", "pcb.x", "pcb.y", "pcb.rotation"}


def detect_changes(previous_index: Optional[Dict[str, Any]],
                   current_index: Dict[str, Any]) -> Dict[str, Any]:
    """比较前后两次实例索引，找出新增/删除/变更的实例及字段，并区分是否影响 BOM。"""
    prev = {(x.get("board", ""), x.get("designator", "")): x
            for x in ((previous_index or {}).get("instances") or [])}
    curr = {(x.get("board", ""), x.get("designator", "")): x
            for x in (current_index.get("instances") or [])}
    prev_variant = _clean((previous_index or {}).get("variant"))
    curr_variant = _clean(current_index.get("variant"))
    prev_revision = _clean((previous_index or {}).get("revision"))
    curr_revision = _clean(current_index.get("revision"))
    variant_changed = bool(prev_variant and curr_variant and prev_variant != curr_variant)
    revision_changed = bool(prev_revision and curr_revision and prev_revision != curr_revision)
    changes: List[Dict[str, Any]] = []
    added_refs: set = set()
    removed_refs: set = set()
    modified_refs: set = set()
    for key in sorted(set(prev) | set(curr), key=lambda k: (k[0] or "", k[1] or "")):
        before, after = prev.get(key), curr.get(key)
        if before is None and after is not None:
            added_refs.add(key[1])
            changes.append({"board": key[0], "designator": key[1], "status": "added",
                            "fields": {k: {"before": None, "after": v}
                                       for k, v in _instance_signature(after).items() if v not in ("", "None")}})
            continue
        if before is not None and after is None:
            removed_refs.add(key[1])
            changes.append({"board": key[0], "designator": key[1], "status": "removed",
                            "fields": {k: {"before": v, "after": None}
                                       for k, v in _instance_signature(before).items() if v not in ("", "None")}})
            continue
        sb, sa = _instance_signature(before), _instance_signature(after)
        fields = {f: {"before": sb[f], "after": sa[f]} for f in sb if sb[f] != sa[f]}
        if fields:
            modified_refs.add(key[1])
            changes.append({"board": key[0], "designator": key[1], "status": "changed",
                            "fields": fields})
    affected = sorted(added_refs | removed_refs | modified_refs)
    instance_affects_bom = any(
        ch.get("status") in {"added", "removed"}
        or any(field not in _PCB_ONLY_CHANGE_FIELDS for field in (ch.get("fields") or {}))
        for ch in changes
    )
    affects_bom = bool(instance_affects_bom or variant_changed or revision_changed)
    affected_rows: List[str] = []
    by_designator = current_index.get("byDesignator") or {}
    for ref in affected:
        for iid in by_designator.get(ref, []):
            inst = next((x for x in current_index.get("instances") or []
                         if x.get("instanceId") == iid), None)
            rid = ((inst or {}).get("bom") or {}).get("rowId")
            if rid and rid not in affected_rows:
                affected_rows.append(rid)
    # 被删除的位号在旧索引里找 BOM 行
    for ref in removed_refs:
        for inst in (previous_index or {}).get("instances") or []:
            if inst.get("designator") == ref:
                rid = ((inst.get("bom") or {}).get("rowId"))
                if rid and rid not in affected_rows:
                    affected_rows.append(rid)
    return {
        "changed": bool(changes) or variant_changed or revision_changed,
        "changes": changes,
        "affectsBom": affects_bom,
        "bomAffecting": affects_bom,
        "variantChanged": variant_changed,
        "revisionChanged": revision_changed,
        "affectedDesignators": affected,
        "affectedRows": sorted(affected_rows),
        "addedDesignators": sorted(added_refs),
        "removedDesignators": sorted(removed_refs),
        "modifiedDesignators": sorted(modified_refs),
        "summary": {
            "changeCount": len(changes),
            "addedCount": len(added_refs),
            "removedCount": len(removed_refs),
            "modifiedCount": len(modified_refs),
            "affectedDesignatorCount": len(affected),
        },
        "previousSnapshotDigest": (previous_index or {}).get("snapshotDigest") or "",
        "currentSnapshotDigest": current_index.get("snapshotDigest") or "",
    }


def issue_to_dict(issue: Any) -> Dict[str, Any]:
    if isinstance(issue, dict):
        return {
            "level": _clean(issue.get("level")), "rule": _clean(issue.get("rule")),
            "designators": list(issue.get("designators") or []),
            "message": _clean(issue.get("message")),
            "suggestion": _clean(issue.get("suggestion")),
            "row": int(issue.get("row") or issue.get("row_number") or 0),
            "findingId": _clean(issue.get("findingId") or issue.get("finding_id")),
        }
    return {
        "level": _clean(getattr(issue, "level", "")),
        "rule": _clean(getattr(issue, "rule", "")),
        "designators": list(getattr(issue, "designators", []) or []),
        "message": _clean(getattr(issue, "message", "")),
        "suggestion": _clean(getattr(issue, "suggestion", "")),
        "row": int(getattr(issue, "row_number", 0) or 0),
        "findingId": _clean(getattr(issue, "finding_id", "")),
    }


def finding_id_for(issue: Any) -> str:
    d = issue_to_dict(issue)
    if d["findingId"]:
        return d["findingId"]
    raw = "|".join([
        d["rule"],
        ",".join(sorted(str(x).strip().upper() for x in d["designators"])),
        str(d["row"] or 0), d["message"],
    ])
    return "F-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8].upper()


def issue_signature(issue: Any) -> Tuple[str, Tuple[str, ...], int, str]:
    d = issue_to_dict(issue)
    return (d["rule"], tuple(sorted(str(x).strip().upper() for x in d["designators"])),
            d["row"], d["message"])


def compute_issue_statuses(previous_issues: Iterable[Any], current_issues: Iterable[Any],
                           change_report: Optional[Dict[str, Any]] = None,
                           waived: Optional[Dict[str, Any]] = None,
                           stale: bool = False,
                           waiver_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """计算问题生命周期状态，并保留旧问题（Resolved/Removed）的记录。

    v0.6.7 复核修复：豁免是否有效统一复用 preflight.normalize_waivers 的状态/
    批准人/范围校验，不再只看“有说明+有批准人”。
    """
    prev_list = [issue_to_dict(x) for x in previous_issues or []]
    curr_list = [issue_to_dict(x) for x in current_issues or []]
    prev_by_id = {finding_id_for(x): x for x in prev_list}
    curr_by_id = {finding_id_for(x): x for x in curr_list}
    changed_refs = {norm_designator(x) for x in
                    ((change_report or {}).get("affectedDesignators") or [])}
    removed_refs = {norm_designator(x) for x in
                    ((change_report or {}).get("removedDesignators") or [])}
    waived = waived if isinstance(waived, dict) else {}
    norm_waived: Dict[str, Dict[str, Any]] = {}
    if waived:
        try:
            from .preflight import normalize_waivers
            norm_waived = normalize_waivers(waived, context=waiver_context) or {}
        except Exception:
            norm_waived = {}
    statuses: Dict[str, Dict[str, Any]] = {}

    def refs_of(d: Dict[str, Any]) -> set:
        return {norm_designator(x) for x in d.get("designators") or [] if _clean(x)}

    def _waiver_note(fid: str) -> Tuple[bool, str, bool]:
        w = norm_waived.get(fid)
        if not w:
            return False, "", False
        raw_note = _clean(w.get("note")) or "已标记豁免"
        valid = bool(w.get("valid"))
        if valid:
            return True, raw_note, True
        reasons = "；".join(str(x) for x in (w.get("invalidReasons") or []) if str(x))
        note = raw_note + "（仅人工标记，非正式豁免" + (f"：{reasons}" if reasons else "") + "）"
        return True, note, False

    # 同一规则+位号但文案变化的，视为 Changed（如 BOM 参数改后提示从 10k 变 100k）
    curr_by_rule_ref: Dict[Tuple[str, Tuple[str, ...]], Dict[str, Any]] = {
        (d["rule"], tuple(sorted(d["designators"]))): d for d in curr_list
    }
    for fid, d in curr_by_id.items():
        has_w, w_note, waiver_valid = _waiver_note(fid)
        if has_w:
            status = "Waived"
            note = w_note
        else:
            prev = prev_by_id.get(fid)
            if prev is not None:
                status, note = "Open", "重新核对后问题仍存在"
            elif refs_of(d) & changed_refs:
                status, note = "Changed", "对应器件已变化，问题为重新核对产生"
            else:
                status, note = "Open", "当前问题"
            if stale:
                note = (note + "；工程快照已变化，结果可能过期（Stale）") if note else "工程快照已变化"
        statuses[fid] = {
            "findingId": fid, "status": status, "note": note,
            "rule": d["rule"], "level": d["level"], "designators": d["designators"],
            "message": d["message"], "row": d["row"],
            "waiverValid": waiver_valid if has_w else None,
        }

    for fid, d in prev_by_id.items():
        if fid in curr_by_id:
            continue
        has_w, w_note, waiver_valid = _waiver_note(fid)
        if has_w:
            status = "Waived"
            note = w_note
        else:
            refs = refs_of(d)
            if refs & removed_refs:
                status, note = "Removed", "对应器件已从工程/BOM 删除"
            elif (d["rule"], tuple(sorted(d["designators"]))) in curr_by_rule_ref:
                status, note = "Changed", "对应器件已修改，问题描述发生变化"
            else:
                status, note = "Resolved", "重新核对后问题已消失"
            if stale:
                note = (note + "；工程快照已变化，结果可能过期（Stale）") if note else "工程快照已变化"
        statuses[fid] = {
            "findingId": fid, "status": status, "note": note,
            "rule": d["rule"], "level": d["level"], "designators": d["designators"],
            "message": d["message"], "row": d["row"],
            "waiverValid": waiver_valid if has_w else None,
        }

    counts: Dict[str, int] = {}
    for row in statuses.values():
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return {
        "statuses": statuses,
        "counts": counts,
        "stale": bool(stale),
        "currentCount": len(curr_by_id),
        "previousCount": len(prev_by_id),
    }


def _issue_from_dict(d: Dict[str, Any]) -> AuditIssue:
    return AuditIssue(
        level=d.get("level", "Info"), rule=d.get("rule", ""),
        designators=list(d.get("designators") or []), message=d.get("message", ""),
        suggestion=d.get("suggestion", ""), row_number=int(d.get("row") or 0),
    )


def issue_sets_equal(a: Iterable[Any], b: Iterable[Any]) -> bool:
    return sorted(issue_signature(x) for x in a) == sorted(issue_signature(x) for x in b)


def audit_issue_order(issues: Sequence[AuditIssue]) -> List[AuditIssue]:
    return sorted(issues, key=lambda x: (
        {"Error": 0, "Warning": 1, "Info": 2}.get(x.level, 3), x.rule,
        x.row_number or 0, tuple(x.designators), x.message,
    ))


def quick_recheck(items: Sequence[BomItem], previous_issues: Iterable[Any],
                  changed_designators: Iterable[str], *, rule_pack: str = "",
                  provider: Any = None, full_issues: Optional[Sequence[AuditIssue]] = None,
                  verify_full: bool = True) -> Dict[str, Any]:
    """只重算受影响 MATERIAL 行 + 全量重算全局规则。

    - 受影响行：通过位号匹配 BOM 行；该行所有位号的问题都会刷新；
    - 全局规则（位号重复/跳号/同料号冲突等）始终全量重算；
    - ``verify_full=True`` 时同时跑一次全量离线审计做一致性对照；若不一致，
      直接回退为全量结果（``fallbackFull=True``），避免增量结果漏报。
    """
    changed = {norm_designator(x) for x in changed_designators or [] if norm_designator(x)}
    rows_affected: List[int] = []
    affected_items: List[BomItem] = []
    for idx, item in enumerate(items or []):
        refs = {norm_designator(r) for r in (item.designators or [])}
        if refs & changed:
            affected_items.append(item)
            rows_affected.append(int(item.row_number or idx + 1))
    affected_rows_set = set(rows_affected)

    # 受影响行的局部规则
    local_new: List[AuditIssue] = []
    if affected_items:
        local_new = [x for x in audit_items(affected_items, provider=provider, rule_pack=rule_pack)
                     if x.rule not in GLOBAL_RULES]
    # 全局规则：全量重算（不依赖供应链 provider）
    global_new = [x for x in audit_items(items, rule_pack=rule_pack) if x.rule in GLOBAL_RULES]

    # 未受影响行保留旧问题（并去掉旧全局规则）
    # 行号按当前 BOM 重新映射：前面删掉一行时，未改动的位号行号会前移，
    # 若沿用旧行号会与全量审计结果产生假差异。
    current_row_by_ref: Dict[str, int] = {}
    for idx, item in enumerate(items or []):
        row_no = int(item.row_number or idx + 1)
        for ref in item.designators or []:
            current_row_by_ref[norm_designator(ref)] = row_no
    kept_prev: List[AuditIssue] = []
    for raw in previous_issues or []:
        d = issue_to_dict(raw)
        if d["rule"] in GLOBAL_RULES:
            continue
        refs = {norm_designator(r) for r in d["designators"]}
        if refs & changed:
            continue
        if d["row"] and d["row"] in affected_rows_set:
            continue
        mapped_rows = {current_row_by_ref[r] for r in refs if r in current_row_by_ref}
        if mapped_rows and len(mapped_rows) == 1 and refs <= set(current_row_by_ref):
            d["row"] = next(iter(mapped_rows))
        kept_prev.append(_issue_from_dict(d))

    merged = audit_issue_order(kept_prev + local_new + global_new)

    consistent = True
    fallback = False
    full = list(full_issues) if full_issues is not None else None
    if full is None and verify_full:
        full = audit_items(items, provider=provider, rule_pack=rule_pack)
    if full is not None:
        consistent = issue_sets_equal(merged, full)
        if not consistent:
            fallback = True
            merged = audit_issue_order(full)

    prev_ids = {finding_id_for(x) for x in previous_issues or []}
    curr_ids = {finding_id_for(x) for x in merged}
    return {
        "issues": merged,
        "affectedDesignators": sorted(changed),
        "affectedRows": sorted(affected_rows_set),
        "globalRules": sorted(GLOBAL_RULES),
        "consistentWithFull": consistent,
        "fallbackFull": fallback,
        "keptCount": len(kept_prev),
        "recomputedLocalCount": len(local_new),
        "recomputedGlobalCount": len(global_new),
        "newIssueCount": len(curr_ids - prev_ids),
        "resolvedIssueCount": len(prev_ids - curr_ids),
        "issueCount": len(merged),
    }


def summarize_changes_for_ui(report: Optional[Dict[str, Any]]) -> str:
    """给页面/终端生成一句可读摘要。"""
    if not report or not report.get("changed"):
        return "工程快照未变化"
    s = report.get("summary") or {}
    refs = report.get("affectedDesignators") or []
    shown = "、".join(refs[:12]) + ("…" if len(refs) > 12 else "")
    return (f"本次工程修改涉及 {s.get('affectedDesignatorCount', len(refs))} 个位号"
            + (f"（{shown}）" if shown else "")
            + f"：新增 {s.get('addedCount', 0)}、删除 {s.get('removedCount', 0)}、变更 {s.get('modifiedCount', 0)}")