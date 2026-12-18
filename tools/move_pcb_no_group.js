// 只读试探：不加命令组，直接 modify 一个元件坐标，看是否被接受并落盘（仍只在副本上执行）
const a = __CLI__.args || {};
const designator = a.designator || "R1";
const dx = Number(a.dxMil || 0);
const dy = Number(a.dyMil || 0);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const info = await eda.dmt_Project.getCurrentProjectInfo();
const boards = (info && info.data) || [];
let pcbUuid = "";
for (const b of boards) { if (b && b.pcb && b.pcb.uuid) { pcbUuid = b.pcb.uuid; break; } }
if (!pcbUuid) throw new Error("未找到 PCB");
const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
if (tabId) { await eda.dmt_EditorControl.activateDocument(tabId); await eda.dmt_EditorControl.waitForDocumentReady(tabId, 8000); }
await sleep(300);

const getAll = async () => {
  const res = await eda.pcb_PrimitiveComponent.getAll();
  return Array.isArray(res) ? res : (res && res.data) || [];
};
const listBefore = await getAll();
const target = listBefore.find((c) => c.designator === designator);
if (!target) throw new Error("PCB 中未找到位号 " + designator);
const before = { x: target.x, y: target.y, rotation: target.rotation, layer: target.layer };
const patch = { x: Number(target.x) + dx, y: Number(target.y) + dy, rotation: target.rotation, layer: target.layer };

const attempts = [];
let ok = "";
const forms = [
  ["modify(id, patch)", () => eda.pcb_PrimitiveComponent.modify(target.primitiveId, patch)],
  ["modify({primitiveId, ...patch})", () => eda.pcb_PrimitiveComponent.modify(Object.assign({ primitiveId: target.primitiveId }, patch))],
  ["modify([{primitiveId, ...patch}])", () => eda.pcb_PrimitiveComponent.modify([Object.assign({ primitiveId: target.primitiveId }, patch)])],
];
for (const [label, fn] of forms) {
  try {
    await fn();
    ok = label;
    break;
  } catch (e) {
    attempts.push(label + " -> " + (e && e.message));
  }
}
if (!ok) return { designator, before, attempts, ok: false };

let saved = "";
try { await eda.pcb_Document.save(); saved = "save() ok"; } catch (e) { saved = "save() 失败: " + e.message; }
await sleep(500);

const afterTarget = (await getAll()).find((c) => c.designator === designator);
const after = afterTarget ? { x: afterTarget.x, y: afterTarget.y, rotation: afterTarget.rotation, layer: afterTarget.layer } : null;
return { designator, ok: true, used: ok, attempts, before, after, saved,
         movedMil: after ? Math.round(Math.hypot(after.x - before.x, after.y - before.y) * 1000) / 1000 : null };