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
| `easybom.rules` | 审计规则：缺字段、重复位号、位号跳号/前缀不符/格式非法、数量异常、数量与位号数不一致、占位料号、Comment/Value 不一致（电阻电容单位/数码法等价归一）、料号缺失、同料号重复行与封装族冲突、封装族与器件类别矛盾、DNP/选装变体识别、零数量未标注、替代料缺批准条件、关键参数完整性、极性方向提示、系列名料号识别；规则键、级别、中文名与建议动作登记在 `RULESET_LEVELS` / `RULE_TITLES` / `RULE_ACTIONS` |
| `easybom.summary` | 多板归并、分类统计、成本汇总、缺料预警 |
| `easybom.diff` | 两版 BOM 差异：新增、删除、改值、改封装、改料号、数量变化；变更按高/中/提示分级 |
| `easybom.report` | 输出 Markdown / Word / HTML 审计、汇总、对比报告，含来源追踪段与风险分级小节 |
| `easybom.checklist` | 采购核对表 CSV：按核对动作排列列序，中文规则名 + 建议动作，空值统一占位符 |
| `easybom.cli` | 命令行入口：`audit` / `merge` / `diff` / `checklist` / `audit-project` |
| `easybom.bridge` | EDA CLI / `.eprj3` 接入：会话复用与回收、跨页遍历导出、跨页去重合并 |
| `easybom.ai` | 可选大模型复核适配器；规则引擎定级为准，模型复核规则结果并在问题相关物料行上补充待核对线索，不新增定级；未配置密钥时回退本地规则建议，不阻塞主流程 |
| `easybom.aitable` | 把模型返回的「结论概览 + Markdown 表格」切成文字段与表格段，供 Markdown/Word/HTML 三种报告分别渲染，避免三处各写一遍解析 |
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

### 3.1 器件分类家族与子类

分类由「位号前缀 + 备注/参数/封装关键词」推断：前缀只能定位到父类，子类由文本关键词识别。规则判断按家族集合包含；封装族、位号前缀矛盾比对前，子类先经 `base_category` 归一到父类，避免同族父子类误报不符。四类按「是否触发不同审计结论」细分：

| 家族 | 父类 | 子类 | 拆分依据（不同审计结论） |
|---|---|---|---|
| 电容 | 电容 | 铝电解电容、钽电容、薄膜电容 | 电解/钽有极性，反接会损坏；薄膜(CBB)与普通陶瓷 MLCC 无极性 |
| 二极管 | 二极管 | TVS/ESD 保护管、压敏电阻 | TVS 有极性保护件；压敏无极性；保护件缺失属设计缺陷 |
| 三极管 | 三极管 | MOSFET 场效应管、IGBT/可控硅 | 功率等级与驱动要求不同 |
| 保险丝 | 保险丝 | 自恢复保险丝 | 一次性熔断 vs 自恢复(PTC)，保护特性不同 |

不拆：电源管理 IC 的 LDO / DC-DC / AC-DC / PMIC / 电池管理等细分，对 BOM 审计同属「集成电路/模块」，拆开不产生新的审计结论。

## 4. 审计规则分级

- **Error（必须处理，3 条）**：位号重复（`duplicate_designator`，多板/多页下的判定边界见 4.3）、数量为负（`quantity_invalid`）、料号/供应商料号/参数/名称全部缺失导致无法采购（`missing_purchase_info`）；
- **Warning（建议确认，13 条）**：占位料号未回填（`unresolved_placeholder`）、没有任何可采购料号（`purchase_key_missing`，既无制造商料号也无供应商编号）、缺封装（`missing_footprint`）、缺参数值（`missing_value`）、Comment 与 Value 不一致（`comment_value_mismatch`）、数量与位号个数不一致（`quantity_ref_mismatch`）、数量列填了内容但解析不出数字（`quantity_unparseable`）、同料号挂到不同封装族（`mpn_conflict`）、封装族与器件类别矛盾（`footprint_category_mismatch`）、位号格式非法（`invalid_designator`）、零数量未标注 DNP/选装（`zero_qty_unmarked`）、替代料缺批准状态与适用条件（`alternative_missing_condition`）、料号疑似只写系列名缺完整后缀（`mpn_series_only`）；
- **Info（提示，9 条）**：单缺制造商料号（`missing_manufacturer_pn`，已有供应商编号可下单）、缺供应商料号（`missing_supplier_pn`）、未识别分类（`missing_category`）、位号前缀与器件分类不符（`designator_prefix_mismatch`）、位号跳号（`designator_gap`）、相同料号/参数/封装可合并多行（`duplicate_part_row`）、已标注 DNP/选装的装配变体（`dnp_marked`）、阻容/继电器/蜂鸣器关键参数不完整（`param_spec_missing`）、极性器件未注明方向（`polarity_note_missing`，按板汇总一条）。

