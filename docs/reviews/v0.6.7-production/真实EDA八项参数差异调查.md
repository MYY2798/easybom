# 真实 EDA 八项参数差异调查（P1-01）

## 1. 调查对象与数据来源

- 工程：真实嘉立创 EDA 专业版 V4.1.128 浇花工程只读样例（仅读取副本/导出快照，未修改原工程）。
- 真实 EDA 原始 BOM：`output/v067_production/manual_gui/test_files/base_bom.csv`（SHA256 `20a9ca25428ad036ed801463b1ec07f0f5629ccb582f354acecb7b725f2e791c`）。
- 真实 EDA 工程快照：`output/v067_production/manual_gui/test_files/base_snapshot.json`（SHA256 `a01eeb36346dbbca9263e3f51cd09ce8ca0571d11e1ac28322d3825aeb9babb7`）。
- 基线提交：`2548ccff5d3556fd73375a049162756841978526`（分支 `fix/v0.6.7-core-correctness`）；本轮是在该基线上的工作区修改。
- 数据完整字段见同目录 `真实EDA八项参数差异调查.csv`；没有用 `control_clean_bom.csv` 替换真实工程 BOM。

> 字段可得性说明：当前扩展快照组件只导出 `value / footprint / mpn / manufacturer / supplier_pn / otherProperty`，未单独导出“原理图原始 Comment”和“器件名称”字段。调查表对该两项明确标注快照未导出；器件名称列优先取 `otherProperty.LCSC Part Name`，规格参数列取 `otherProperty.Description` / `Supplier Footprint` 原文，不用推断文本补空。

## 2. 结论汇总

八项均不是可确认的真实物料参数冲突（`REAL_MISMATCH = 0`），全部由 **BOM `Value` 列显式存在但为空时旧解析器回退 `Comment`** 引发；其中六项是字段映射/语义层错误，两项信息不足。

| 位号 | BOM 行(No.) | 原理图 Value（原文） | BOM Value 原文 | 旧回退值（Comment） | 分类 | 结论摘要 |
| --- | --- | --- | --- | --- | --- | --- |
| C1 | 8 | `100nF(104)0.1uF ±20% 50v` | `Value=""` | `Value=""（列存在但为空）；Comment="CC1H104MC1FD3F6C10SA"` | FIELD_MAPPING_ERROR | Comment 是制造商料号 CC1H104MC1FD3F6C10SA，不是容值参数；MPN/供应商料号与原理图一致 |
| C2 | 8 | `100nF(104)0.1uF ±20% 50v` | `Value=""` | `Value=""（列存在但为空）；Comment="CC1H104MC1FD3F6C10SA"` | FIELD_MAPPING_ERROR | Comment 是制造商料号 CC1H104MC1FD3F6C10SA，不是容值参数；MPN/供应商料号与原理图一致 |
| H1 | 15 | `HDR-F_2.54_1x2P` | `Value=""` | `Value=""（列存在但为空）；Comment="2.54-1*2P母"` | FIELD_MAPPING_ERROR | Comment 是连接器 MPN/规格文本，原理图 Value 是符号名，不同语义层 |
| H2 | 15 | `HDR-F_2.54_1x2P` | `Value=""` | `Value=""（列存在但为空）；Comment="2.54-1*2P母"` | FIELD_MAPPING_ERROR | Comment 是连接器 MPN/规格文本，原理图 Value 是符号名，不同语义层 |
| P | 9 | `DC电源插座 内径:1.3mm 外径:4.2mm` | `Value=""` | `Value=""（列存在但为空）；Comment="DC-002-2.0A-1.3"` | FIELD_MAPPING_ERROR | Comment 是料号 DC-002-2.0A-1.3，原理图 Value 是带尺寸的品类描述 |
| Q1 | 1 | `S8550_TO_PNP` | `Value=""` | `Value=""（列存在但为空）；Comment="{Manufacturer Part!}"` | INSUFFICIENT_DATA | Comment 是未解析占位符 {Manufacturer Part!}，MPN/供应商均空，无法确认参数 |
| Q2 | 1 | `S8550_TO_PNP` | `Value=""` | `Value=""（列存在但为空）；Comment="{Manufacturer Part!}"` | INSUFFICIENT_DATA | Comment 是未解析占位符 {Manufacturer Part!}，MPN/供应商均空，无法确认参数 |
| SW1 | 4 | `按键开关   7*7插件自锁 蓝白黑` | `Value=""` | `Value=""（列存在但为空）；Comment="XKB7070-Z"` | FIELD_MAPPING_ERROR | Comment 是开关 MPN XKB7070-Z，原理图 Value 是中文品类/规格描述 |

