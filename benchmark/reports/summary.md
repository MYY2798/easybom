# EasyBOM Benchmark 评测报告

- 数据集：`benchmark/datasets`
- 工具版本：0.5.3（规则集 v1.3.0）
- 生成时间：2026-12-16 19:53:58
- 案例：7/7 成功，错误 0；总耗时 1351.0 ms，平均 187.7 ms/案例

## 总览

| 范围 | TP | FP | FN | 精确率 | 召回率 | F1 |
|---|---:|---:|---:|---:|---:|---:|
| 全部案例 | 40 | 0 | 0 | N/A | 100.00% | N/A |
| injected（5 例） | 34 | 0 | 0 | N/A | 100.00% | N/A |
| regression（2 例） | 6 | 0 | 0 | 100.00% | 100.00% | 100.00% |

- 已接受例外：0 条；未审核命中：86 条；不参与评分：233 条

## 按规则

| 规则 | 规则名 | 级别 | TP | FP | FN | 精确率 | 召回率 | F1 |
|---|---|---|---:|---:|---:|---:|---:|---:|
| `alternative_missing_condition` | 替代料缺批准条件 | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `assembly_qty_mismatch` | assembly_qty_mismatch | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `bom_missing_in_cpl` | bom_missing_in_cpl | Error | 2 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `comment_value_mismatch` | 备注与参数值不一致 | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `cpl_missing_in_bom` | cpl_missing_in_bom | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `designator_gap` | 位号跳号 | Info | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `designator_prefix_mismatch` | 位号前缀与类别不符 | Info | 2 | 0 | 0 | N/A | 100.00% | N/A |
| `dnp_marked` | 禁贴或选装器件 | Info | 1 | 0 | 0 | N/A | 100.00% | N/A |
| `duplicate_designator` | 位号重复 | Error | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `duplicate_part_row` | 重复物料行 | Info | 3 | 0 | 0 | N/A | 100.00% | N/A |
| `footprint_category_mismatch` | 封装与器件类别矛盾 | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `invalid_designator` | 位号格式非法 | Warning | 2 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `invalid_layer` | invalid_layer | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `invalid_rotation` | invalid_rotation | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `missing_category` | 缺少分类 | Info | 2 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `missing_footprint` | 缺少封装 | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `missing_manufacturer_pn` | 缺少制造商料号 | Info | 1 | 0 | 0 | N/A | 100.00% | N/A |
| `missing_purchase_info` | 缺少采购信息 | Error | 2 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `missing_supplier_pn` | 缺少供应商料号 | Info | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `missing_value` | 缺少参数值 | Warning | 1 | 0 | 0 | N/A | 100.00% | N/A |
| `mpn_conflict` | 同料号封装冲突 | Warning | 2 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `mpn_series_only` | 料号疑似系列名 | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `param_spec_missing` | 关键参数不完整 | Info | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `polarity_note_missing` | 极性方向未注明 | Info | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `purchase_key_missing` | 没有任何可采购料号 | Warning | 1 | 0 | 0 | N/A | 100.00% | N/A |
| `quantity_invalid` | 数量非法 | Error | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `quantity_ref_mismatch` | 数量与位号数不一致 | Warning | 3 | 0 | 0 | N/A | 100.00% | N/A |
| `quantity_unparseable` | 数量无法识别 | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `unresolved_placeholder` | 料号未回填 | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |
| `zero_qty_unmarked` | 零数量未标注状态 | Warning | 1 | 0 | 0 | 100.00% | 100.00% | 100.00% |

## 案例明细

| 案例 | 类型 | 状态 | 行数 | TP | FP | FN | 未审核 | 耗时 ms |
|---|---|---|---:|---:|---:|---:|---:|---:|
| INJ-board1 | injected | scored | 16 | 13 | 0 | 0 | 2 | 707.3 |
| INJ-board2 | injected | scored | 78 | 7 | 0 | 0 | 13 | 114.3 |
| INJ-board3 | injected | scored | 133 | 5 | 0 | 0 | 4 | 107.1 |
| INJ-board4 | injected | scored | 194 | 5 | 0 | 0 | 9 | 146.2 |
| INJ-board5 | injected | scored | 318 | 4 | 0 | 0 | 58 | 212.3 |
| REG-cpl-clean | regression | scored | 5 | 0 | 0 | 0 | 0 | 13.9 |
| REG-cpl-mismatch | regression | scored | 5 | 6 | 0 | 0 | 0 | 12.7 |

> 说明：未完成人工全量标注的案例，未知命中记为“未审核”而不计作误报；真实工程准确率/误报率需在人工标注后才能发布。
