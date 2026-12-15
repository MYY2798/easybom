// 按离线工程 uuid 打开工程，等待工程树加载后回读图页元数据。
// __CLI__.args: { uuid }
// 与 .eprj3 路径工程一致：打开工程不会自动激活文档，图页打开与器件读取放到导出阶段。
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const uuid = __CLI__.args.uuid;
const opened = await eda.dmt_Project.openProject(uuid);

let info = null;
let pages = [];
const diagnostics = { attempts: 0, pageCount: 0 };

// 工程树异步刷新，最多重试 15 次，读到图页即返回。
for (let attempt = 1; attempt <= 15; attempt++) {
  diagnostics.attempts = attempt;
  info = await eda.dmt_Project.getCurrentProjectInfo();
  pages = [];
  for (const board of (info?.data || [])) {
    const schematic = board.schematic;
    if (schematic && Array.isArray(schematic.page)) {
      for (const page of schematic.page) pages.push({ ...page, boardName: board.name });
    }
  }
  diagnostics.pageCount = pages.length;
  if (pages.length > 0) break;
  await sleep(1000);
}

return {
  opened,
  current: info ? { title: info.title, uuid: info.uuid, itemType: info.itemType, boardCount: (info.data || []).length } : null,
  diagnostics,
  pages,
};