- 分类计数：`FIELD_MAPPING_ERROR = 6`（C1、C2、H1、H2、P、SW1）；`INSUFFICIENT_DATA = 2`（Q1、Q2）；`REAL_MISMATCH = 0`；`EQUIVALENT = 0`；`NON_PARAMETER_TEXT = 0`（连接器/开关的文本属性差异属于字段映射下的次生表现，主分类按直接根因记为 `FIELD_MAPPING_ERROR`）；`UNRESOLVED = 0`。
- 五条相关 BOM 行覆盖八个位号：No.1(Q1,Q2)、No.4(SW1)、No.8(C1,C2)、No.9(P)、No.15(H1,H2)。

## 3. 旧实现触发机制与证据

1. 旧 `instances.build_instance_index()` 用 `raw_value or comment_value` 构造 `bom.value`；当 BOM 显式存在 `Value` 列但单元格为空时，`raw_value` 为空，于是 `Comment` 被当作器件值。
2. `consistency.py` 的 `schematic_bom_value_mismatch` 直接用 `bom.value` 与原理图 `value` 归一化比较；上述八项的 `Comment` 实际是料号、品类文本或占位符，并非与原理图 Value 同层参数，因而产生八项 Error。
3. 例：C1/C2 的原理图 Value 为 `100nF(104)0.1uF ±20% 50v`，而 BOM `Value=""`、`Comment=MPN=CC1H104MC1FD3F6C10SA`；MPN 与原理图 `mpn`、供应商料号 `C5375966` 完全一致，说明物料身份可对应，仅 BOM Value 未填。
4. 例：Q1/Q2 的 Comment 为 `{Manufacturer Part!}`，MPN、制造商、供应商料号均为空；快照原理图 Value 为 `S8550_TO_PNP`、封装 `S8550P_TO-92`。这是未解析模板占位符与缺失数据，既不能算参数一致，也不能推断为真实参数冲突。

## 4. 本轮处理策略与代码改动

- `easybom/instances.py`：在实例索引的 BOM 记录中新增 `valueRaw`、`valueSource`、`valueExplicitBlank`；只在检测到 BOM 显式存在 `Value/值` 表头且该单元格为空、同时又有 Comment 回退时置 `valueExplicitBlank=true`。
- `easybom/consistency.py`：`schematic_bom_value_mismatch` 对 `valueExplicitBlank=true` 的位号跳过参数比较，并把位号汇总到输出字段 `bomValueBlankDesignators`（真实工程共 16 个位号，其中八项是本报告的旧误报对象，另八项旧回退值恰好与原理图 Value 相同）。规则本身保留，未删除规则、未把任何 Error 批量改为 Warning。
- 非显式空值场景保持判定：BOM Value 非空且与原理图不同仍触发 `schematic_bom_value_mismatch` Error；历史 BOM 没有 `Value` 列时仍按既有逻辑使用 Comment 作为值来源并比较（由自动化测试锁定）。
- 该策略避免把“BOM Value 缺失”伪装成“参数一致”：结果保留 `bomValueBlankDesignators` 透明记录，调查表与报告明确指出需在 EDA 中补全 Value 或修正导出字段映射。

## 5. 逐项原始值与 Python 解析结果

### C1（No.8，数量 2，FIELD_MAPPING_ERROR）
- 原理图原始 Value：`100nF(104)0.1uF ±20% 50v`
- 原理图原始 Comment：[快照未导出独立 Comment 字段；BOM Comment 见“扩展生成的BOM值”]
- 原理图器件名称：`100nF(104)0.1uF ±20% 50v`
- 原理图规格参数：`otherProperty.Description=""；Supplier Footprint="插件,P=5.08mm"`
- 扩展生成的 BOM 值：Value=""（列存在但为空）；Comment="CC1H104MC1FD3F6C10SA"
- Python 解析后的值：valueRaw=""；valueSource="comment"；valueExplicitBlank=true；bom.value="CC1H104MC1FD3F6C10SA"（回退值，不参与参数比较）
- 封装 / 器件类别：`CAP-TH_L5.8-W2.8` / `电容（classify_bom_item=smt）`
- MPN / 供应商料号：`CC1H104MC1FD3F6C10SA` / `C5375966`
- 归一化比较结果：旧实现：原理图「100nF(104)0.1uF ±20% 50v」 vs BOM 回退值「CC1H104MC1FD3F6C10SA」→ 不一致；新实现：显式空 Value 跳过参数比较并记录 bomValueBlankDesignators
- 规则触发原因：build_instance_index 在显式 Value 列为空时回退到 Comment；该 Comment 是制造商料号 CC1H104MC1FD3F6C10SA，不是容值参数，旧比较把字段映射差异误报成参数冲突
- 分类：`FIELD_MAPPING_ERROR`
- 处理建议：修复数据源字段映射（在 EDA 中补填 BOM Value 或调整导出列映射）；规则不删除，显式空 Value 仅跳过参数比较并保留透明记录

