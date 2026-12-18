// 写入型测试工具：修改测试副本 PCB 中指定元件的 X/Y 坐标、旋转和层别并保存。
// 不是只读脚本！仅在明确确认测试副本身份后执行；任何情况下不得修改原始工程。
//
// __CLI__.args 必填：
//   projectPath:         当前打开的测试副本 .eprj3 路径（必须在 testCopyRoot 之下）
//   testCopyRoot:        允许写入的测试副本根目录（不能包含原始工程）
//   originalProjectPath: 原始工程 .eprj3 路径（绝不允许与 projectPath 相同）
//   confirmTestCopy:     必须显式为 true，确认当前打开的是测试副本
//   pcbUuid:             必须显式提供目标 PCB UUID（不再自动挑选第一块 PCB）
//   designator:          目标位号（必须在 PCB 中唯一存在）
// 可选（至少指定一项，否则拒绝无意义写入）：
//   dxMil / dyMil:       坐标增量（mil，默认 0）
//   rotationDeltaDeg:    旋转增量（度，默认 0；结果按 mod 360 规范化）
//   layer:               目标层别："Top" / "Bottom"（或 EDA 原始值 1 / 2）
//   expectedProjectTitle: 若提供，必须与当前工程标题一致
const a = __CLI__.args || {};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const fail = (error, extra) => Object.assign({ ok: false, error: String(error || "未知错误") }, extra || {});
const normPath = (p) => String(p || "").trim().replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
const normRot = (v) => { const n = Number(v); return Number.isFinite(n) ? ((n % 360) + 360) % 360 : NaN; };

const projectPath = String(a.projectPath || "").trim();
const testCopyRoot = String(a.testCopyRoot || "").trim();
const originalProjectPath = String(a.originalProjectPath || "").trim();
const designator = String(a.designator || "").trim().toUpperCase();
const pcbUuid = String(a.pcbUuid || "").trim();
const dx = Number(a.dxMil || 0);
const dy = Number(a.dyMil || 0);
const rotationDelta = Number(a.rotationDeltaDeg || 0);
let layerTarget = null;
if (a.layer !== undefined && a.layer !== null && String(a.layer).trim() !== "") {
  const rawLayer = String(a.layer).trim().toLowerCase();
  if (rawLayer === "top" || rawLayer === "1") layerTarget = 1;
  else if (rawLayer === "bottom" || rawLayer === "2") layerTarget = 2;
  else return fail("layer 只能是 Top/Bottom（或 1/2），收到：" + a.layer);
}

// 1) 测试副本身份确认：缺一不可，且任何情况下不得指向原始工程
if (a.confirmTestCopy !== true) {
  return fail("必须显式传入 confirmTestCopy=true 确认操作对象是测试副本");
}
if (!projectPath || !/\.eprj3$/i.test(projectPath)) {
  return fail("必须显式提供测试副本 .eprj3 的 projectPath");
}
if (!testCopyRoot) return fail("必须显式提供 testCopyRoot（允许写入的副本根目录）");
if (!originalProjectPath) return fail("必须显式提供 originalProjectPath（用于拒绝写入原始工程）");
const normProject = normPath(projectPath);
const normCopyRoot = normPath(testCopyRoot);
const normOriginal = normPath(originalProjectPath);
if (normProject === normOriginal) {
  return fail("拒绝修改原始工程：projectPath 与 originalProjectPath 相同");
}
if (!normProject.startsWith(normCopyRoot + "/")) {
  return fail("拒绝执行：projectPath 不在确认的测试副本目录 testCopyRoot 之下");
}
if (normOriginal === normCopyRoot || normOriginal.startsWith(normCopyRoot + "/")) {
  return fail("拒绝执行：testCopyRoot 不能包含原始工程");
}
if (!pcbUuid) return fail("必须显式提供目标 pcbUuid，禁止自动挑选第一块 PCB");
if (!designator) return fail("必须显式提供目标位号 designator");
if (!Number.isFinite(dx) || !Number.isFinite(dy)) return fail("dxMil/dyMil 必须是有限数值");
if (!Number.isFinite(rotationDelta)) return fail("rotationDeltaDeg 必须是有限数值");
if (dx === 0 && dy === 0 && rotationDelta === 0 && layerTarget === null) {
  return fail("dxMil 与 dyMil 不能同时为 0（且未指定 rotationDeltaDeg/layer，拒绝无意义写入）");
}

// 2) 用 EDA 工程就绪查询核对当前工程路径；若工程树返回路径字段也必须一致
let ready = null;
try { ready = await eda.dmt_Project.waitForReady(projectPath, 8000); }
catch (e) { return fail("无法确认当前工程路径：" + (e && e.message)); }
if (ready === false) return fail("当前打开的工程与 projectPath 不一致（waitForReady=false）");
const info = await eda.dmt_Project.getCurrentProjectInfo();
const infoPath = String((info && (info.path || info.projectPath || info.filePath)) || "").trim();
if (infoPath && normPath(infoPath) !== normProject) {
  return fail("当前工程路径与 projectPath 不一致：" + infoPath);
}
if (a.expectedProjectTitle && String(info && info.title || "").trim() !== String(a.expectedProjectTitle).trim()) {
  return fail("当前工程标题与 expectedProjectTitle 不一致");
}
const boards = (info && info.data) || [];
const board = boards.find((b) => b && b.pcb && String(b.pcb.uuid || "") === pcbUuid);
if (!board) return fail("未在当前工程中找到显式指定的 PCB UUID：" + pcbUuid);
const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
if (tabId) { await eda.dmt_EditorControl.activateDocument(tabId); await eda.dmt_EditorControl.waitForDocumentReady(tabId, 8000); }
await sleep(300);