每条问题记录：级别、规则名、涉及位号/行号、问题描述、规则兜底建议；接入大模型后由模型在报告末尾复核规则命中项、逐条给整改动作，并在问题相关物料行上列出补充观察（仅作待人工核对线索，不作定级），未接入时回退本地规则摘要。

规则集带版本号（`RULESET_VERSION`），各级别条数由登记表实时计算，写进报告的来源追踪段；每条规则（含 8 条供应链规则）都有中文名（`RULE_TITLES`）和一句建议动作（`RULE_ACTIONS`），供采购核对表使用，报告正文仍保留规则键以便追溯。

### 4.1 两层审计结构

审计分两层，互不阻塞：

1. **离线规则层（始终运行）**：不依赖任何外部服务，25 条规则只读 BOM 文本；
2. **供应链校验层（默认关闭）**：接入数据源（商城接口或本地目录）后追加 8 条规则——料号查不到、EOL/NRND、库存不足、单一来源、官方封装与 BOM 不一致、低于起订量、无价格、非 RoHS。接口未提供的字段留空即跳过，**不把"未知"当"有问题"**。

`audit_items(items, provider=None)` 的 `provider` 不传时走 `NullProvider`，结果与接入前完全一致；报告会标注「供应链校验：未启用/已启用」及核对料号数，避免读者误以为已核过库存与停产状态。

### 4.2 数据边界与 CLI 实测可达性

当前 BOM 审计主链路只读 `eda.sch_ManufactureData.getBomFile` 导出的原理图制造表。2026-12 用真实浇花样例工程对 EDA CLI 接口做了一轮只读探测（未回写工程），按数据可达性分三类：

**A. CLI 已开放、字段齐备（后续可在 bridge 层补读取，不依赖联网）**

- **net 连接关系**：`sch_Netlist.getNetlist()` 返回网络表 JSON，`components[].pinInfoMap` 按引脚号给出网络名，`net` 为空即未连接；`sch_PrimitiveWire.getAll()` 导线带 `net`；PCB 器件 `pads[{padNumber, net}]` 带焊盘号与网络。可落地：悬空/未连接引脚提示、原理图与 PCB 位号对照（漏装/多装）。
- **器件额定参数**：网络表 `props` 与 PCB `otherProperty` 带额定电流、额定/工作电压、工作温度、封装、MPN、供应商、datasheet。可回填到物料行，让参数完整性规则拿到更全字段；但“额定值是否满足本板工况”仍不在本地判定。
- **贴片坐标 / 层别 / 角度**：先按 PCB 页 `uuid` 激活 PCB 文档，`pcb_ManufactureData.getPickAndPlaceFile` 可导出坐标 CSV（Designator/Device/Footprint/Mid X/Y/Ref/Pad/Pins/Layer/Rotation/SMD/Value/Supplier/Datasheet）；`pcb_PrimitiveComponent.getAll()` 带 `layer/x/y/rotation/footprint`。可落地：位号在 PCB 缺失/多余、SMD 标志与封装族对照。
- **焊盘**：`pcb_PrimitivePad.getAll()` 带焊盘号、坐标、安装孔、金属化、焊盘类型、钢网扩展量。可核对焊盘数与封装引脚数是否一致。

**B. CLI 能读到基础数据，但需库几何解析（远期，误报风险高，不纳入保底）**

- **极性方向与 Pin1 映射**：引脚号、器件 `rotation/mirror`、坐标均可读；但二极管/电解电容符号的极性箭头、封装 Pin1 朝向，需解析 `lib_Symbol.getGeometry` / `lib_Footprint.getGeometry`，几何解析成本与误报风险高，竞赛阶段不硬做。离线只保留 BOM 文本缺极性方向时的 `polarity_note_missing` 提示。

**C. CLI 与本地均拿不到，维持外部依赖或仿真范畴**