### C2（No.8，数量 2，FIELD_MAPPING_ERROR）
- 原理图原始 Value：`100nF(104)0.1uF ±20% 50v`
- 原理图原始 Comment：[快照未导出独立 Comment 字段；BOM Comment 见“扩展生成的BOM值”]
- 原理图器件名称：`100nF(104)0.1uF ±20% 50v`
- 原理图规格参数：`otherProperty.Description=""；Supplier Footprint="插件,P=5.08mm"`
- 扩展生成的 BOM 值：Value=""（列存在但为空）；Comment="CC1H104MC1FD3F6C10SA"
- Python 解析后的值：valueRaw=""；valueSource="comment"；valueExplicitBlank=true；bom.value="CC1H104MC1FD3F6C10SA"（回退值，不参与参数比较）
- 封装 / 器件类别：`CAP-TH_L5.8-W2.8` / `电容（classify_bom_item=smt）`
- MPN / 供应商料号：`CC1H104MC1FD3F6C10SA` / `C5375966`
- 归一化比较结果：旧实现：原理图「100nF(104)0.1uF ±20% 50v」 vs BOM 回退值「CC1H104MC1FD3F6C10SA」→ 不一致；新实现：显式空 Value 跳过参数比较并记录 bomValueBlankDesignators
- 规则触发原因：build_instance_index 在显式 Value 列为空时回退到 Comment；该 Comment 是制造商料号 CC1H104MC1FD3F6C10SA，不是容值参数，旧比较把字段映射差异误报成参数冲突
- 分类：`FIELD_MAPPING_ERROR`
- 处理建议：修复数据源字段映射（在 EDA 中补填 BOM Value 或调整导出列映射）；规则不删除，显式空 Value 仅跳过参数比较并保留透明记录

### H1（No.15，数量 2，FIELD_MAPPING_ERROR）
- 原理图原始 Value：`HDR-F_2.54_1x2P`
- 原理图原始 Comment：[快照未导出独立 Comment 字段；BOM Comment 见“扩展生成的BOM值”]
- 原理图器件名称：`[快照未导出 LCSC Part Name]`
- 原理图规格参数：`otherProperty.Description=""；Supplier Footprint="插件"`
- 扩展生成的 BOM 值：Value=""（列存在但为空）；Comment="2.54-1*2P母"
- Python 解析后的值：valueRaw=""；valueSource="comment"；valueExplicitBlank=true；bom.value="2.54-1*2P母"（回退值，不参与参数比较）
- 封装 / 器件类别：`HDR-TH_2P-P2.54-V-F` / `连接器/排针（classify_bom_item=smt）`
- MPN / 供应商料号：`2.54-1*2P母` / `C49661`
- 归一化比较结果：旧实现：原理图「HDR-F_2.54_1x2P」 vs BOM 回退值「2.54-1*2P母」→ 不一致；新实现：显式空 Value 跳过参数比较并记录 bomValueBlankDesignators
- 规则触发原因：显式 Value 为空，旧实现回退 Comment；该 Comment 是连接器 MPN/规格描述，而原理图 Value 是器件符号名，两者不是同一语义层的参数文本
- 分类：`FIELD_MAPPING_ERROR`
- 处理建议：修复数据源字段映射；连接器/结构件不使用电阻电容式参数比较，显式空 Value 透明记录为缺失，不伪造一致

