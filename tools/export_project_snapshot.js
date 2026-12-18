// v0.6.2 工程实例快照导出：只读遍历每块板的原理图图页与 PCB，采集器件引用与关键属性。
// __CLI__.args: { includePcb?: boolean }
// 返回可直接交给 easybom.instances.normalize_snapshot 的工程快照对象。
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const includePcb = !(__CLI__.args && __CLI__.args.includePcb === false);
// v0.6.7 补强：声明 PCB 元件坐标 x/y 的单位，供 EasyBOM 做“CPL 坐标 ↔ 快照坐标”比对。
// 2026-12-18 对嘉立创 EDA 专业版 V4.1.128 实测：pcb_Document / pcb_PrimitiveComponent
// 的原型上没有任何读取单位的接口（只有命令组/修改/读取引脚等方法），无法动态查询；
// 而实际导出值 BUZZER1 x=2390 / y=-2435 与 mm 版 CPL 的 60.706mm / -61.849mm 正好相差
// ×0.0254，可确认 EDA 内部 PCB 坐标单位是 mil。若未来 EDA 改变内部单位，
// 该声明会让坐标校验报“偏差超过容差”，从而暴露约定失配而不是静默贴错。
const PCB_COORD_UNIT = "mil";
// v0.6.7 第四轮评审任务 01：同时保留并规范化坐标系、原点与旋转语义，供 CPL 坐标比对确认基准兼容。
// 这些语义不是从坐标数值大小猜测，而是来自 F1 实测对照（快照 -90° ↔ CPL 270°、Top ↔ T、
// 快照 y=-2435 mil ↔ CPL -61.849 mm 符号一致）与嘉立创 EDA 专业版常规约定；unitSource 记录依据，
// 非嘉立创来源的快照（没有这份 coordinate 声明）会被明确判为 UNVERIFIED，而不是默认按 mil 处理。
const PCB_COORDINATE_BASIS = {
  system: "cartesian-2d",
  frame: "board-absolute",
  origin: "board-origin",
  yAxis: "up",
  rotationUnit: "deg",
  rotationDirection: "ccw",
  rotationConvention: "mod360",
  layerConvention: "top-bottom",
  unit: PCB_COORD_UNIT,
  unitSource: "lceda-pro-v4.1.128-measured",
};

const call = (obj, prop, method) => {
  try {
    if (obj && typeof obj[method] === "function") return obj[method]();
  } catch (e) { /* 读取失败时退回属性值 */ }
  try { return obj ? obj[prop] : undefined; } catch (e) { return undefined; }
};
const str = (v) => (v == null ? "" : String(v));
const fpName = (v) => {
  if (!v) return "";
  if (typeof v === "string") return v;
  return str(v.name || v.title || v.footprint || "");
};
const layerLabel = (v) => {
  const s = str(v).trim();
  if (s === "1") return "Top";
  if (s === "2") return "Bottom";
  return s;
};
const readComp = (c, kind) => {
  if (!c) return null;
  const designator = str(call(c, "designator", "getState_Designator")).trim().toUpperCase();
  if (!designator) return null;
  const other = c.otherProperty || call(c, "otherProperty", "getState_OtherProperty") || {};
  const compId = str(call(c, "primitiveId", "getState_PrimitiveId") || c.id || "");
  const base = {
    designator,
    componentId: compId,
    value: str(call(c, "value", "getState_Value")
      || other.Value || other.value || other["LCSC Part Name"]
      || (c.component && c.component.name) || call(c, "name", "getState_Name")),
    footprint: fpName(c.footprint || call(c, "footprint", "getState_Footprint")),
    addIntoBom: (c.addIntoBom !== undefined ? c.addIntoBom : call(c, "addIntoBom", "getState_AddIntoBom")),
    mpn: str(c.manufacturerId || other["Manufacturer Part"] || other.MPN || ""),
    manufacturer: str(c.manufacturer || other.Manufacturer || other["制造商"] || ""),
    supplier_pn: str(c.supplierId || other["Supplier Part"] || other["供应商料号"] || ""),
    otherProperty: other,
  };
  if (kind === "pcb") {
    base.layer = layerLabel(c.layer !== undefined ? c.layer : call(c, "layer", "getState_Layer"));
    const x = c.x !== undefined ? c.x : call(c, "x", "getState_X");
    const y = c.y !== undefined ? c.y : call(c, "y", "getState_Y");
    const rot = c.rotation !== undefined ? c.rotation : call(c, "rotation", "getState_Rotation");
    if (typeof x === "number") base.x = x;
    if (typeof y === "number") base.y = y;
    if (typeof rot === "number") base.rotation = rot;
  }
  return base;
};