const getAll = async () => {
  const res = await eda.pcb_PrimitiveComponent.getAll();
  return Array.isArray(res) ? res : (res && res.data) || [];
};
const listBefore = await getAll();
const matches = listBefore.filter((c) => String(c && c.designator || "").trim().toUpperCase() === designator);
if (matches.length !== 1) {
  return fail(matches.length ? "PCB 中位号不唯一：" + designator : "PCB 中未找到位号 " + designator);
}
const target = matches[0];
if (!target.primitiveId) return fail("目标元件缺少 primitiveId，无法安全修改：" + designator);
const before = { x: target.x, y: target.y, rotation: target.rotation, layer: target.layer };
const patch = {
  x: Number(target.x) + dx,
  y: Number(target.y) + dy,
  rotation: rotationDelta === 0 ? target.rotation : normRot(Number(target.rotation) + rotationDelta),
  layer: layerTarget === null ? target.layer : layerTarget,
};
if (!Number.isFinite(patch.x) || !Number.isFinite(patch.y)) return fail("目标坐标计算结果非法");
if (!Number.isFinite(Number(patch.rotation))) return fail("目标旋转角度计算结果非法");

const attempts = [];
let used = "";
const forms = [
  ["modify(id, patch)", () => eda.pcb_PrimitiveComponent.modify(target.primitiveId, patch)],
  ["modify({primitiveId, ...patch})", () => eda.pcb_PrimitiveComponent.modify(Object.assign({ primitiveId: target.primitiveId }, patch))],
  ["modify([{primitiveId, ...patch}])", () => eda.pcb_PrimitiveComponent.modify([Object.assign({ primitiveId: target.primitiveId }, patch)])],
];
for (const [label, fn] of forms) {
  try {
    const r = await fn();
    if (r === false || (r && typeof r === "object" && r.ok === false)) {
      attempts.push(label + " -> 返回失败");
      continue;
    }
    used = label;
    break;
  } catch (e) {
    attempts.push(label + " -> " + (e && e.message));
  }
}
if (!used) return fail("PCB 元件修改失败", { designator, before, attempts, ok: false });

// 3) 保存失败绝不能返回 ok=true
let saveResult;
let saveOk = false;
try {
  saveResult = await eda.pcb_Document.save();
  saveOk = !(saveResult === false || saveResult === null || (saveResult && typeof saveResult === "object" && saveResult.ok === false));
} catch (e) {
  return fail("PCB 保存失败：" + (e && e.message), { designator, before, attempts, saveOk: false, ok: false });
}
if (!saveOk) {
  return fail("PCB 保存接口返回失败：" + JSON.stringify(saveResult), { designator, before, attempts, saveOk: false, ok: false });
}
await sleep(500);

// 4) 保存后回读：重新打开该 PCB 文档并核对落盘后的坐标/旋转/层别
let readbackError = "";
try {
  const reopenTab = await eda.dmt_EditorControl.openDocument(pcbUuid);
  if (reopenTab) {
    await eda.dmt_EditorControl.activateDocument(reopenTab);
    await eda.dmt_EditorControl.waitForDocumentReady(reopenTab, 8000);
  }
  await sleep(300);
} catch (e) {
  readbackError = String(e && e.message || e);
}
const afterList = await getAll();
const afterMatches = afterList.filter((c) => String(c && c.designator || "").trim().toUpperCase() === designator);
const afterTarget = afterMatches.length === 1 ? afterMatches[0] : null;
const after = afterTarget ? { x: afterTarget.x, y: afterTarget.y, rotation: afterTarget.rotation, layer: afterTarget.layer } : null;
const tolerance = 0.001;
const persisted = !!after
  && Math.abs(Number(after.x) - patch.x) <= tolerance
  && Math.abs(Number(after.y) - patch.y) <= tolerance
  && Math.abs(normRot(after.rotation) - normRot(patch.rotation)) <= 1e-6
  && String(after.layer) === String(patch.layer);
if (!persisted) {
  return fail("保存后回读失败：坐标未按预期落盘或旋转/层别被意外改动", {
    ok: false, designator, before, expected: patch, after, used, attempts, saveOk: true, persisted: false,
    readbackError,
  });
}
return {
  designator, pcbUuid, ok: true, used, attempts, before, after, saveOk: true, persisted: true,
  saved: "save() ok + 回读一致",
  movedMil: after ? Math.round(Math.hypot(after.x - before.x, after.y - before.y) * 1000) / 1000 : null,
};