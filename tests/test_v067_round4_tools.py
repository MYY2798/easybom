"""v0.6.7 第四轮评审任务 07：写入型工具 tools/move_pcb_no_group.js 安全护栏测试。

用 Node + 模拟 EDA API 执行真实脚本，验证：
- 缺 confirmTestCopy / 缺 projectPath / 不在副本根目录 / 等于原始工程路径 一律拒绝且不调用 modify/save；
- 必须显式 pcbUuid，位号必须唯一存在；
- 保存抛错或返回 false 不得 ok=true；
- 保存后回读不一致判定未落盘，不得 ok=true；
- 只有身份、目标、保存、回读全部通过才返回 ok=true。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "move_pcb_no_group.js"

HARNESS = r"""
const fs = require('fs');
const config = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const script = fs.readFileSync(process.argv[3], 'utf8');
const AsyncFunction = Object.getPrototypeOf(async function(){}).constructor;
const clone = (v) => JSON.parse(JSON.stringify(v));
let components = clone(config.components || []);
let persisted = clone(components);
const initialComponents = clone(components);
let saveCalls = 0;
let modifyCalls = 0;

const normalizeList = (args) => {
  const first = args[0];
  if (Array.isArray(first)) return first;
  if (first && typeof first === 'object') return [first];
  return [Object.assign({ primitiveId: first }, args[1] || {})];
};

