// 诊断：同一页内疑似重号的元件，打印其坐标与所属元件名，判断是否同页真重复放置。
// __CLI__.args: { designators: string[] }
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const want = new Set((__CLI__.args && __CLI__.args.designators) || []);
const info = await eda.dmt_Project.getCurrentProjectInfo();
const out = [];
for (const board of (info?.data || [])) {
  const sch = board.schematic;
  if (!sch || !Array.isArray(sch.page)) continue;
  for (const page of sch.page) {
    if (page.name !== "万用表") continue;
    const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
    if (tabId) {
      await eda.dmt_EditorControl.activateDocument(tabId);
      await eda.dmt_EditorControl.waitForDocumentReady(tabId, 8000);
    }
    const ids = await eda.sch_PrimitiveComponent.getAllPrimitiveId();
    const stat = { page: page.name, total: (ids || []).length };
    for (const id of (ids || [])) {
      const c = await eda.sch_PrimitiveComponent.get(id);
      if (!c || c.componentType === "sheet") continue;
      const d = c.designator || "";
      if (!want.has(d)) continue;
      const op = c.otherProperty || {};
      out.push({
        designator: d,
        value: op.Value || "",
        footprint: (c.footprint && c.footprint.name) || "",
        x: c.x !== undefined ? c.x : c.position?.x,
        y: c.y !== undefined ? c.y : c.position?.y,
        id,
        inBom: c.addIntoBom !== false,
      });
    }
    out.push({ pageTotal: stat });
    await sleep(150);
  }
}
return out;