- **库存、价格、生命周期/EOL**：必须走官方商城接口，凭证未开通前本地不猜测；
- **降额/功率/温度裕量是否满足工况**：需工况与功耗数据，属仿真范畴；CLI 只能读到器件额定值，不能判定“够不够用”；
- **多份 Gerber / 钢网版本一致性**：可导出 Gerber、可读焊盘钢网扩展字段，但跨版本几何比对价值低、工作量大，不做；
- **ERC 短路/开路判定**：网络表能看到连接关系，但 ERC 规则校验接口 CLI 未暴露，不本地推断。

**D. CLI 写回能力探测（2026-12-15 只读枚举方法名，未回写工程）**

CLI 命名空间下存在写回 RPC 通道，但竞赛保底链路仍保持只读，写回仅作为远期研究项：

- **已见到的写回入口**：`dmt_Project.createProject/openProject/copyProject`、`dmt_Schematic.createSchematic/createSchematicPage`、`dmt_Board.createBoard`、`sch_PrimitiveComponent.create/modify/delete`、`sch_PrimitiveWire.create`、`lib_Device.search/getByLcscIds`、`sys_FileManager.importProjectByProjectFile`。
- **实测限制**：
  - `lib_Device.batchSearchDevices` 在 CLI 直接抛 `UNSUPPORTED: ... unavailable in cli`，批量取库器件不可用，只能单条检索；
  - `sys_FileSystem` 的 `saveFileToFileSystem/readFileFromFileSystem/getProjectsPaths` 受 `extensionUuid` 与外部交互白名单门控，CLI 下工程目录直读直写不一定放开；
  - `sch_PrimitiveComponent.create` 的位号/坐标/旋转/镜像/属性/入 BOM/入 PCB 等参数尚未逐项实测；脚本生成大板需逐个取库器件、摆放、连线，批量链路受限；
  - `importProjectByProjectFile` 可承接已有工程包，但工程包本身仍需先从平台下载（登录态）或在 GUI 另存，CLI 不能凭空生成完整工程。
- **定位**：不自动摆器件、不自动绕线、不改板；写回能力不纳入本轮交付，样例工程以平台真实包导入或 GUI 另存为主。

### 4.3 位号重复的判定边界：跨板 / 跨页 / 同页

`duplicate_designator` 的语义是「同一个位号在一块板内指向了不同物料」。但 EDA 导出的 BOM 是**整个工程**的，一个工程可能有多块板、每块板又有多张图页，因此"两个 R3"到底算不算问题，取决于它们各自落在什么层级。这一条不写清楚，报告里会出现成片的假 Error。

**三种情形与结论**

| 情形 | 含义 | 判定 | 实测证据（2026-12-15） |
|---|---|---|---|
| 跨板同号 | 同一工程的两块板上都有 `R1` | **不是问题**，位号本就按板独立编号 | S20 键盘工程项目级 BOM 报 196 条 Error，按板拆成 11 块后降为 0 |
| 同板跨页同号 | 同一块板的 A 页、B 页各有一个 `R3`，且物料不同 | **是问题**（Error），一块 PCB 收全部页面的器件，贴片时冲突 | S10 四合一有 17 条：`R3` 在 MCU 页 10Ω、数控电源页 1kΩ；`R108` 在示波器页 1kΩ、万用表页 47kΩ |
| 同板同页同号 | 同一页里放了两个 `R124` | **是问题**（Error），典型重复放置 | S10 万用表页 3 条：`R124` 坐标 (215,200) 与 (155,765)、`R125` (255,200)/(290,765)、`R126` (110,190)/(425,765) |

**实现约束**

1. **导出必须按 board 聚合**：`tools/export_bom_from_primitives.js` 遍历图元时带 `board` 字段，按板分别生成 BOM 文本，返回 `boards[]`。项目级合并表只用于"整包物料总量"这类统计，不用于位号唯一性判定。
2. **同一块板内不得再按页拆分**：把多页各自审计会把"同板跨页同号"这个真冲突直接抹掉（每页内部都不重复，于是永远不报）。页只能作为**定位信息**，用来告诉用户两个 `R3` 分别在哪一页。
3. **判定要能追溯**：报告里这类 Error 附带来源页；核对脚本见 `tools/probe_designator_pages.js`（位号 → 页/值/封装）与 `tools/probe_dup_same_page.js`（同页重号的坐标），便于人工复核是"跨页独立编号"还是"同页重复放置"。