### H2（No.15，数量 2，FIELD_MAPPING_ERROR）
- 原理图原始 Value：`HDR-F_2.54_1x2P`
- 原理图原始 Comment：[快照未导出独立 Comment 字段；BOM Comment 见“扩展生成的BOM值”]
- 原理图器件名称：`[快照未导出 LCSC Part Name]`
- 原理图规格参数：`otherProperty.Description=""；Supplier Footprint="插件"`
- 扩展生成的 BOM 值：Value=""（列存在但为空）；Comment="2.54-1*2P母"
- Python 解析后的值：valueRaw=""；valueSource="comment"；valueExplicitBlank=true；bom.value="2.54-1*2P母"（回退值，不参与参数比较）
- 封装 / 器件类别：`HDR-TH_2P-P2.54-V-F` / `连接器/排针（classify_bom_item=smt）`
- MPN / 供应商料号：`2.54-1*2P母` / `C49661`
- 归一化比较结果：旧实现：原理图「HDR-F_2.54_1x2P」 vs BOM 回退值「2.54-1*2P母」→ 不一致；新实现：显式空 Value 跳过参数比较并记录 bomValueBlankDesignators
- 规则触发原因：显式 Value 为空，旧实现回退 Comment；该 Comment 是连接器 MPN/规格描述，而原理图 Value 是器件符号名，两者不是同一语义层的参数文本
- 分类：`FIELD_MAPPING_ERROR`
- 处理建议：修复数据源字段映射；连接器/结构件不使用电阻电容式参数比较，显式空 Value 透明记录为缺失，不伪造一致

### P（No.9，数量 1，FIELD_MAPPING_ERROR）
- 原理图原始 Value：`DC电源插座 内径:1.3mm 外径:4.2mm`
- 原理图原始 Comment：[快照未导出独立 Comment 字段；BOM Comment 见“扩展生成的BOM值”]
- 原理图器件名称：`DC电源插座 内径:1.3mm 外径:4.2mm`
- 原理图规格参数：`otherProperty.Description="连接器类型:DC电源插座;触点内径:1.3mm;触点外径:4.2mm;额定电流:2A;额定电压:24V;触头材质:黄铜;工作温度范围:-20℃~+70℃;焊接温度(最大值):260℃;"；Supplier Footprint="插件"`
- 扩展生成的 BOM 值：Value=""（列存在但为空）；Comment="DC-002-2.0A-1.3"
- Python 解析后的值：valueRaw=""；valueSource="comment"；valueExplicitBlank=true；bom.value="DC-002-2.0A-1.3"（回退值，不参与参数比较）
- 封装 / 器件类别：`DC-IN-TH_DC-002-2.0A-1.3` / `电源接口（classify_bom_item=smt）`
- MPN / 供应商料号：`DC-002-2.0A-1.3` / `C381119`
- 归一化比较结果：旧实现：原理图「DC电源插座 内径:1.3mm 外径:4.2mm」 vs BOM 回退值「DC-002-2.0A-1.3」→ 不一致；新实现：显式空 Value 跳过参数比较并记录 bomValueBlankDesignators
- 规则触发原因：显式 Value 为空，旧实现回退 Comment；Comment 是料号 DC-002-2.0A-1.3，原理图 Value 是带尺寸的类别描述，非同一参数表达
- 分类：`FIELD_MAPPING_ERROR`
- 处理建议：修复数据源字段映射；该连接器使用原理图规格参数 + MPN/供应商料号核对，不将类别描述与料号直接做参数比较

### Q1（No.1，数量 2，INSUFFICIENT_DATA）
- 原理图原始 Value：`S8550_TO_PNP`
- 原理图原始 Comment：[快照未导出独立 Comment 字段；BOM Comment 见“扩展生成的BOM值”]
- 原理图器件名称：`[快照未导出 LCSC Part Name]`
- 原理图规格参数：`otherProperty.Description=""；Supplier Footprint="TO-92"`
- 扩展生成的 BOM 值：Value=""（列存在但为空）；Comment="{Manufacturer Part!}"
- Python 解析后的值：valueRaw=""；valueSource="comment"；valueExplicitBlank=true；bom.value="{Manufacturer Part!}"（回退值，不参与参数比较）
- 封装 / 器件类别：`S8550P_TO-92` / `三极管（classify_bom_item=smt）`
- MPN / 供应商料号：`（空）` / `（空）`
- 归一化比较结果：旧实现：原理图「S8550_TO_PNP」 vs BOM 回退值「{Manufacturer Part!}」→ 不一致；新实现：显式空 Value 跳过参数比较并记录 bomValueBlankDesignators
- 规则触发原因：Comment 含未解析模板占位符 {Manufacturer Part!}，且 MPN、制造商、供应商料号均为空；旧实现仍将占位符当成 BOM 参数值与原理图 Value 比较
- 分类：`INSUFFICIENT_DATA`
- 处理建议：信息不足，需在 EDA 中补全 Manufacturer Part/Value 后人工确认；不得从 S8550_TO_PNP 推断实际采购型号或擅自判定一致

