// EasyBOM EDA CLI BOM 导出：打开并激活目标图页，导出 CSV 到项目 output 目录。
// __CLI__.args.path 由调用方传入绝对路径；脚本只读工程、只写导出文件。
const targetUuid = __CLI__.args.pageUuid;
const outputPath = __CLI__.args.path;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

let tabId = null;
let ready = false;
for (let attempt = 1; attempt <= 3 && !ready; attempt++) {
  tabId = await eda.dmt_EditorControl.openDocument(targetUuid);
  if (tabId) {
    await eda.dmt_EditorControl.activateDocument(tabId);
    ready = await eda.dmt_EditorControl.waitForDocumentReady(tabId, 8000);
  }
  if (!ready) await sleep(1000);
}

if (!ready) throw new Error('目标图页未就绪，无法导出 BOM');

try {
  await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 10000 });
} catch (e) {
  // 等待接口在旧工程/单页工程上可能不可用；记录但不阻断后续 BOM 导出。
}

let bom = null;
for (let attempt = 1; attempt <= 3 && !bom; attempt++) {
  // 不额外传过滤规则：先按 EDA 默认规则导出全量物料，后续审计再按位号/料号分组核对。
  bom = await eda.sch_ManufactureData.getBomFile(
    'easybom-jiaohua',
    'csv'
  );
  if (!bom) await new Promise(resolve => setTimeout(resolve, 1000));
}

if (!bom) throw new Error('BOM 文件接口返回空');

let saved = false;
try {
  saved = await eda.sys_FileSystem.saveFileToFileSystem(outputPath, bom);
} catch (e) {
  saved = { error: String(e && e.stack || e) };
}

const text = await bom.text();
return {
  ready,
  tabId,
  fileName: bom.name,
  size: bom.size,
  saved,
  textLength: text.length,
  preview: text.slice(0, 1500),
};
