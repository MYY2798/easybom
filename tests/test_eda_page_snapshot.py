"""第五轮 P1-04 第一/二组：真实页面快照生成与 CLI/GUI 快照一致性。

这些测试不再搜索源码字符串，而是从 `render_page()` 产出的真实页面脚本里提取
`collectProjectSnapshot()` 及其依赖函数，在 Node.js 中用与 EDA API 一致的模拟对象
实际执行，然后把结果交给真实的 `normalize_snapshot()` / `compare_cpl_to_pcb()`。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from easybom import server
from easybom.consistency import parse_cpl_bytes
from easybom.cpl import compare_cpl_to_pcb
from easybom.eda_basis import EDA_PCB_COORDINATE_BASIS
from easybom.instances import normalize_snapshot

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="需要 Node.js 执行页面内嵌 JavaScript")


def _extract_function(source: str, name: str) -> str:
    """从脚本中按大括号配对提取 `function NAME(...) {...}`，忽略字符串/注释中的括号。"""
    start = source.find(f"async function {name}(")
    if start >= 0:
        start = source.find("async", start)
    else:
        start = source.find(f"function {name}(")
    if start < 0:
        raise AssertionError(f"页面脚本中缺少函数 {name}")
    i = source.find("{", start)
    depth = 0
    quote = ""
    esc = False
    line_comment = False
    block_comment = False
    while i < len(source):
        ch = source[i]
        nxt = source[i + 1] if i + 1 < len(source) else ""
        if line_comment:
            if ch == "\n":
                line_comment = False
            i += 1
            continue
        if block_comment:
            if ch == "*" and nxt == "/":
                block_comment = False
                i += 2
                continue
            i += 1
            continue
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = ""
            i += 1
            continue
        if ch == "/" and nxt == "/":
            line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            block_comment = True
            i += 2
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start:i + 1]
        i += 1
    raise AssertionError(f"函数 {name} 大括号未闭合")


def _page_snapshot_script() -> str:
    html = server.render_page()
    m = re.search(r"const EDA_SNAPSHOT_BASIS_CONST = .*?;\n", html, re.S)
    if not m:
        raise AssertionError("渲染页面缺少注入的 EDA_SNAPSHOT_BASIS_CONST")
    assert "__EDA_SNAPSHOT_BASIS__" not in html, "页面仍留有未替换的基准占位符"
    parts = [m.group(0)]
    for fn in ("edaRoot", "compDesignator", "compPrimitiveId", "edaOpenAndWait",
               "compGet", "compFootprintText", "snapshotComponent", "collectProjectSnapshot"):
        parts.append(_extract_function(html, fn))
    return "\n".join(parts)


def _eval_with_node(tmp_path: Path, script: str, payload: dict) -> dict:
    js = script + """
const __payload = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8'));
let __currentDoc = null;
global.window = global;
window.parent = window;
window.top = window;
window.eda = {
  sch_ManufactureData: {},
  dmt_Project: { getCurrentProjectInfo: async () => __payload.info },
  dmt_EditorControl: {
    openDocument: async (uuid) => { __currentDoc = uuid; return uuid; },
    activateDocument: async () => {},
    waitForDocumentReady: async () => {},
  },
  sch_PrimitiveComponent: {
    getAll: async () => (__currentDoc && __payload.sch && __payload.sch[__currentDoc]) || [],
  },
  pcb_PrimitiveComponent: {
    getAll: async () => (__currentDoc && __payload.pcb && __payload.pcb[__currentDoc]) || [],
  },
};
(async () => {
  try {
    const snapshot = await collectProjectSnapshot();
    process.stdout.write(JSON.stringify({ ok: true, snapshot }));
  } catch (e) {
    process.stdout.write(JSON.stringify({ ok: false, error: String((e && e.stack) || e) }));
  }
})();
"""
    js_path = tmp_path / "run_collect.js"
    json_path = tmp_path / "payload.json"
    js_path.write_text(js, encoding="utf-8")
    json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([NODE, str(js_path), str(json_path)], capture_output=True, text=True,
                          encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out.get("ok") is True, out.get("error")
    return out["snapshot"]


def _eval_cli_js(tmp_path: Path, payload: dict, name: str = "run_cli.js") -> dict:
    """实际执行 tools/export_project_snapshot.js（包装为异步函数，模拟 __CLI__ 与 eda）。"""
    source = (ROOT / "tools" / "export_project_snapshot.js").read_text(encoding="utf-8")
    wrapper = """