let info = null;
for (let i = 0; i < 10; i++) {
  info = await eda.dmt_Project.getCurrentProjectInfo();
  if (info && Array.isArray(info.data) && info.data.length) break;
  await sleep(400);
}
const boards = [];
const diagnostics = { pages: [], pcb: [], errors: [] };
const projectName = str(info && info.title);
const projectId = str((info && info.uuid) || "");

for (const board of (info?.data || [])) {
  const boardName = str(board.name || "BOARD");
  const boardId = str(board.uuid || board.boardId || boardName);
  const outBoard = {
    boardId,
    name: boardName,
    pages: [],
    pcb: {
      docId: str(board.pcb?.uuid || ""),
      name: str(board.pcb?.name || `${boardName} PCB`),
      uuid: str(board.pcb?.uuid || ""),
      unit: PCB_COORD_UNIT,
      coordinate: { ...PCB_COORDINATE_BASIS },
      components: [],
    },
  };
  const schPages = board.schematic && Array.isArray(board.schematic.page) ? board.schematic.page : [];
  for (const page of schPages) {
    const stat = { board: boardName, page: str(page.name), count: 0 };
    const outPage = { sheetId: str(page.uuid || ""), name: str(page.name || "PAGE"), uuid: str(page.uuid || ""), components: [] };
    try {
      const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
      if (tabId) {
        await eda.dmt_EditorControl.activateDocument(tabId);
        await eda.dmt_EditorControl.waitForDocumentReady(tabId, 8000);
      }
      let ids = [];
      try { ids = await eda.sch_PrimitiveComponent.getAllPrimitiveId(); } catch (e) { ids = []; }
      let comps = [];
      if (Array.isArray(ids) && ids.length) {
        for (const id of ids) {
          try { comps.push(await eda.sch_PrimitiveComponent.get(id)); } catch (e) { /* 单器件失败不阻断 */ }
        }
      } else {
        comps = await eda.sch_PrimitiveComponent.getAll();
      }
      for (const c of (comps || [])) {
        const ctype = str(c.componentType || call(c, "componentType", "getState_ComponentType")).toLowerCase();
        if (ctype === "sheet") continue;
        const rc = readComp(c, "sch");
        if (rc) { outPage.components.push(rc); stat.count += 1; }
      }
    } catch (e) {
      stat.error = String((e && e.message) || e);
      diagnostics.errors.push(`${boardName}/${page.name}: ${stat.error}`);
    }
    outBoard.pages.push(outPage);
    diagnostics.pages.push(stat);
    await sleep(100);
  }
  if (includePcb && board.pcb && board.pcb.uuid) {
    const stat = { board: boardName, count: 0 };
    try {
      const tabId = await eda.dmt_EditorControl.openDocument(board.pcb.uuid);
      if (tabId) {
        await eda.dmt_EditorControl.activateDocument(tabId);
        await eda.dmt_EditorControl.waitForDocumentReady(tabId, 8000);
      }
      let comps = [];
      try { comps = await eda.pcb_PrimitiveComponent.getAll(); } catch (e) { comps = []; }
      if (!Array.isArray(comps) || !comps.length) {
        try {
          const ids = await eda.pcb_PrimitiveComponent.getAllPrimitiveId();
          for (const id of (ids || [])) {
            try { comps.push(await eda.pcb_PrimitiveComponent.get(id)); } catch (e) { /* ignore */ }
          }
        } catch (e) { /* ignore */ }
      }
      for (const c of (comps || [])) {
        const rc = readComp(c, "pcb");
        if (rc) { outBoard.pcb.components.push(rc); stat.count += 1; }
      }
    } catch (e) {
      stat.error = String((e && e.message) || e);
      diagnostics.errors.push(`${boardName}/PCB: ${stat.error}`);
    }
    diagnostics.pcb.push(stat);
    await sleep(100);
  }
  boards.push(outBoard);
}

return {
  schemaVersion: "1.0",
  projectId,
  projectName,
  variant: str(__CLI__.args && __CLI__.args.variant) || "STANDARD",
  generatedAt: new Date().toISOString(),
  source: "lceda-pro-cli",
  boards,
  diagnostics,
};