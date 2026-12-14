// 只读取工程树中的原理图图页元数据；不打开图页、不读取器件，避免 CLI 60 秒预算超时。
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

let project = null;
let pages = [];
const diagnostics = { attempts: 0, pageCount: 0 };

for (let attempt = 1; attempt <= 15; attempt++) {
  diagnostics.attempts = attempt;
  project = await eda.dmt_Project.getCurrentProjectInfo();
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

return { pageCount: pages.length, diagnostics, pages };
