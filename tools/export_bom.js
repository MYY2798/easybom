// EasyBOM EDA CLI BOM 导出：打开并激活目标图页，导出 CSV 到项目 output 目录。
// __CLI__.args.path 由调用方传入绝对路径；脚本只读工程、只写导出文件。
const targetUuid = __CLI__.args.pageUuid;
const outputPath = __CLI__.args.path;

const tabId = await eda.dmt_EditorControl.openDocument(targetUuid);
await eda.dmt_EditorControl.waitForDocumentReady(targetUuid, 10000);
if (tabId) {
  await eda.dmt_EditorControl.activateDocument(tabId);
}
await eda.dmt_EditorControl.waitForDocumentReady(targetUuid, 10000);

let bom = null;
for (let attempt = 1; attempt <= 3 && !bom; attempt++) {
  bom = await eda.sch_ManufactureData.getBomFile(
    'easybom-jiaohua',
    'csv',
    undefined,
    [{ property: 'Add into BOM', includeValue: 'yes' }]
  );
  if (!bom) await new Promise(resolve => setTimeout(resolve, 500));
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
  ready: true,
  tabId,
  fileName: bom.name,
  size: bom.size,
  saved,
  textLength: text.length,
  preview: text.slice(0, 1500),
};
