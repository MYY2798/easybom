# 真实工程人工标注案例

此目录用于存放经过**人工独立复核**的真实工程案例，不造假、不预填结果。

每个案例建议目录：

```text
EB-0001/
  case.json          # dataset_type: real_annotated, annotation_complete: true/false
  annotations.json   # findings: confirmed_defect / confirmed_clean / accepted_exception / false_positive / unknown / not_applicable
  bom.csv 或 bom.xlsx
  cpl.csv（可选）
  catalog.json（可选）
```

标注要求：

- 不能只确认 EasyBOM 已报告的问题，应独立检查完整工程，否则无法计算召回率；
- 尚未完整标注时把 `annotation_complete` 设为 `false`，评测器会把未知命中记为“未审核”，不当作误报；
- 涉及用户/企业工程、采购价格或供应商信息时不要提交到公开仓库，只提交脱敏案例与统计结果；
- 真实工程未完成人工标注前，不发布整体准确率/误报率数字。

案例格式与指标见 `benchmark/README.md`。
