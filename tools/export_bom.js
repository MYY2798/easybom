// EasyBOM EDA CLI BOM 导出：打开并激活目标图页，导出 CSV 到项目 output 目录。
// __CLI__.args:
//   pageUuid  目标图页 UUID
//   path      导出 CSV 的绝对路径
//   fileName  导出文件名前缀（可选，默认 easybom-page）
// 脚本只读工程、只写导出文件，不回写原理图或 PCB。
const targetUuid = __CLI__.args.pageUuid;
const outputPath = __CLI__.args.path;
const fileName = __CLI__.args.fileName || 'easybom-page';
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

let tabId = null;
let ready = false;
// 新会话图页可能异步加载，最多重试 3 次打开并等待就绪，避免单页首次未加载成功就判失败。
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
  // 等待画布/文档一致性落稳；旧工程或单页工程上该接口可能不可用，不阻断后续导出。
  await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 10000 });
} catch (e) {
  // 等待接口不可用时仅跳过，后续 BOM 接口仍按默认规则读取。
}

let bom = null;
for (let attempt = 1; attempt <= 3 && !bom; attempt++) {
  // 不额外传过滤规则：先按 EDA 默认规则导出全量物料，后续审计再按位号/料号分组核对。
  bom = await eda.sch_ManufactureData.getBomFile(fileName, 'csv');
  if (!bom) await sleep(1000);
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
  // 完整文本：用户会话受路径白名单限制，saveFileToFileSystem 会返回 false，
  // 此时由 Python 侧把 text 落盘，避免"导出成功但文件不存在"被当成 0 条物料。
  text,
  preview: text.slice(0, 1500),
};
