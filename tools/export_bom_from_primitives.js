// 兜底导出：逐页遍历原理图器件图元，按"位号集合"聚合成 BOM 文本。
// 用于 getBomFile 返回空表的工程（实测 S10 四合一工程会命中）。
// __CLI__.args: { fileName? } —— 依赖当前已打开的工程。
// 返回与 EDA 原生 BOM 同结构的 10 列 Tab 分隔文本。
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const fileName = (__CLI__.args && __CLI__.args.fileName) || "easybom";

const info = await eda.dmt_Project.getCurrentProjectInfo();
const rows = [];
const pageStats = [];

for (const board of (info?.data || [])) {
  const sch = board.schematic;
  if (!sch || !Array.isArray(sch.page)) continue;
  for (const page of sch.page) {
    const stat = { board: board.name, page: page.name, components: 0, inBom: 0 };
    try {
      const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
      if (tabId) {
        await eda.dmt_EditorControl.activateDocument(tabId);
        await eda.dmt_EditorControl.waitForDocumentReady(tabId, 8000);
      }
      const ids = await eda.sch_PrimitiveComponent.getAllPrimitiveId();
      stat.components = Array.isArray(ids) ? ids.length : 0;
      for (const id of (ids || [])) {
        const c = await eda.sch_PrimitiveComponent.get(id);
        if (!c) continue;
        // 图纸符号(sheet)不是物料；addIntoBom=false 表示设计者已排除出 BOM。
        if (c.componentType === "sheet") continue;
        if (c.addIntoBom === false) continue;
        const designator = c.designator || "";
        if (!designator) continue;
        const op = c.otherProperty || {};
        rows.push({
          designator,
          // Comment 优先取 Value/LCSC Part Name，退回元件名，保证分类可判。
          comment: op.Value || op["LCSC Part Name"] || (c.component && c.component.name) || c.name || "",
          value: op.Value || "",
          footprint: (c.footprint && c.footprint.name) || "",
          mpn: c.manufacturerId || "",
          manufacturer: c.manufacturer || "",
          supplierPn: c.supplierId || "",
          supplier: c.supplier || "",
          board: board.name,
          page: `${board.name}/${page.name}`,
        });
        stat.inBom += 1;
      }
    } catch (e) {
      stat.error = String((e && e.message) || e);
    }
    pageStats.push(stat);
    await sleep(150);
  }
}

// 同一料号 + 同一封装 + 同值 → 合并位号；否则按位号单列，避免把不同物料并到一起。
// 关键：按"板"分别聚合。多板工程各板位号互不冲突（R1 可能同时出现在三块板上），
// 合并成一张表会被去重规则误判为位号重复。
const buildText = (rows) => {
  const groups = new Map();
  for (const r of rows) {
    const key = [r.comment, r.footprint, r.mpn, r.supplierPn].join("\u0001");
    if (!groups.has(key)) groups.set(key, { ...r, designators: [] });
    groups.get(key).designators.push(r.designator);
  }
  const header = ["No.", "Quantity", "Comment", "Designator", "Footprint", "Value",
                  "Manufacturer Part", "Manufacturer", "Supplier Part", "Supplier"].join("\t");
  const lines = [header];
  let idx = 0;
  for (const g of [...groups.values()].sort((a, b) => (a.comment || "").localeCompare(b.comment || ""))) {
    idx += 1;
    const des = [...new Set(g.designators)].sort();
    lines.push([idx, des.length, g.comment, des.join(","), g.footprint, g.value,
                g.mpn, g.manufacturer, g.supplierPn, g.supplier].join("\t"));
  }
  return { text: lines.join("\n"), groupCount: idx, rowCount: rows.length };
};

const byBoard = new Map();
for (const r of rows) {
  if (!byBoard.has(r.board)) byBoard.set(r.board, []);
  byBoard.get(r.board).push(r);
}
const boards = [];
for (const [name, list] of byBoard) {
  boards.push({ board: name, ...buildText(list) });
}
const whole = buildText(rows);

return {
  fileName,
  pageStats,
  rowCount: rows.length,
  groupCount: whole.groupCount,
  text: whole.text,
  boards,
};