**已知待收窄的一处**：规则目前对**所有**非空位号做唯一性判定，不区分 `NC`（未连接）、`TP`（测试点）、`MH`（安装孔）这类非电气位号。这类位号在同一页里重复出现属于正常设计，但会被判成 Error。S20 主控板剩下的那 1 条 `NC1` 就落在这个区间，需要人工确认是重复放置还是正常的多处未连接位；后续按图元类型过滤（`addIntoBom=false`、非器件符号）后再收窄，本轮先如实保留、在报告里标注待确认，不为了让数字好看而放宽。

**样本覆盖**：20 个开源工程、177 页原理图、按板拆分后 33 块板、1774 条唯一物料，`duplicate_designator` 最终只剩 21 条真实命中（S10 20 条、S20 主控板 `NC1` 1 条），误报清零。

## 5. 报告与核对表设计

### 5.1 来源追踪

审计、汇总、对比三类报告在 Markdown、Word、HTML 三种载体上都标注：生成时间、规则集版本（含各级别条数）、输入文件、模型状态。未配置模型或调用失败时写本地回退状态，该段不省略，便于复核“这份结论是怎么来的”。

### 5.2 改版风险分级

- **高风险**：物料整体删除、封装变化、制造商料号变化；
- **中风险**：参数值变化；数量突变（相对幅度 ≥50% 且绝对差 ≥2）；
- **提示**：新增物料。

报告头部给出三级计数，正文先列「高风险变化」小节，再列增删明细。风险判定只依据 BOM 内可见事实，不写“可能引起短路”这类无依据的电气推断。

### 5.3 采购核对表

列序按核对动作排列：序号 / 位号 / 数量 / 分类 / 参数值 / 封装 / 制造商 / 制造商料号 / 供应商料号 / 最高等级 / 待确认项 / 建议动作 / 原始行号 / 来源文件。等级中文化（错误/警告/提示）；待确认项写「中文名（规则键）」；建议动作与左侧问题一一对应，相同动作去重；空值统一写「—」，避免空白被误读成“没问题”。

## 6. 案例规划

1. 正常干净板：展示无异常时的报告；
2. 有真实问题板：展示缺字段/命名不一致等规则命中；
3. 改版对比板：旧备份与新版差异；
4. 可选开源丰富板：扩大器件覆盖面。

实际收集五块开源板，物料种类 16 / 76 / 132 / 193 / 317（合计 734 行）；原始工程保持不变，缺陷在 BOM 副本中按规则注入，manifest 逐条断言命中规则。

### 6.1 样例分层

样例按用途分两层，AI 复核的直接输入是物料行（L1），完整工程只用于验证 CLI 提取链路（L2）：

- **L1 BOM 样例（离线，审计与 AI 复核输入）**：`cases/openhardware/` 五板 XLSX 与 `cases/` 下 CSV 演示板。目标扩充到 10–20 块、总器件 1000+，覆盖更多分类与参数档位；平台导出 BOM 表即可，不要求复刻原理图/PCB。
- **L2 工程样例（CLI 提取链路验证）**：当前仅浇花 `.eprj3` 一块（18 物料、2 图页，回归通过）。本机两块老格式 `.eprj/.eprj2`（51 单片机核心板、GD32F103CBT6 最小系统）会话能建立但 `getAllSchematicPagesInfo` 返回 0 页，CLI 读不到图页；本轮在 GUI 复核：GD32 打开后 main 图页画布空白、无器件（图页数据本就缺失），51 在文件树可选中但双击/链接均不触发载入，两块都不能靠另存 `.eprj3` 挽救。新增工程以平台下载包经 `importProjectByProjectFile` 导入，或 GUI 另存 `.eprj3`；平台打开/下载依赖登录态，当前客户端为半离线访客身份，登录会话只能本人在客户端或浏览器完成，CLI 与脚本无法获取。

## 7. 风险与边界

- 表头命名可能随 EDA 版本变化，解析层需做别名映射与未知表头提示；
- 价格/库存联网查询不作为主流程依赖；
- 不自动写回 EDA，所有产物为只读分析结果；
- 旧 `.eprj/.epro` 工程理论上需在新版 EDA 中另存为 `.eprj3` 后再对接 CLI；但本轮实测本机两块老工程分别为画布空白（图页数据缺失）与无法载入，另存前提不成立，未纳入样例链。