const __payload = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8'));
let __currentDoc = null;
global.eda = {
  sch_ManufactureData: {},
  dmt_Project: { getCurrentProjectInfo: async () => __payload.info },
  dmt_EditorControl: {
    openDocument: async (uuid) => { __currentDoc = uuid; return uuid; },
    activateDocument: async () => {},
    waitForDocumentReady: async () => {},
  },
  sch_PrimitiveComponent: {
    getAll: async () => (__currentDoc && __payload.sch && __payload.sch[__currentDoc]) || [],
  },
  pcb_PrimitiveComponent: {
    getAll: async () => (__currentDoc && __payload.pcb && __payload.pcb[__currentDoc]) || [],
  },
};
global.__CLI__ = { args: {} };
(async () => {
  try {
    const __out = await (async () => {
""" + source + """
    })();
    process.stdout.write(JSON.stringify({ ok: true, ...__out }));
  } catch (e) {
    process.stdout.write(JSON.stringify({ ok: false, error: String((e && e.stack) || e) }));
  }
})();
"""
    js_path = tmp_path / name
    json_path = tmp_path / (name + ".json")
    js_path.write_text(wrapper, encoding="utf-8")
    json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([NODE, str(js_path), str(json_path)], capture_output=True, text=True,
                          encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out.get("ok") is True, out.get("error")
    return out


def _fake_eda_payload(empty_second_board: bool = True) -> dict:
    info = {
        "uuid": "PRJ-GUI-1", "name": "浇花", "title": "浇花", "version": "4.1.128",
        "data": [
            {
                "uuid": "B1", "name": "浇花",
                "schematic": {"page": [{"uuid": "SCH-1", "name": "主图"}]},
                "pcb": {"uuid": "PCB-1", "name": "主 PCB"},
            },
            {
                "uuid": "B2", "name": "Board1",
                "schematic": {"page": []},
                "pcb": {"uuid": "PCB-2", "name": "PCB15"},
            },
            {
                "uuid": "B3", "name": "无PCB板",
                "schematic": {"page": []},
            },
        ],
    }
    sch = {
        "SCH-1": [
            {"designator": "R1", "primitiveId": "S-R1", "value": "10k", "footprint": "0603",
             "manufacturerId": "RC0603FR-0710KL", "manufacturer": "YAGEO", "supplierId": "C25804",
             "addIntoBom": True},
            {"designator": "SHEET-1", "componentType": "sheet", "value": "忽略"},
        ],
    }
    pcb = {
        "PCB-1": [
            {"designator": "R1", "primitiveId": "P-R1", "value": "10k",
             "footprint": {"name": "0603"}, "layer": 1, "x": 2374, "y": -1965, "rotation": 180,
             "addIntoBom": True, "manufacturerId": "RC0603FR-0710KL",
             "otherProperty": {"LCSC Part Name": "10k", "Supplier Part": "C25804"}},
            {"designator": "C1", "primitiveId": "P-C1", "value": "100nF",
             "footprint": "0603", "layer": "2", "x": 0, "y": -2435, "rotation": 0,
             "addIntoBom": False},
        ],
        "PCB-2": [],
    }
    if not empty_second_board:
        pcb["PCB-2"] = [
            {"designator": "R1", "primitiveId": "P-R1-B2", "value": "4.7k",
             "footprint": "0603", "layer": 1, "x": 100, "y": 200, "rotation": 0},
        ]
    return {"info": info, "sch": sch, "pcb": pcb}


def test_collect_project_snapshot_real_page_emits_complete_basis(tmp_path):
    snapshot = _eval_with_node(tmp_path, _page_snapshot_script(), _fake_eda_payload())
    assert snapshot["schemaVersion"] == "2.0"
    assert snapshot["source"] == "eda_page"
    assert snapshot["edaVersion"] == "4.1.128"
    assert snapshot["projectId"] == "PRJ-GUI-1"
    assert snapshot["projectName"] == "浇花"
    assert len(snapshot["boards"]) == 3

    b1, b2, b3 = snapshot["boards"]
    for board in (b1, b2):
        pcb = board["pcb"]
        assert pcb["unit"] == EDA_PCB_COORDINATE_BASIS["unit"] == "mil"
        assert pcb["coordinate"] == EDA_PCB_COORDINATE_BASIS
        for key in ("system", "frame", "origin", "yAxis", "rotationUnit", "rotationDirection",
                    "rotationConvention", "layerConvention", "unit", "unitSource"):
            assert pcb["coordinate"][key] == EDA_PCB_COORDINATE_BASIS[key]

    # 空 PCB 板仍保留自己的身份与基准，不影响主 PCB；缺 PCB 文档的板不冒充已声明基准
    assert b2["pcb"]["uuid"] == "PCB-2" and b2["pcb"]["components"] == []
    assert b3["pcb"]["uuid"] == ""
    assert "unit" not in b3["pcb"] and "coordinate" not in b3["pcb"]

    # 原理图/PCB 器件字段真实采集：sheet 元件被排除，PCB 坐标/层别/旋转/属性完整
    assert [c["designator"] for c in b1["pages"][0]["components"]] == ["R1"]
    comps = {c["designator"]: c for c in b1["pcb"]["components"]}
    assert set(comps) == {"R1", "C1"}
    assert comps["R1"]["x"] == 2374 and comps["R1"]["y"] == -1965
    assert comps["R1"]["rotation"] == 180 and comps["R1"]["layer"] == "Top"
    assert comps["R1"]["footprint"] == "0603" and comps["R1"]["value"] == "10k"
    assert comps["R1"]["mpn"] == "RC0603FR-0710KL"
    assert comps["R1"]["supplier_pn"] == "C25804" and comps["R1"]["addIntoBom"] is True
    assert comps["C1"]["x"] == 0 and comps["C1"]["layer"] == "Bottom"
    assert comps["C1"]["addIntoBom"] is False

    # 真实 normalize_snapshot 接受 schemaVersion 2.0，并保留来源/版本与基准
    normalized = normalize_snapshot(snapshot)
    assert normalized["schemaVersion"] == "2.0"
    assert normalized["inputSchemaVersion"] == "2.0"
    assert normalized["source"] == "eda_page" and normalized["edaVersion"] == "4.1.128"
    nb = normalized["boards"]
    assert nb[0]["pcb"]["unit"] == "mil" and nb[0]["pcb"]["coordinate"] == EDA_PCB_COORDINATE_BASIS
    assert nb[1]["pcb"]["components"] == []


def test_multi_board_duplicate_designators_are_not_overwritten(tmp_path):
    snapshot = _eval_with_node(tmp_path, _page_snapshot_script(),
                               _fake_eda_payload(empty_second_board=False))
    normalized = normalize_snapshot(snapshot)
    coords = {}
    for board in normalized["boards"]:
        for comp in board["pcb"].get("components", []):
            if comp["designator"] == "R1":
                coords[board["boardId"]] = (comp["x"], comp["y"])
    # 两块板各自的 R1 坐标都保留，不被后一块静默覆盖
    assert coords == {"B1": (2374, -1965), "B2": (100, 200)}

    cpl = parse_cpl_bytes(
        b"Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\n"
        b"R1,60.2996,-49.911,Top,180,0603\n", "cpl.csv")
    check = compare_cpl_to_pcb(normalized["boards"], cpl)
    # 多板同名位号无法唯一确定装配板时必须未验证/拒绝，而不是任选一块
    assert check["status"] in ("UNVERIFIED", "FAILED")


def test_cli_and_gui_snapshot_business_fields_and_coordinate_result_match(tmp_path):
    payload = _fake_eda_payload(empty_second_board=True)
    gui_raw = _eval_with_node(tmp_path, _page_snapshot_script(), payload)
    cli_raw = _eval_cli_js(tmp_path, payload)
    assert cli_raw["schemaVersion"] == "2.0"
    assert cli_raw["source"] == "lceda-pro-cli"
    assert cli_raw["edaVersion"] == "4.1.128"

    gui = normalize_snapshot(gui_raw)
    cli = normalize_snapshot(cli_raw)

    def _business(doc):
        out = {}
        for b in doc["boards"]:
            pcb = b.get("pcb") or {}
            out[b["boardId"]] = {
                "pcbUuid": pcb.get("uuid", ""),
                "unit": pcb.get("unit"),
                "coordinate": {k: (pcb.get("coordinate") or {}).get(k)
                               for k in ("system", "frame", "origin", "yAxis", "rotationUnit",
                                         "rotationDirection", "rotationConvention",
                                         "layerConvention", "unit", "unitSource")},
                "components": {
                    c["designator"]: {
                        "x": c.get("x"), "y": c.get("y"), "rotation": c.get("rotation"),
                        "layer": c.get("layer"), "designator": c["designator"],
                    }
                    for c in pcb.get("components", [])
                },
            }
        return out

    assert _business(gui) == _business(cli)

    new_cpl = parse_cpl_bytes(
        b"Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\n"
        b"R1,60.2996,-49.911,Top,180,0603\nC1,0,-61.849,Bottom,0,0603\n", "new.csv")
    old_cpl = parse_cpl_bytes(
        b"Designator,Mid X (mm),Mid Y (mm),Layer,Rotation,Footprint\n"
        b"R1,58.293,-49.911,Top,180,0603\nC1,0,-61.849,Bottom,0,0603\n", "old.csv")
    for cpl, expect in ((new_cpl, "PASSED"), (old_cpl, "FAILED")):
        g = compare_cpl_to_pcb(gui["boards"], cpl)
        c = compare_cpl_to_pcb(cli["boards"], cpl)
        assert g["status"] == c["status"] == expect
        assert g["matched"] == c["matched"] and g["mismatched"] == c["mismatched"]
        assert [(i["code"], i["designator"]) for i in g["issues"]] == \
               [(i["code"], i["designator"]) for i in c["issues"]]