// 诊断用：逐页列出器件位号，用于判定重复位号是跨页各自独立编号（假冲突）
// 还是同一块板内真的重号（真冲突）。
// __CLI__.args: { designators?: string[] } —— 只回传关注的位号，留空则全部。
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const want = new Set(((__CLI__.args && __CLI__.args.designators) || []).map(String));
const info = await eda.dmt_Project.getCurrentProjectInfo();
const rows = [];
for (const board of (info?.data || [])) {
  const sch = board.schematic;
  if (!sch || !Array.isArray(sch.page)) continue;
  for (const page of sch.page) {
    try {
      const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
      if (tabId) {
        await eda.dmt_EditorControl.activateDocument(tabId);
        await eda.dmt_EditorControl.waitForDocumentReady(tabId, 8000);
      }
      const ids = await eda.sch_PrimitiveComponent.getAllPrimitiveId();
      for (const id of (ids || [])) {
        const c = await eda.sch_PrimitiveComponent.get(id);
        if (!c || c.componentType === "sheet") continue;
        const d = c.designator || "";
        if (!d) continue;
        if (want.size && !want.has(d)) continue;
        const op = c.otherProperty || {};
        rows.push({
          board: board.name,
          page: page.name,
          designator: d,
          value: op.Value || "",
          footprint: (c.footprint && c.footprint.name) || "",
          name: (c.component && c.component.name) || "",
          inBom: c.addIntoBom !== false,
        });
      }
    } catch (e) {
      rows.push({ board: board.name, page: page.name, error: String((e && e.message) || e) });
    }
    await sleep(120);
  }
}
return { boards: (info?.data || []).map((b) => b.name), count: rows.length, rows };