// 只读：重新打开工程后读取 R1 坐标，确认修改已写入文件
const a = __CLI__.args || {};
const designator = a.designator || "R1";
const info = await eda.dmt_Project.getCurrentProjectInfo();
const boards = (info && info.data) || [];
let pcbUuid = "";
for (const b of boards) { if (b && b.pcb && b.pcb.uuid) { pcbUuid = b.pcb.uuid; break; } }
if (!pcbUuid) throw new Error("未找到 PCB");
const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
if (tabId) { await eda.dmt_EditorControl.activateDocument(tabId); await eda.dmt_EditorControl.waitForDocumentReady(tabId, 8000); }
const res = await eda.pcb_PrimitiveComponent.getAll();
const list = Array.isArray(res) ? res : (res && res.data) || [];
const t = list.find((c) => c.designator === designator);
return { designator, found: !!t, x: t ? t.x : null, y: t ? t.y : null,
         rotation: t ? t.rotation : null, layer: t ? t.layer : null };