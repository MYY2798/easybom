// EasyBOM EDA CLI 探活脚本：只读取工程信息，不写回 EDA。
const result = {
  edaKeys: Object.keys(eda)
    .filter(k => /sch|dmt|editor|component|manufacture|project|library/i.test(k))
    .sort(),
  hasEditorControl: !!eda.dmt_EditorControl,
  editorControlKeys: eda.dmt_EditorControl ? Object.keys(eda.dmt_EditorControl) : [],
  activeDocument: null,
};

try {
  const ed = eda.dmt_EditorControl && eda.dmt_EditorControl.activeDocument;
  if (ed) {
    result.activeDocument = {
      title: ed.title,
      uuid: ed.uuid,
      docType: ed.docType,
      keys: Object.keys(ed).slice(0, 40),
    };
  }
} catch (e) {
  result.activeDocument = String(e && e.stack || e);
}

return result;