### Q2（No.1，数量 2，INSUFFICIENT_DATA）
- 原理图原始 Value：`S8550_TO_PNP`
- 原理图原始 Comment：[快照未导出独立 Comment 字段；BOM Comment 见“扩展生成的BOM值”]
- 原理图器件名称：`[快照未导出 LCSC Part Name]`
- 原理图规格参数：`otherProperty.Description=""；Supplier Footprint="TO-92"`
- 扩展生成的 BOM 值：Value=""（列存在但为空）；Comment="{Manufacturer Part!}"
- Python 解析后的值：valueRaw=""；valueSource="comment"；valueExplicitBlank=true；bom.value="{Manufacturer Part!}"（回退值，不参与参数比较）
- 封装 / 器件类别：`S8550P_TO-92` / `三极管（classify_bom_item=smt）`
- MPN / 供应商料号：`（空）` / `（空）`
- 归一化比较结果：旧实现：原理图「S8550_TO_PNP」 vs BOM 回退值「{Manufacturer Part!}」→ 不一致；新实现：显式空 Value 跳过参数比较并记录 bomValueBlankDesignators
- 规则触发原因：Comment 含未解析模板占位符 {Manufacturer Part!}，且 MPN、制造商、供应商料号均为空；旧实现仍将占位符当成 BOM 参数值与原理图 Value 比较
- 分类：`INSUFFICIENT_DATA`
- 处理建议：信息不足，需在 EDA 中补全 Manufacturer Part/Value 后人工确认；不得从 S8550_TO_PNP 推断实际采购型号或擅自判定一致

### SW1（No.4，数量 1，FIELD_MAPPING_ERROR）
- 原理图原始 Value：`按键开关   7*7插件自锁 蓝白黑`
- 原理图原始 Comment：[快照未导出独立 Comment 字段；BOM Comment 见“扩展生成的BOM值”]
- 原理图器件名称：`按键开关   7*7插件自锁 蓝白黑`
- 原理图规格参数：`otherProperty.Description="触点电流:100mA;额定电压 (AC):250V;额定电压 (DC):30V;绝缘电阻:100MΩ;安装方式:直插;自锁/无锁:自锁;按键形状:矩形按钮;按键/盖帽颜色:蓝色;带灯:无;引脚样式:PC引脚;作用力:160gf@±80gf;防护等级:-;工作温度:-15℃~+55℃;机械寿命:100000;"；Supplier Footprint="插件"`
- 扩展生成的 BOM 值：Value=""（列存在但为空）；Comment="XKB7070-Z"
- Python 解析后的值：valueRaw=""；valueSource="comment"；valueExplicitBlank=true；bom.value="XKB7070-Z"（回退值，不参与参数比较）
- 封装 / 器件类别：`SW-TH_6P-L7.0-W7.0-P2.00` / `按键/开关（classify_bom_item=smt）`
- MPN / 供应商料号：`XKB7070-Z` / `C318863`
- 归一化比较结果：旧实现：原理图「按键开关   7*7插件自锁 蓝白黑」 vs BOM 回退值「XKB7070-Z」→ 不一致；新实现：显式空 Value 跳过参数比较并记录 bomValueBlankDesignators
- 规则触发原因：显式 Value 为空，旧实现回退 Comment；Comment 是开关 MPN XKB7070-Z，原理图 Value 是中文品类描述，属于字段语义不同导致的伪参数冲突
- 分类：`FIELD_MAPPING_ERROR`
- 处理建议：修复数据源字段映射；开关属非参数类文本/规格属性核对，补填 BOM Value 或使用 MPN/规格参数链路，不直接比较两类文本

## 6. 复现与验证

- 调查数据来自真实 EDA 夹具 `base_bom.csv` + `base_snapshot.json`；当前修复后的解析/规则结果：`schematic_bom_value_mismatch` findings 为 0，`bomValueBlankDesignators` 包含 16 个位号（含本报告八项）。
- 自动化回归：`tests/test_p1_01_bom_value_mapping.py`（真实工程夹具 + 显式空 Value + 非空冲突 + 无 Value 列旧 BOM 四类场景）。
- 结论边界：本调查未修改原 EDA 工程，也未修改 `base_bom.csv`/`base_snapshot.json`；真实 EDA 工厂数据缺失字段仍需在 EDA 工程侧补全后才能作为完备参数数据使用。
