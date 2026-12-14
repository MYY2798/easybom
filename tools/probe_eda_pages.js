// EasyBOM EDA CLI 图页探活：从工程树取图页，逐页打开并读取器件；只读，不写回工程。
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

let project = null;
let pages = [];
const diagnostics = { attempts: 0, projectKeys: [], pageCount: 0 };

for (let attempt = 1; attempt <= 15; attempt++) {
  diagnostics.attempts = attempt;
  project = await eda.dmt_Project.getCurrentProjectInfo();
  diagnostics.projectKeys = project ? Object.keys(project) : [];
  pages = [];

  for (const board of (project?.data || [])) {
    const schematic = board.schematic;
    if (schematic && Array.isArray(schematic.page)) {
      for (const page of schematic.page) {
        pages.push({ ...page, boardName: board.name });
      }
    }
  }

  diagnostics.pageCount = pages.length;
  if (pages.length > 0) break;
  await sleep(1000);
}

const result = { pageCount: pages.length, diagnostics, pages: [] };

for (const page of pages) {
  const pageResult = {
    name: page.name,
    uuid: page.uuid,
    boardName: page.boardName,
    ready: null,
    tabId: null,
    componentCount: null,
    sample: [],
    bomFile: null,
  };

  try {
    for (let attempt = 1; attempt <= 10 && !pageResult.ready; attempt++) {
      pageResult.tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
      if (pageResult.tabId) {
        await eda.dmt_EditorControl.activateDocument(pageResult.tabId);
        pageResult.ready = await eda.dmt_EditorControl.waitForDocumentReady(pageResult.tabId, 10000);
      }
      if (!pageResult.ready) await sleep(1000);
    }
    const ids = await eda.sch_PrimitiveComponent.getAllPrimitiveId();
    const comps = await eda.sch_PrimitiveComponent.getAll();
    const list = Array.isArray(comps) ? comps : [];
    pageResult.componentCount = list.length;
    pageResult.sample = list.slice(0, 3).map((c, index) => {
      const raw = JSON.stringify(c);
      return {
        index,
        keys: Object.keys(c),
        raw: raw.length > 1200 ? raw.slice(0, 1200) + '…' : raw,
      };
    });

    try {
      const bom = await eda.sch_ManufactureData.getBomFile('easybom-probe-' + page.name, 'csv');
      pageResult.bomFile = bom ? { name: bom.name, size: bom.size, type: bom.type } : null;
    } catch (e) {
      pageResult.bomFile = { error: String(e && e.stack || e) };
    }
  } catch (e) {
    pageResult.error = String(e && e.stack || e);
  }

  result.pages.push(pageResult);
}

return result;