const eda = {
  dmt_Project: {
    waitForReady: async (p) => (config.waitReady === undefined ? true : config.waitReady),
    getCurrentProjectInfo: async () => clone(config.info),
  },
  dmt_EditorControl: {
    openDocument: async () => 1,
    activateDocument: async () => {},
    waitForDocumentReady: async () => {},
  },
  pcb_PrimitiveComponent: {
    getAll: async () => clone(config.readbackOld ? initialComponents : components),
    modify: async (...args) => {
      modifyCalls += 1;
      if (config.modifyThrows) throw new Error('modify fail');
      for (const patch of normalizeList(args)) {
        if (!patch || !patch.primitiveId) continue;
        const target = components.find((c) => c.primitiveId === patch.primitiveId);
        if (target) {
          for (const k of ['x', 'y', 'rotation', 'layer']) {
            if (patch[k] !== undefined) target[k] = patch[k];
          }
        }
      }
      return true;
    },
  },
  pcb_Document: {
    save: async () => {
      saveCalls += 1;
      if (config.saveThrows) throw new Error('disk full');
      if (config.saveResult !== undefined) return config.saveResult;
      persisted = clone(components);
      return true;
    },
  },
};
(async () => {
  let out;
  try {
    const runner = new AsyncFunction('eda', '__CLI__', script);
    const result = await runner(eda, { args: config.args });
    out = { result, saveCalls, modifyCalls };
  } catch (err) {
    out = { exception: String((err && err.message) || err), saveCalls, modifyCalls };
  }
  process.stdout.write(JSON.stringify(out));
})();
"""


def _node() -> str:
    node = shutil.which("node")
    if node:
        return node
    venv_node = str(Path(sys.executable).parent / "node.exe")
    if Path(venv_node).exists():
        return venv_node
    try:
        from easybom import bridge
        return bridge._node_exe()
    except Exception:
        pytest.skip("本机没有可用的 Node.js，无法运行 JS 护栏测试")


def _run_script(tmp_path, **config):
    harness = tmp_path / "harness.cjs"
    harness.write_text(HARNESS, encoding="utf-8")
    cfg_path = tmp_path / "config.json"
    args = config.pop("args")
    base = {
        "args": args,
        "info": {"title": "copy", "data": [{"pcb": {"uuid": "PCB-1"}}]},
        "components": [
            {"primitiveId": "P-R1", "designator": "R1", "x": 2295, "y": -1965, "rotation": 180, "layer": "Top"},
            {"primitiveId": "P-C1", "designator": "C1", "x": 2670, "y": -1380, "rotation": 90, "layer": "Top"},
        ],
    }
    base.update(config)
    cfg_path.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run(
        [_node(), str(harness), str(cfg_path), str(SCRIPT)],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout or "{}")


def _base_args(**overrides):
    args = {
        "projectPath": "C:/work/copies/project_mod/copy.eprj3",
        "testCopyRoot": "C:/work/copies",
        "originalProjectPath": "C:/Users/myy/Desktop/original/copy.eprj3",
        "confirmTestCopy": True,
        "pcbUuid": "PCB-1",
        "designator": "R1",
        "dxMil": 79,
        "dyMil": 0,
        "expectedProjectTitle": "copy",
    }
    args.update(overrides)
    return args


def test_move_script_success_only_after_save_and_persisted_readback(tmp_path):
    out = _run_script(tmp_path, args=_base_args())
    assert "exception" not in out, out
    result = out["result"]
    assert result["ok"] is True
    assert result["saveOk"] is True and result["persisted"] is True
    assert out["saveCalls"] == 1 and out["modifyCalls"] == 1
    assert result["before"]["x"] == 2295 and result["after"]["x"] == 2374
    assert result["after"]["y"] == -1965 and result["after"]["rotation"] == 180 and result["after"]["layer"] == "Top"


@pytest.mark.parametrize("bad_args,error_part", [
    ({"confirmTestCopy": False}, "confirmTestCopy"),
    ({"confirmTestCopy": "true"}, "confirmTestCopy"),
    ({"projectPath": ""}, "projectPath"),
    ({"projectPath": "C:/work/copies/copy.epro"}, ".eprj3"),
    ({"projectPath": "C:/work/elsewhere/copy.eprj3"}, "testCopyRoot"),
    ({"projectPath": "C:/Users/myy/Desktop/original/copy.eprj3"}, "原始工程"),
    ({"testCopyRoot": "C:/Users/myy/Desktop"}, "拒绝执行"),
    ({"originalProjectPath": ""}, "originalProjectPath"),
    ({"pcbUuid": ""}, "pcbUuid"),
    ({"pcbUuid": "PCB-NOT-EXIST"}, "PCB UUID"),
    ({"designator": ""}, "designator"),
    ({"designator": "R9"}, "未找到位号"),
    ({"dxMil": 0, "dyMil": 0}, "不能同时为 0"),
    ({"dxMil": "abc"}, "有限数值"),
    ({"expectedProjectTitle": "other"}, "expectedProjectTitle"),
])
def test_move_script_rejects_bad_identity_or_target_without_writing(tmp_path, bad_args, error_part):
    out = _run_script(tmp_path, args=_base_args(**bad_args))
    assert "exception" not in out, out
    assert out["result"]["ok"] is False
    assert error_part in out["result"]["error"]
    assert out["modifyCalls"] == 0 and out["saveCalls"] == 0


def test_move_script_rejects_duplicate_designator(tmp_path):
    dup = [
        {"primitiveId": "P1", "designator": "R1", "x": 1, "y": 2, "rotation": 0, "layer": "Top"},
        {"primitiveId": "P2", "designator": "R1", "x": 3, "y": 4, "rotation": 0, "layer": "Top"},
    ]
    out = _run_script(tmp_path, args=_base_args(), components=dup)
    assert out["result"]["ok"] is False
    assert "位号不唯一" in out["result"]["error"]
    assert out["modifyCalls"] == 0 and out["saveCalls"] == 0


def test_move_script_save_throw_or_false_never_ok(tmp_path):
    out = _run_script(tmp_path, args=_base_args(), saveThrows=True)
    assert out["result"]["ok"] is False
    assert "保存失败" in out["result"]["error"]
    assert out["result"]["saveOk"] is False
    assert out["saveCalls"] == 1

    out2 = _run_script(tmp_path, args=_base_args(), saveResult=False)
    assert out2["result"]["ok"] is False
    assert out2["result"]["saveOk"] is False
    assert out2["saveCalls"] == 1

    out3 = _run_script(tmp_path, args=_base_args(), saveResult={"ok": False, "message": "写入失败"})
    assert out3["result"]["ok"] is False
    assert out3["result"]["saveOk"] is False


def test_move_script_readback_mismatch_is_not_ok(tmp_path):
    out = _run_script(tmp_path, args=_base_args(), readbackOld=True)
    assert out["result"]["ok"] is False
    assert out["result"]["saveOk"] is True
    assert out["result"]["persisted"] is False
    assert "回读失败" in out["result"]["error"]


def test_move_script_modify_failure_does_not_save(tmp_path):
    out = _run_script(tmp_path, args=_base_args(), modifyThrows=True)
    assert out["result"]["ok"] is False
    assert "修改失败" in out["result"]["error"]
    assert out["saveCalls"] == 0


def test_move_script_rotation_and_layer_targets_are_verified_after_save(tmp_path):
    out = _run_script(tmp_path, args=_base_args(dxMil=0, dyMil=0, rotationDeltaDeg=90))
    assert out["result"]["ok"] is True and out["result"]["persisted"] is True
    assert out["result"]["after"]["rotation"] == 270
    assert out["result"]["after"]["layer"] == "Top"
    assert out["result"]["after"]["x"] == 2295

    out2 = _run_script(tmp_path, args=_base_args(dxMil=0, dyMil=0, layer="Bottom"))
    assert out2["result"]["ok"] is True and out2["result"]["persisted"] is True
    assert out2["result"]["after"]["layer"] == 2
    assert out2["result"]["after"]["rotation"] == 180

    out3 = _run_script(tmp_path, args=_base_args(dxMil=0, dyMil=0, layer="Edge"))
    assert out3["result"]["ok"] is False and "layer" in out3["result"]["error"]
    assert out3["saveCalls"] == 0 and out3["modifyCalls"] == 0


def test_move_script_path_identity_from_project_info_and_wait_ready(tmp_path):
    out = _run_script(tmp_path, args=_base_args(), waitReady=False)
    assert out["result"]["ok"] is False and "waitForReady" in out["result"]["error"]
    assert out["saveCalls"] == 0 and out["modifyCalls"] == 0

    info = {
        "title": "copy",
        "path": "C:/Users/myy/Desktop/original/copy.eprj3",
        "data": [{"pcb": {"uuid": "PCB-1"}}],
    }
    out2 = _run_script(tmp_path, args=_base_args(), info=info)
    assert out2["result"]["ok"] is False
    assert "当前工程路径与 projectPath 不一致" in out2["result"]["error"]
    assert out2["saveCalls"] == 0 and out2["modifyCalls"] == 0