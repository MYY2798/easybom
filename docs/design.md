# EasyBOM 设计方案

## 1. 目标

在不重复实现嘉立创 EDA 原生 BOM 导出、合并、价格库存与商城下单的前提下，补齐工程核对、多板汇总、改版对比与采购报告能力。

工作流：

```
EDA 工程 / BOM 文件
  -> 解析与字段归一
  -> 规则审计（分级问题）
  -> 多板汇总 / 版本对比
  -> 生成采购核对表与中文报告
```

## 2. 模块划分

| 模块 | 职责 |
|---|---|
| `easybom.io` | 读取 CSV / XLSX，识别常见表头，归一为内部字段 |
| `easybom.model` | `BomItem` 数据模型：位号、备注/型号、值、封装、制造商、制造商料号、供应商料号、数量、分类、单价 |
| `easybom.rules` | 审计规则：缺字段、重复位号、位号跳号/前缀不符/格式非法、数量异常、数量与位号数不一致、占位料号、Comment/Value 不一致（电阻电容单位/数码法等价归一）、料号缺失、同料号重复行与封装族冲突、封装族与器件类别矛盾 |
| `easybom.summary` | 多板归并、分类统计、成本汇总、缺料预警 |
| `easybom.diff` | 两版 BOM 差异：新增、删除、改值、改封装、改料号、数量变化 |
| `easybom.report` | 输出 Markdown / HTML / CSV 采购核对表 |
| `easybom.cli` | 命令行入口：`audit` / `merge` / `diff` / `checklist` |
| `easybom.bridge` | EDA CLI / `.eprj3` 接入：会话复用与回收、跨页遍历导出、跨页去重合并 |
| `easybom.ai` | 可选大模型解读适配器；未配置密钥时回退本地规则建议，不阻塞主流程 |
| `easybom.supplier` | 供应链数据接入层：`SupplierProvider` 协议 + `NullProvider`（默认，不联网）+ `CatalogProvider`（本地 JSON，格式同接口）；接入商城接口只需实现 `lookup()` |

## 3. 内部归一字段

| 内部字段 | 说明 | 常见原生表头 |
|---|---|---|
| `designator` | 位号 | 位号、Designator、Comment 旁位号 |
| `comment` | 备注/型号 | Comment、备注、注释 |
| `value` | 参数值 | 值、Value、型号 |
| `footprint` | 封装 | 封装、Footprint、Package |
| `manufacturer` | 制造商 | 制造商、Manufacturer |
| `mpn` | 制造商料号 | 料号、Manufacturer Part、MPN、Part Number |
| `supplier_pn` | 供应商料号 | Supplier Part、供应商料号、LCSC |
| `quantity` | 数量 | 数量、Quantity、Qty |
| `category` | 分类 | 分类、Category |
| `unit_price` | 单价 | 单价、Price |

## 4. 审计规则分级

- **Error（必须处理）**：位号重复（`duplicate_designator`）、数量为空或非正数（`quantity_invalid`）、料号/供应商料号/参数/名称全部缺失导致无法采购（`missing_purchase_info`）；
- **Warning（建议确认）**：占位料号未回填、缺制造商料号、缺封装、缺参数值、Comment 与 Value 不一致、位号跳号、数量与位号个数不一致（`quantity_ref_mismatch`）、数量列填了内容但解析不出数字（`quantity_unparseable`）、同料号挂到不同封装族（`mpn_conflict`）、封装族与器件类别矛盾（`footprint_category_mismatch`）、位号格式非法（`invalid_designator`）；
- **Info（提示）**：缺供应商料号、未识别分类、位号前缀与器件分类不符（`designator_prefix_mismatch`）、相同料号/参数/封装可合并多行（`duplicate_part_row`）。

每条问题记录：级别、规则名、涉及位号/行号、问题描述、规则兜底建议；接入大模型后由模型在报告末尾逐条归纳整改建议，未接入时回退本地规则摘要。

### 4.1 两层审计结构

审计分两层，互不阻塞：

1. **离线规则层（始终运行）**：不依赖任何外部服务，18 条规则只读 BOM 文本；
2. **供应链校验层（默认关闭）**：接入数据源（商城接口或本地目录）后追加 8 条规则——料号查不到、EOL/NRND、库存不足、单一来源、官方封装与 BOM 不一致、低于起订量、无价格、非 RoHS。接口未提供的字段留空即跳过，**不把"未知"当"有问题"**。

`audit_items(items, provider=None)` 的 `provider` 不传时走 `NullProvider`，结果与接入前完全一致；报告会标注「供应链校验：未启用/已启用」及核对料号数，避免读者误以为已核过库存与停产状态。

### 4.2 暂不纳入离线规则的判断

以下问题受 BOM 数据边界或外部依赖限制，不硬造规则，列入后续路线：

- **极性器件缺极性标注**：极性是符号/封装属性，BOM 导出列里没有极性字段，离线无法判断是否漏标；
- **耐压/精度/功率等级缺失**：真实板上大量阻容只写容值/阻值，耐压与精度携带在料号或封装里，逐行强提示会产生大量误报；
- **net 级原理图一致性**：BOM 不含网络连接关系，短路/悬空/上拉缺失等需 EDA 开放网络数据；
- **料号真实性、库存、价格与生命周期**：依赖官方商城接口，不做本地猜测。

## 5. 案例规划

1. 正常干净板：展示无异常时的报告；
2. 有真实问题板：展示缺字段/命名不一致等规则命中；
3. 改版对比板：旧备份与新版差异；
4. 可选开源丰富板：扩大器件覆盖面。

## 6. 风险与边界

- 表头命名可能随 EDA 版本变化，解析层需做别名映射与未知表头提示；
- 价格/库存联网查询不作为主流程依赖；
- 不自动写回 EDA，所有产物为只读分析结果；
- 旧 `.eprj/.epro` 工程需在新版 EDA 中另存为 `.eprj3` 后再对接 CLI。
