# EasyBOM · 嘉立创 EDA 打样前检查与生产资料交付

> 面向硬件工程师的本地辅助检查工具：在打样、送厂前检查 **BOM / 原理图 / PCB / 贴片坐标（CPL）** 常见差异，并整理工程交付资料。
>
> **v0.6.7** · 本地运行 · 默认离线 · 可选 AI / 立创商城增强 · 主要验证环境：Windows + 嘉立创 EDA 专业版 V4.1.128

**参赛项目：嘉立创EDA AI生态热身赛 · 工具生态赛道**

**参赛话题：`#嘉立创EDA AI生态热身赛`**

**演示视频：** [产品介绍视频（B站）](https://www.bilibili.com/video/BV1ccUWz6E4z) · [安装引导视频（B站）](https://www.bilibili.com/video/BV1fKUWzKE9A)

**验收证据：** [v0.6.7 验收证据索引](docs/验收证据_v0.6.7.md) · [目标验收表](docs/acceptance.md) · [合规对照](docs/compliance.md) · [DeepSeek 模型实测记录](docs/模型实测记录.md) · [发布文件 SHA256](release/SHA256SUMS.txt)

**当前复核结果：** 自动化测试 `517 passed`；嘉立创 EDA 专业版 V4.1.128 真实扩展验收（旧 CPL 阻断、新 CPL 放行、人工豁免→重新预检 PASS→正式生产包导出）；全新 venv 仓库外安装与 `package-check` 通过。

![审计台在嘉立创 EDA 中弹出](docs/shots/eda-audit.png)

## 它能帮你先拦住什么

- **改版后忘记重导 CPL**：PCB 动了、BOM 没变，旧坐标偏移 2.0066 mm——按当前工程快照对比，直接报出位号、ΔX/ΔY 和容差，并阻止导出正式生产包。
- **BOM 数据问题**：重复位号、缺料号/数量、参数与封装矛盾、DNP/选装冲突、改版差异等规则审计。
- **无依据放行**：`REVIEW`、`BLOCKED`、`INCOMPLETE`、坐标 `UNVERIFIED` 或 `FAILED` 都不能导出正式生产包；`REVIEW` 只能导出内部审计包。
- **交付资料整理**：一键生成包含 BOM、CPL、检查报告、PDF、证据、manifest 与 SHA256 的 ZIP，可用 `easybom package-check` 独立校验。

> 工程资料辅助检查，不替代 DRC/LVS、工艺审核与工程师最终确认。

## 下载与安装（v0.6.7）

**Windows 普通用户（推荐，无需安装或配置 Python）：**

1. 从 [GitHub Releases](https://github.com/MYY2798/easybom/releases) 下载并双击 `EasyBOM-Setup-v0.6.7-x64.exe`，按向导完成安装（默认装到当前用户目录，不需要管理员权限；安装包已内置 Python 运行时与本地服务）。
2. 从开始菜单/桌面打开 **EasyBOM** 启动器，点击 **打开审计工作台**；本地服务会自动启动。
3. 点击启动器的 **安装 EDA 扩展**，在嘉立创 EDA 专业版中进入 `高级 → 扩展管理器 → 导入`，选择随安装包附带的 `easybom_v0.6.7.eext`。也可以等扩展广场审核通过后，在 EDA 扩展管理器中直接搜索 **EasyBOM** 安装。

> 当前安装包未做商业代码签名，Windows 首次运行可能弹出 SmartScreen 提示；点“更多信息 → 仍要运行”即可。

也可以使用 `EasyBOM-Portable-v0.6.7-x64.zip` 便携版，解压后直接运行 `EasyBOM.exe`。

其他发行资产：

- `EasyBOM-v0.6.7.eext` / `easybom_v0.6.7.eext`：嘉立创 EDA 扩展包；
- `easybom-0.6.7-py3-none-any.whl`：Python 包（面向开发者/高级用户、源码运行或命令行用户，已在全新 venv 仓库外验证）；
- `EasyBOM-Demo.zip` / 仓库内 `EasyBOM-Demo/`：**合成演示数据**（标注，不是真实工程原始导出）；
- 安装文档与已知问题。

开发者或需要使用命令行/源码运行时，可按 [docs/快速安装.md](docs/快速安装.md) 在独立 venv 中安装 wheel：

```powershell
py -3.12 -m venv easybom-venv
.\easybom-venv\Scripts\python.exe -m pip install .\easybom-0.6.7-py3-none-any.whl
.\easybom-venv\Scripts\python.exe -m easybom serve
# 浏览器打开 http://127.0.0.1:8787/
```

## 一分钟体验（合成演示数据）

按 [docs/一分钟体验.md](docs/一分钟体验.md) 操作：

1. 同步 `EasyBOM-Demo/05_快照/演示工程快照.json`；
2. 导入 `EasyBOM-Demo/02_BOM/演示板_BOM_已整理.csv`；
3. 上传 `EasyBOM-Demo/03_CPL/旧CPL_R1偏移2.0066mm.csv` → R1 ΔX=2.0066 mm，正式生产被阻断；
4. 换 `EasyBOM-Demo/03_CPL/新CPL_正确.csv` → 2/2 匹配、预检 PASS、可导出正式生产包。

> 演示数据为**合成数据**；详见 `EasyBOM-Demo/先看这里.md`。原“浇花”真实工程 26 个器件经调查全部为插件/通孔，不再作为 SMT 坐标演示对象，原始工程未被修改。

### 三个可运行测试案例（快速复核）

在按下方命令安装好环境后，以下 3 个案例可直接复现；预期结果已在 v0.6.7 本机实测：

| 案例 | 运行命令 | 预期结果 |
|---|---|---|
| 1. 干净最小系统板 | `python -m easybom audit cases/clean_minimal_board.csv -o output/clean.md` | 正常生成报告：0 Error / 0 Warning（仅 Info 提示） |
| 2. 问题板 | `python -m easybom audit cases/problem_board.csv -o output/problem.md` | 报告列出重复位号、缺采购信息、缺封装、缺参数值、数量异常、零数量未标注等问题（实测 Error 2 / Warning 5 / Info 6） |
| 3. 两版 BOM 改版对比 | `python -m easybom diff cases/board_v1.csv cases/board_v2.csv -o output/diff.md` | 报告列出新增 2、删除 2、变更 1，并单列高风险变化（实测高风险 2、提示 2） |

> 输入文件均随仓库提供，结果由本地规则引擎实时生成，不依赖模型或外部服务。

### 案例 4：EDA / CPL 交付闭环（页面操作，合成演示数据）

这是最能体现 EasyBOM 差异化的 1 分钟闭环；使用仓库内已标注的**合成演示数据**，不需要真实工程：

1. 启动 `python -m easybom serve`，打开 `http://127.0.0.1:8787/`；
2. 同步 `EasyBOM-Demo/05_快照/演示工程快照.json`，导入 `EasyBOM-Demo/02_BOM/演示板_BOM_已整理.csv`；
3. 上传 `EasyBOM-Demo/03_CPL/旧CPL_R1偏移2.0066mm.csv`：预期 R1 ΔX=2.0066 mm，PCB↔CPL 坐标 `FAILED`，正式生产包被阻断；
4. 换 `EasyBOM-Demo/03_CPL/新CPL_正确.csv`：预期坐标 2/2 匹配，预检 `PASS`，可导出正式生产包；
5. 通过 `easybom package-check <导出的ZIP>` 独立校验：预期 `ok=true` 且 `productionEligible=true`；更完整步骤见 [docs/一分钟体验.md](docs/一分钟体验.md)。

## 装进嘉立创 EDA

1. 先启动本地服务：`easybom serve --no-open`（保持窗口开启）。
2. EDA 菜单：`高级(A) → 扩展管理器(E)… → 导入`，选择 `EasyBOM-v0.6.7.eext`。
3. 打开工程：`高级(A) → EasyBOM → BOM 审计…`，页面自动读取当前工程 BOM 与快照。
4. 若使用非默认端口，在扩展连接页输入端口并测试连接。

## 文档

- [v0.6.7 验收证据索引](docs/验收证据_v0.6.7.md)
- [目标验收表](docs/acceptance.md)
- [合规对照](docs/compliance.md)
- [DeepSeek 模型实测记录](docs/模型实测记录.md)
- [快速安装（含 15 个常见问题）](docs/快速安装.md)
- [一分钟体验](docs/一分钟体验.md)
- [常见问题](docs/常见问题.md)
- [支持的文件格式](docs/支持的文件格式.md)
- [生产检查能力边界](docs/生产检查能力边界.md)
- [更新日志](CHANGELOG.md)
- [反馈与联系](#反馈与联系)

三档模式都在这个页面里切换：

| 模式 | 联网 | 费用 | 适用 |
| --- | --- | --- | --- |
| ① 离线规则 | 否 | 0 元 | 25 条离线规则秒出分级问题表，日常自查 |
| ② AI 一键分析（自动） | 是（按你配置） | 有 Key 按量计费约几分钱；无 Key 走网页版 0 元 | 点一下直接出八列 AI 审计表：本机有 API Key 就直连模型；没有 Key 会自动打开本机 Edge/Chrome 的 DeepSeek 网页版，首次登录一次，之后自动发送提示词并抓回表格解析 |
| ③ 自带 Key 联网（超大工程） | 是 | 约 1 分钱/千条（DeepSeek 价） | 问题多时自动分批，用你自己的 Key 和额度，避免一次输出被截断 |

审计完页面底部是「打样下单清单」：默认只算 1 套（1 块完整板），可选 1/2/3/5/10 套并同步放大本单需求；清单只含本工程要贴的物料（同料合并、剔除不贴/零数量），先给出参考单价、起订量、预计采购量与参考合计（勾选上方供应链校验后显示），再一键跳转立创商城 BOM 配单页或导出对应套数的下单 BOM。

三档模式下面还有一个独立的**供应链校验开关**（默认关闭）：勾上「联网核对立创商城」后，本次审计会实时查库存、价格、交期、生命周期、RoHS、封装与替代料数（免账号、免 Key），结果区顶部显示「已核对 X / 未核对 Y，覆盖率 P%」，并在接口里返回核实/查无此料/查询失败/额度跳过/未核对拆分与数据时间；取消勾选立刻回到纯离线。匿名额度用完（立创返回 411）时会自动停查并保留本机缓存 24 小时，重跑自动续查，不误报。

> 说明：模式 ② 不再需要复制提示词或粘贴回复。没有配置 API Key 时，程序会驱动本机已安装的 Edge/Chrome 打开 DeepSeek 网页版，自动发送提示词、等待回复并把八列表解析回页面（首次登录态保存在本机 `%APPDATA%\easybom\web_profile`，不写入仓库）；已配置 API Key 时直接调用模型，速度和稳定性更好，按量计费约几分钱一次。Linux 等没有 Edge/Chrome 的机器需先执行 `python -m playwright install chromium`。

### 页面里能直接改的东西

装好扩展后，日常用的操作全部在审计台页面里，不用回命令行：

- **设置 Key**（页头「设置 Key」）：填厂商 / 模型 / 接口地址 / API Key，存在本机 `%APPDATA%\easybom\config.json`。页面只显示掩码（`sk-a…cd12`），不回传明文；留空保存表示「不改已存的 Key」。环境变量 `EASYBOM_AI_*` 优先级更高，适合 CI。
- **规则开关**（页头「规则开关」）：25 条离线规则逐条勾选，关掉的规则不参与审计、也不进报告，改完立刻用原 BOM 重算——审计标准跟着你团队的口径走，而不是跟着软件版本走。
- **供应链校验开关**（模式卡下方勾选框）：默认关闭；勾上立刻用同一份 BOM 联网核对立创商城（不用重新上传），取消勾选立刻恢复纯离线。结果区状态行如实写「已核对 X（实查 a、缓存 b）、查无此料 n、未核对 u」，导出的 HTML / Word 报告也带这一行。
- **报告导出**（问题清单右上「导出 HTML 报告 / 导出 Word 报告」）：落盘到下载目录并回显完整路径。导出时跳过 AI 段，不会为了生成报告再付一次模型钱。
- **改版对比**（Tab「改版对比」）：同一工程名前后各审一次，自动拿最近两次做对比，先列高风险（封装/料号变化、删除物料），再列改动物料与新增/删除行。

![AI 审计表与页头](docs/shots/eda-ai-table.png)

端口被占也不用管：服务从 8787 起最多试 5 个端口（8788–8791），扩展页面按同样顺序探测，探到哪个用哪个。


### v0.6.6 遗留问题闭环：真实 PDF 报告、文档交付目录与企业批量闭环

- **综合审计报告 PDF**：新增 `easybom/pdf_report.py`（内置 reportlab，中文字体自动回退），交付包 `04_审计报告/综合审计报告.pdf` 为真正的 PDF 文件，含交付状态、检查总览、阻塞/待确认、BOM 审计、参数核对、多源一致性、供应链与成本估算（对外生产包不列价格明细）、企业批量资料与页码页脚。
- **交付目录对齐工程交付规范**：ZIP 根目录为 `EasyBOM_<工程>_<变体>/`，内含 `00_交付说明 / 01_BOM / 02_贴片装配 / 03_采购 / 04_审计报告 / 05_工程变更 / 06_证据`、`manifest.json` 与 `SHA256SUMS.txt`（schema 1.1）；`package-check` 同时兼容旧 v0.6.5 扁平结构（schema 1.0）。
- **工程变更与版本对比**：`05_工程变更/修复记录.json` 可带入显式变更记录或生成审计修复预览（标记 preview）；`变更摘要.csv` 逐条列出前后值；`版本对比报告.html` 支持传入 `--previous-bom` 生成改版差异，未提供上一版时明确说明未对比。
- **企业批量模板补齐四项必需检查**：`approved`（批准物料核对，支持批准/禁用清单，未批准料号进入阻塞列表）、`change_record`（变更记录状态/修订号核对，预览或不对应当前修订号转人工确认）、`waivers`（豁免记录必须有说明与批准人，有效豁免的审计问题不再阻塞）、`delivery`（交付资料完整性检查）；企业批量模板必需检查由 6 项增至 10 项。
- **CLI / Web**：`preflight` 与 `package` 新增 `--approved --change-record --waivers`，`package` 另增 `--previous-bom`；Web 打样前一键检查面板新增批准物料 / 变更记录 / 上一版 BOM 文件选择，`POST /api/preflight` 与 `POST /api/package` 支持对应字段并复用会话豁免与修复记录。
- **发行包同步**：`EasyBOM-Setup-v0.6.6-x64.exe`、`EasyBOM-Portable-v0.6.6-x64.zip`、`easybom_v0.6.6.eext` 从 v0.6.6 源码重建。

### v0.6.5 生产交付中心与交付包校验

- **生产交付 ZIP**：新增 `easybom/delivery.py`，基于打样前一键检查结果生成 `00_交付说明 / 01_BOM / 02_CPL / 03_参数目录 / 04_采购核对 / 05_报告 / 06_证据` 分目录交付包，附 `manifest.json` 与 `SHA256SUMS.txt`；综合审计报告为自包含可打印 HTML（浏览器打印即可导出 PDF）。
- **两种交付边界**：`production` 对外生产交付包只包含生产 BOM/CPL、必要检查结果与脱敏证据，明确排除参考价格明细、内部审核记录、完整证据链与采购历史；`internal` 内部工程完整包保留参考价格明细、内部审核记录与完整证据链，并标注请勿直接外发工厂。
- **交付包校验**：`easybom package-check 交付包.zip`（`--json` 可输出结构化结果）核对 ZIP 路径安全、重复条目、manifest 文件列表、文件大小与 SHA256、`SHA256SUMS.txt` 完整性、核心交付文件与对外生产包脱敏约束，失败返回退出码 1。
- **CLI**：`easybom package BOM.csv --cpl cpl.csv --profile smt --mode production -o delivery.zip`（`--mode internal` 生成内部完整包，`--json` 输出 manifest 摘要，`--strict` 在 BLOCKED/INCOMPLETE 时生成后返回 1）；`easybom package-check delivery.zip`。
- **Web 审计台**：打样前一键检查结果页新增「导出生产交付包」「导出内部完整包」按钮，一键下载对应 ZIP；新增 `POST /api/package`，健康检查返回 `package` 能力与 `package_modes: 2`。
- **发行包同步**：`EasyBOM-Setup-v0.6.5-x64.exe`、`EasyBOM-Portable-v0.6.5-x64.zip`、`easybom_v0.6.5.eext` 从 v0.6.5 源码重建。

### v0.6.4 打样前一键检查与交付状态体系

- **一键汇总**：新增 `easybom/preflight.py`，把 BOM 结构审计、数量与位号检查、采购参数核对、多源一致性、供应链与库存核对、采购数量与成本估算汇总为一次检查，给出直接的下一步动作。
- **四种交付状态**：`PASS`（指定范围内必需检查已完成并满足策略）、`REVIEW`（存在需人工确认事项）、`BLOCKED`（存在明确阻塞问题）、`INCOMPLETE`（缺少必需文件或检查数据未完成）；支持多状态并存（例如同时列出 `BLOCKED` 与 `INCOMPLETE`），不使用「已经可以安全投产」这类越界结论。
- **五种交付场景模板**：`personal` 个人打样（BOM 完整性/数量）、`smt` SMT 贴片（BOM/CPL/DNP/封装/数量）、`strict` 工程严格（参数真实性/装配版本/供应链）、`batch` 企业批量生产（含库存/成本估算）、`offline` 仅离线检查（本地规则/目录/CPL）；缺失的必需资料不会被当作通过。
- **供应链与成本估算**：只读取调用方提供的供应链结果（页面复用当前会话查询，CLI 可传 `--supply supply.json`）；覆盖不足/查无此料/额度受限显示为 `REVIEW`；成本估算只使用已取得的参考单价，未报价物料不编造价格。
- **CLI**：`easybom preflight BOM.csv --snapshot snapshot.json --pcb pcb.csv --cpl cpl.csv --catalog catalog.json --supply supply.json --profile smt -o 报告.html`（`--json` 输出结构化结果，`--strict` 在 BLOCKED/INCOMPLETE 时返回 1，`--boards` 用于估算板数）。
- **Web 审计台**：结果区顶部新增「打样前一键检查」核心入口：选择交付场景后一键复用当前 BOM、EDA 工程快照、最近一次参数核对、已选 CPL/PCB/目录与供应链结果，展示状态、检查清单、已完成必需检查 N/M、阻塞问题与待确认事项，可下载 JSON / Markdown；新增 `POST /api/preflight`、`GET /api/preflight/latest`，健康检查返回 `preflight` 能力与模板数。
- **发行包同步**：`EasyBOM-Setup-v0.6.4-x64.exe`、`EasyBOM-Portable-v0.6.4-x64.zip`、`easybom_v0.6.4.eext` 从 v0.6.4 源码重建。

### v0.6.3 原理图 / PCB / BOM / CPL / 采购目录多源联合检查

- **统一实例 + 一致性矩阵**：复用 v0.6.2 统一器件实例索引，新增 `easybom/consistency.py`；逐位号输出原理图 / PCB / BOM / CPL / 采购核对五列状态（✓ 一致 · ✗ 冲突/缺失 · ? 无法核对 · — 不适用）及结论标签，缺数据不会显示为通过。
- **14 条跨源规则**：`schematic_missing_in_bom`、`bom_missing_in_schematic`、`schematic_missing_in_pcb`、`pcb_missing_in_schematic`、`schematic_pcb_package_mismatch`、`schematic_bom_value_mismatch`（支持 4K7/4700Ω、100nF/0.1uF 等效归一）、`pcb_bom_package_mismatch`、`pcb_missing_in_cpl`、`cpl_missing_in_pcb`、`pcb_cpl_side_mismatch`、`assembly_variant_mismatch`、`manufacturing_revision_mismatch`、`source_document_stale`、`component_identity_ambiguous`；已有 BOM↔CPL 规则复用并归并去重，同一缺陷不重复报告。
- **分级检查模板**：`personal` 个人打样（BOM 必需）、`strict` 工程严格（BOM+原理图+PCB+CPL）、`smt` SMT 批量（BOM+CPL）、`production` 完整生产（全部+参数目录），缺必需数据返回 `INCOMPLETE`，状态可同时保留 `BLOCKED / REVIEW / INCOMPLETE`。
- **器件角色与装配方式**：按位号/属性识别电气元器件、测试点、机械器件、安装孔、光学定位点、文档对象；装配方式支持 SMT / THT / 手焊 / 机械装配 / 外购组件 / DNP / 选装。
- **联合核对报告**：输出 JSON / Markdown / HTML，包含数据源、结论与检查总清单、问题列表、一致性矩阵、BOM/CPL/采购差异、装配方式与器件角色、未通过规则证据、不通过项证据与全部规则总清单。
- **CLI**：`easybom consistency BOM.csv --snapshot snapshot.json --pcb pcb.csv --cpl cpl.csv --catalog catalog.json --profile strict -o 报告.html`（`--json` 输出结构化 JSON，`--strict` 在 BLOCKED/INCOMPLETE 时返回 1；PCB 也支持 CSV/XLSX 元件导出清单，来源元数据可用 `--meta` 或 `<输入>.meta.json`）。
- **Web 审计台**：结果区新增「多源工程一致性」面板：选择模板，上传工程快照 JSON / PCB 导出 / CPL / 参数目录，或勾选「复用最近一次参数核对」；在 EDA 内打开时自动采集当前工程快照。新增 `POST /api/consistency`、`GET /api/consistency/latest`，健康检查返回 `consistency` 能力与规则数。
- **发行包同步**：`EasyBOM-Setup-v0.6.3-x64.exe`、`EasyBOM-Portable-v0.6.3-x64.zip`、`easybom_v0.6.3.eext` 从 v0.6.3 源码重建。

### v0.6.2 统一工程实例、修改同步与增量复审

- **统一器件实例模型**：新增 `easybom/instances.py`，把 BOM 一行多个位号拆成独立实例，每个实例关联 `instanceId / projectId / boardId / variant / designator` 以及原理图 `sheetId+componentId`、PCB `componentId/层别/坐标/角度`、BOM 行号、CPL 行与采购料号；多板同位号保留全部候选并标记 `component_identity_ambiguous`，不默认选板。
- **角色与装配方式**：自动识别电气元器件、测试点、机械器件、安装孔、光学定位点、文档对象与 SMT / THT / 手焊 / 机械装配 / 外购组件 / DNP / 选装，为 v0.6.3 多源一致性打底。
- **EDA 快照采集**：新增 `easybom project-snapshot <工程.eprj3> -o snapshot.json`（只读遍历原理图图页与 PCB 器件）与 `easybom instances BOM --snapshot snapshot.json -o instances.json`；扩展页面新增「刷新工程快照」按钮，直接扫描当前工程生成同一结构快照。
- **工程变化同步**：再次采集快照时比较增删改并返回变更位号与逐字段前后值；检测到修改后旧审计结果标记 **Stale**，页面顶部横幅提示「本次工程修改涉及 N 个位号」，提供「重新核对相关器件」「全量重新审计」。
- **增量复审**：只重算受影响 BOM 行 + 全量重算全局规则（位号重复/跳号/同料号冲突等），并与全量离线审计做一致性对照，不一致时自动回退全量结果；API `POST /api/project/snapshot`、`POST /api/project/recheck`。
- **问题生命周期与多工程隔离**：问题按 `Open / Resolved / Changed / Stale / Removed / Waived / Unverified` 管理，页面支持人工「标记豁免 / 恢复待处理」；会话按 `auditId` 隔离，多工程/多标签页切换互不覆盖（`GET /api/project/instances`、`POST /api/issue-status`）。
- **发行包同步**：`EasyBOM-Setup-v0.6.2-x64.exe`、`EasyBOM-Portable-v0.6.2-x64.zip`、`easybom_v0.6.2.eext` 从 v0.6.2 源码重建。

### v0.6.1 参数可信度、目录导入与 Benchmark 升级

- **可信度指标（新口径）**：在保留旧 `coverage` 字段兼容的基础上，新增六项指标：物料身份匹配率、设计要求完整率、目录参数完整率、参数可比较率、参数核对完成率与参数符合率；每项都带明确的分子/分母与统计口径。未匹配、来源冲突、目录缺值不再被算作“已完成核对”；样例 BOM 总检查项由 144 扩为 156（含未收录/缺料号物料声明的字段），完成率 139/156 = 89.1%，旧口径 97.2% 仍保留但标注为“仅目录命中”。
- **检查级状态**：逐项输出 `parameterChecks`（`PC-000001` 起），区分一致/满足要求/不符/缺目录值/要求无法解析/来源冲突/身份未确认/身份歧义，可作为后续人工审核和回归测试的统一底表。
- **参数目录导入**：新增 CSV / XLSX / JSON 导入（自动识别 UTF-8/GBK/UTF-16 与中英文表头别名、多工作表、重复料号保留多来源、原始行字段 `rawFields`、未知列告警、错误不丢行）；新增 `easybom catalog template|import|validate`，`verify --catalog` 直接支持 `.csv/.xlsx`。
- **身份匹配收紧**：采购料号 → 厂商+MPN → 唯一 MPN 的优先级；MPN 改为完整料号精确比较，禁止子串匹配；多料号共用同一 MPN 时报 `ambiguous_identity`，不自动挑选；目录重复料号合并为多来源并进入冲突检测。
- **供应链结果复用**：`/api/verify` 支持 `reuseSupply`，从本机立创商城缓存复用已查到的包装/型号/来源信息，不重新联网；页面提供“复用本次供应链结果”开关。
- **证据绑定与隔离**：结果带 `verificationId / auditId / sourceBomHash / sourceCatalogHash / rulesetVersion / parserVersion`；新增 `GET /api/verifications/<vid>` 与 `GET /api/verifications/<vid>/evidence/<eid>`，不同任务即使都使用 `EV-000001` 也不会串证据；旧 `/api/evidence/<id>` 保持兼容并优先按当前标签页过滤。
- **审计台面板升级**：支持上传 JSON/CSV/XLSX 参数目录、下载 XLSX 目录模板、显示导入映射/告警摘要、六项指标卡、可筛选检查项明细、导出未完成清单 CSV。
- **独立 Benchmark 回归**：新增 `REG-verify-all-rules`（20 个问题、覆盖全部 18 条参数规则）与 `REG-verify-clean`（零误报干净样例）；Benchmark 总计 9/9 案例、TP 60 / FP 0 / FN 0，较 v0.5.0 无回退，新增基线 `benchmark/baselines/v0.6.1.json`。
- **发行包同步**：`EasyBOM-Setup-v0.6.1-x64.exe`、`EasyBOM-Portable-v0.6.1-x64.zip`、`easybom_v0.6.1.eext` 从 v0.6.1 源码重建。

### v0.6.0 采购料号参数交叉核对

- **本地参数目录核对**：新增 `easybom verify BOM --catalog catalog.json [--params params.json] [-o report.md|.html|.json] [--strict] [--json]`。参数目录按采购料号/制造商料号索引，支持 `parameters` 嵌套与 `sources[]` 多来源；只在 BOM 明确写出参数要求时才核对，目录缺字段只提示 Info「信息不足」，查不到料号单独列为「目录未收录」且不计为参数错误，DNP/选装与手焊/结构件跳过。
- **18 条规则**：料号身份（`supplier_mpn_mismatch` / `supplier_manufacturer_mismatch` / `supplier_category_mismatch`）、电阻（阻值 / 精度 / 功率）、电容（容值 / 耐压 / 精度 / 介质 / 极性）、电感（感值 / Isat / Irms / DCR）、封装兼容 `package_dimension_mismatch`、多来源冲突 `parameter_source_conflict`（Warning，不贸然判对错）与信息不足 `parameter_verification_incomplete`（Info）。
- **覆盖率与证据链**：输出每类参数的要求数/已比对/一致/不符/缺目录值/未判定/冲突与覆盖率；每条比对证据带连续编号 `EV-000001`，包含 BOM 原始值、归一值、目录原始值、归一值、单位、目录来源、来源链接与数据时间；报告支持 Markdown / HTML / JSON。
- **页面与接口**：审计台结果区新增「采购料号参数交叉核对」面板（选择参数目录 JSON、可选要求 JSON、开始核对、覆盖率明细、点击证据编号回查）；新增 `POST /api/verify`（可复用当前审计会话 BOM，支持 `params` 按位号或 `supplier_pn:` / `mpn:` 补充要求）、`GET /api/verification/latest`、`GET /api/evidence/<id>`。
- **参数解析统一**：新增 `easybom/parameters.py`（电阻区分大写 `M` 兆欧与小写 `m` 毫欧，支持 `4R7`/`R47`/三位数码法；电容/电感/精度/功率/耐压/电流/DCR/介质/极性归一），审计规则里的阻容感解析改为委托该模块，同时修复极性别名为「无极性」被误判为有极性的问题。
- **示例**：`cases/verify_catalog.json` + `cases/verify_bom.csv` 覆盖全部 18 条规则，可直接运行 `easybom verify cases/verify_bom.csv --catalog cases/verify_catalog.json`。
- **发行包同步**：`EasyBOM-Setup-v0.6.0-x64.exe`、`EasyBOM-Portable-v0.6.0-x64.zip`、`easybom_v0.6.0.eext` 均从 v0.6.0 源码重建，体积与哈希见 Release 的 `SHA256SUMS.txt`。

### v0.5.4 Windows 安装包、启动器与环境诊断

- **Windows 当前用户安装包**：`EasyBOM-Setup-v0.5.4-x64.exe`（默认 `%LOCALAPPDATA%\Programs\EasyBOM`，无需管理员权限），创建开始菜单/桌面快捷方式、写入 HKCU 卸载登记；支持静默安装 `--silent --install-dir ... --no-launch --no-desktop`，中文/空格路径已实测；支持保留/删除用户数据的卸载器 `EasyBOM-Uninstall.exe`。
- **桌面启动器**：`EasyBOM.exe`（tkinter，随包内置 `EasyBOM-Server.exe`）启动时复用已运行的 EasyBOM 服务，否则自动挑空闲端口启动；提供打开审计台、安装 EDA 扩展（打开目录 + 复制路径 + 导入指引）、运行诊断、检查更新与登录 Windows 自启动开关。
- **便携版与扩展**：`EasyBOM-Portable-v0.5.4-x64.zip` 解压即用；安装目录自带 `extensions/easybom_v0.5.4.eext`；Release 提供 `SHA256SUMS.txt` 与 `QUICKSTART.md`。
- **健康检查与诊断**：`/api/health` 增加 `application`、`status`、`api_version`、`port`、`capabilities`；新增 `easybom doctor [--json] [--service-url URL]`，检查运行环境、规则/页面资源、配置目录可写、BOM/CPL 解析样例、本地服务、AI 配置与 EDA 扩展连接提示。
- **打包可复现**：`tools/build_windows_package.py` 一键完成 eext → PyInstaller onedir → 卸载器 → 便携版 → 安装包 → SHA256 汇总；`tools/easybom.spec` 同时产出 GUI 与 Server 两个入口。

### v0.5.3 EDA 点击定位、审计任务上下文与多标签隔离

- **问题清单定位按钮**：在嘉立创 EDA 扩展内，每条带位号的问题显示「定位原理图」「定位 PCB」「复制位号」按钮；非 EDA 浏览器保留「复制位号」作为兜底。
- **跨图页/多板查找**：按工程树遍历所有原理图页与 PCB，逐页打开并等待就绪后按位号匹配；找到后选中图元并缩放到选中区域。多板/多页同名位号会列出「板子 / 图页 / 位号」候选让用户选择，不默认只取第一个。
- **工程上下文展示**：从 EDA 读取 BOM 时一并上报工程名、板数、各板图页与 PCB 名称作为 `context`；页面来源行显示工程名，审计结果与修复计划/记录绑定 `auditId`。
- **多标签页隔离**：页面所有 `/api` 请求自动携带 `X-EasyBOM-Audit-Id` 请求头；服务端按审计 ID 查找会话，同一浏览器同时审两块板、或页面停留在旧结果时，修复/导出/反馈不会误用另一块板的结果（不带请求头时保持原「最近一次审计」行为兼容）。
- **能力核实文档**：新增 `docs/eda-capabilities.md`，记录本机 SDK 类型定义里已核实的定位/选择/缩放接口与限制（`allSchematicPages=true` 不加载未打开图页等）。

### v0.5.2 安全修复：勾选应用、计划校验与一键撤销

- **修复前预览与勾选**：修复建议区每个自动修复项带稳定编号 `CH-001`、风险级别和复选框，页面会实时显示「已选 X/Y 项」；点击「导出修订 BOM」只应用当前勾选项，不再只能整包自动改。
- **计划绑定源文件**：`easybom fix board.csv --preview --plan fix-plan.json` 可先导出计划并记录源文件 SHA-256；`easybom fix board.csv --apply-plan fix-plan.json --select CH-001 --record record.json` 时若源 BOM 已变化会拒绝执行并返回退出码 2，避免在过期计划上误改新版本。
- **可追溯修改记录 v2**：修改记录包含 `transaction_id`、源/结果哈希、勾选数、每条变更的位号/行号/字段/前后值/规则/风险级别/是否应用，同时保留旧版 `autoFixes[]` 兼容字段，原 BOM 永不被覆盖。
- **安全撤销与冲突保护**：页面「上传修订 BOM 撤销」或 `easybom undo --record record.json --input 修订.csv` 可生成恢复后的 BOM CSV。只恢复当前值仍等于「修订后」的项；工程师后来手改过的项记为冲突并保留现值，已恢复项幂等跳过；未勾选应用的记录项不参与撤销。
- **服务端会话历史**：新增 `GET /api/fix/history`、`POST /api/fix/preview`、`/api/fix/apply`、`/api/fix/undo-preview`、`/api/fix/undo`，记录当前会话最近一次修复/撤销与事务列表。

### v0.5.1 真实工程 Benchmark 与问题反馈

- **统一评测引擎**：新增 `easybom benchmark run|validate|compare|report`，支持 `real_annotated` / `injected` / `regression` / `public` / `holdout` 五类数据集，统一输出 TP/FP/FN/TN、Precision、Recall、F1、FPR、FNR、耗时与误报/漏报排行。没有有效分母输出 `N/A`；未全量标注的案例把未知命中记为「未审核」，不冒充无误报。
- **内置回归集**：`benchmark/datasets/injected` 复用 `tools/inject_defects.py` 五板注入方案（覆盖全部 25 条离线规则），`benchmark/datasets/regression` 覆盖 CPL 一致/不一致样例；`benchmark/baselines/v0.5.0.json` 作为防回退基线，CI 自动校验并对比，出现回退直接失败。
- **真实工程样例目录**：`benchmark/datasets/real_annotated/` 只提供格式与标注规范，不预填、不造假；按六类标签区分真实缺陷、误报、设计允许例外与未知项，等待人工独立复核后沉淀真实准确率/漏报率。
- **问题反馈入口**：问题清单每条支持「确认问题 / 误报 / 设计允许 / 稍后处理」，本地 `GET/POST /api/feedback` 记录 `finding_id / rule_id / decision / rule_version / project_scope`，页面「导出问题反馈」可下载 JSON，便于复核后加入回归案例。
- **报告**：支持 JSON、Markdown 与自包含 HTML 报告（`benchmark/reports/summary.{json,md,html}`）。

### v0.5 可靠性增强（BOM↔坐标一致性 / AI 输出校验 / 供应链覆盖率）

- **BOM ↔ 贴片坐标（CPL）一致性检查**：审计完任意 BOM 后，页面结果区顶部多了「生产文件一致性」面板，上传 EDA 导出的坐标文件（CSV/XLSX，需含位号 + X/Y 列）即可核对，不用重新审计 BOM；也可用命令行 `easybom cpl-check bom.csv cpl.csv -o report.md`（`.json` 输出结构化结果，`--strict` 有 Error 时返回退出码 1）。检查 `bom_missing_in_cpl`、`cpl_missing_in_bom`、`duplicate_cpl_ref`、`dnp_in_cpl`、`variant_mismatch`、`invalid_coordinate`、`invalid_rotation`、`invalid_layer`、`cpl_package_mismatch`、`assembly_qty_mismatch`，并按 DNP/选装/手焊直插/测试点结构件/零数量如实统计跳过项；不判断坐标是否在板框内或角度方向是否正确。
- **AI 复核更稳**：单独大批量复核改为动态分批（默认每批上限 12 条 + 提示词字符预算，输出预算 4096 tokens，覆盖上限 30 批）；每批回复做八列表格与 `finish_reason=length` 截断校验，校验失败同厂商放大额度重试一次，仍失败切备选/回退本地摘要，并明确提示哪些批次未包含。
- **供应链覆盖率透明**：立创商城实时核对返回覆盖率与状态拆分（实查/缓存/核实/查无此料/查询失败/额度跳过/未核对/数据时间），状态行保留原有“已核对/未核对”信息并追加覆盖率百分比。
- **修复可追溯**：`easybom fix --record 记录.json` 与页面「导出修改记录」生成 JSON 修改记录（自动修复项的位号/行号/规则/字段/修改前后值 + 人工项数量），并明确说明原 BOM 不会被改写、放弃修订继续使用原 BOM 即可恢复。
- **R/C/L 参数归一扩展**：电阻支持 `4R7`/`0R` 写法，电感支持 `10uH`/`4R7`/`100nH`/`2.2mH` 等写法归一，备注与参数值等价时不再误报，真实不一致继续报 `comment_value_mismatch`。
- **示例**：`cases/cpl_demo.csv`（与 `cases/clean_minimal_board.csv` 一致）和 `cases/cpl_demo_mismatch.csv`（缺 R2/U1、多 U99、坐标字段异常）可直接试跑。

### v0.4 团队增强（规则包 / 一键修复 / 整机 BOM / CI 门禁 / 追问）

- **自定义规则包**：页头「规则包」内置「工程严格包（打样推荐）」（7 条团队常见硬性要求：芯片完整料号、连接器可采购编号、电感感值、电解/钽电容耐压、二极管耐压电流、单行数量超 5000 提示、连接器位号前缀建议），不改默认 25 条规则的结论；点「导入规则包」可加载团队自己的 JSON（顶层 `{"name","label","rules":[...]}`，规则支持 `category`、`require`、`require_desc_regex`、`designator_prefix_regex`、`forbid_field`+`forbid_regex`、`max_quantity`/`min_quantity`、`level`/`message`/`suggestion`），CLI 用 `--rule-pack 包名或路径.json`。
- **一键修复与写回 EDA**：结果底部「修复建议」区分可自动修复项（从位号/参数推断并补分类、把 `2 个`/`2pcs` 规整为纯数字）与需人工确认项，支持导出 `_修订.csv`（UTF-8 BOM 标准列，可重新拖回审计）；在嘉立创 EDA 扩展内额外提供「写回 EDA（分类）」按钮，只把推断出的分类通过 `sch_PrimitiveComponent.modify` 写入器件自定义属性，不改位号、封装、网络或选型，数量仍以修订 BOM/工程确认。
- **整机 BOM（多板/配置变体）**：`easybom product product.json --variant standard` 读取产品清单（`name` / `boards[{id,name,bom,quantity,variants}]` / `extras[{name,category,quantity,unit_price,variants}]`），按变体筛选、跳过 DNP、同料合并数量、位号带板名前缀、并入外购件，并输出分类统计与估算金额（CSV/Markdown）。
- **CI 门禁与通知**：`easybom gate BOM... --fail-level error|warning|info|none --ignore-rule 位号重复 --rule-pack strict --webhook https://... --json`，存在阻塞项返回退出码 1；webhook 自动识别飞书、钉钉、企业微信和通用 JSON。`--ignore-rule` 可写规则键或中文标题，用于团队评审后的定向放行（结果中记 `waived`）。
- **工程追问助手**：结果底部「问一问」可问位号为什么报错、有哪些 Error、怎么改、这套多少钱、哪些料有停产/库存风险；默认本地规则回答并引用当前审计结果/下单清单，勾选「用 AI 深答」且本机已配 Key 时让模型基于这些事实解释，模型失败自动回退本地答案，不编造料号或价格。
- **下单风险提示**：勾选供应链校验后，打样下单清单在清单列直接显示 `⚠ 库存仅 N` / `⚠ 已停产 EOL` / `⚠ NRND`，并在统计行汇总风险物料数，仍是默认 1 套（1 块完整板）口径。

## 功能边界

### 本项目做
- BOM 字段完整性与一致性审计：位号重复/跳号/前缀不符/格式非法、缺参数、缺封装、缺料号、数量异常、数量与位号数不一致、同料号重复行与封装冲突；
- 多工程物料汇总归并；
- 目录级批量审计（`audit-dir`）：递归扫描一个目录里的全部 CSV/XLSX BOM，逐文件跑离线规则，出一张「文件 → 行数 → E/W/I → 主要问题 → 规则排行」的汇总表；单个文件读不了只记失败原因，不打断整批（读取失败时退出码为 1）；
- 两版 BOM 改版对比，并按风险分级：删除物料、封装变化、料号变化为高风险，参数值与数量突变为中风险，新增物料为提示，报告中先列高风险项；
- 分类数量/金额统计与缺料预警；
- 单行采购核对表 CSV 与多板归并清单 CSV（UTF-8 BOM，可直接用 Excel 打开）；核对表按核对动作排列（序号 / 位号 / 数量 / 分类 / 参数值 / 封装 / 制造商 / 料号 / 最高等级 / 待确认项 / 建议动作 / 原始行号 / 来源文件），规则名用中文并在括号内保留规则键，右侧直接给可执行动作（如「补封装」「按起订量凑单或换供应商」），空值统一写作「—」，可直接当待办清单用；
- 可选供应链核对（默认关闭）：`--lcsc` 或审计台页面的「供应链校验：联网核对立创商城」开关实时查立创商城（库存/价格/生命周期/RoHS/封装/替代料，免账号；受商城匿名额度限制时自动熔断+本机缓存断点续查），`--catalog` 用本地目录离线复现；
- 报告标注生成时间、规则集版本、输入文件与模型状态，便于复核结论来源；
- Markdown 文本、Word（.docx）与自包含 HTML（.html）三种排版报告；
- **BOM ↔ 贴片坐标一致性检查**（页面按需上传 CPL 或 CLI `cpl-check`）：位号缺失/多余/重复、DNP/选装误贴、坐标/角度/层别可解析性、封装明显冲突与应贴数量一致；手焊/测试点等跳过并计数；不判断板框内位置与旋转方向；
- 可复现 CLI 命令与测试案例。

### 本项目不做
- 自动选料、替代料推荐、自研取价引擎；
- 自动画原理图、自动布线；
- 自动修改电路连接、布线、位号或封装（EDA 扩展内的「写回 EDA（分类）」只改器件自定义分类属性，且需用户主动点击）。

## 完整命令清单

环境：Python 3.10+，依赖 `openpyxl`、`python-docx`、`playwright`（见 `pyproject.toml`）。`pip install -e .` 之后可直接用 `easybom` 命令。

```powershell
# 在项目目录中创建虚拟环境并安装（装成 easybom 命令）
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .

# Benchmark：校验数据集 / 评测 / 基线与 HTML 报告
python -m easybom benchmark validate --dataset benchmark/datasets
python -m easybom benchmark run --dataset benchmark/datasets -o benchmark/reports/summary.json
python -m easybom benchmark compare --baseline benchmark/baselines/v0.5.0.json --current benchmark/reports/summary.json --fail-on-regression
python -m easybom benchmark report --input benchmark/reports/summary.json -o benchmark/reports/summary.html

# 跑离线回归测试，预期 517 passed
pytest -q

# 可视化审计台：本机起服务，浏览器拖入 BOM 直接看分级审计表（不上传外网）
easybom serve              # 默认 http://127.0.0.1:8787/，--port 换端口，--no-open 不自动开浏览器

# 生成自带结果的单文件 HTML（不连服务也能看，可直接发给别人）
easybom render cases/problem_board.csv -o output/problem_audit.html

# 审计单个 BOM：输出 Markdown 审计报告（物料明细 + 分级问题清单 + 建议）
python -m easybom audit cases/problem_board.csv -o output/problem_audit.md

# 输出路径后缀为 .docx 生成 Word 表格、.html 生成自包含网页；.md（或无后缀）仍输出 Markdown 文本
python -m easybom audit cases/problem_board.csv -o output/problem_audit.docx
python -m easybom audit cases/problem_board.csv -o output/problem_audit.html

# 全规则演示板：v1 埋入演示规则集内的问题，修订后 v2 清零，再做改版对比
python -m easybom audit cases/demo_all_v1.csv -o output/demo_all_v1_audit.docx
python -m easybom audit cases/demo_all_v2.csv -o output/demo_all_v2_audit.docx
python -m easybom diff cases/demo_all_v1.csv cases/demo_all_v2.csv -o output/demo_all_diff.docx

# 多板汇总：按料号/参数归并数量，输出分类统计与归并清单
python -m easybom merge cases/clean_minimal_board.csv cases/problem_board.csv -o output/merged.md

# 批量审计一个目录：递归扫全部 CSV/XLSX，出一张汇总表（行数 / E·W·I / 主要问题 / 规则排行）
python -m easybom audit-dir output/.bridge -o output/batch_summary.md --details output/batch_reports

# 归并清单导出 CSV（分类/参数值/封装/料号/位号/数量/估算金额/来源工程，UTF-8 BOM）
python -m easybom merge cases/clean_minimal_board.csv cases/problem_board.csv -o output/merged.csv

# 两版对比：列出新增、删除、变更与位号差异，并先给出「高风险变化」
python -m easybom diff cases/board_v1.csv cases/board_v2.csv -o output/diff.md

# 导出采购核对表 CSV（UTF-8 BOM，可直接用 Excel 打开）；带 --catalog 时把供应链命中项并入待确认项
python -m easybom checklist cases/problem_board.csv -o output/checklist.csv
python -m easybom checklist cases/demo_all_v1.csv --catalog cases/supply_catalog_sample.json -o output/checklist_supply.csv

# 从 EDA 工程直接审计：桥接导出多图页 BOM 后复用 audit 流程
python -m easybom audit-project 工程.eprj3 -o output/board_audit.docx
# 多工程：-o 视作目录，按工程名分别写报告；--format 选 md/docx/html
python -m easybom audit-project 甲.eprj3 乙.eprj3 -o output/reports --format docx

# v0.4：导出修订 BOM（应用自动修复）/ 整机 BOM / CI 门禁
python -m easybom cpl-check cases/clean_minimal_board.csv cases/cpl_demo.csv -o output/cpl_demo.md
python -m easybom cpl-check cases/clean_minimal_board.csv cases/cpl_demo_mismatch.csv -o output/cpl_demo.json --strict
python -m easybom fix cases/problem_board.csv -o output/problem_fixed.csv --record output/problem_fixed_record.json
python -m easybom product output/product.json --variant standard -o output/product_bom.csv
python -m easybom gate cases/clean_minimal_board.csv cases/problem_board.csv --fail-level error --rule-pack strict --json
```

> 不接入大模型时，报告末尾使用本地规则摘要，主流程完全离线可跑。

## 真实工程接入

最常见的用法是一条命令从工程跑到报告，前提是本机已安装并**打开**嘉立创 EDA 专业版（桥接通过运行中实例的本地管道通信）：

```powershell
python -m easybom audit-project "C:\Users\me\Desktop\工程\工程.eprj3" -o output/board_audit.docx
```

终端会打印读取摘要，例如：`工程总数：1，成功 1，失败 0`，并列出物料数与图页数。工程读取失败时摘要给出具体原因（如 `未发现运行中的 EDA 桥接管道；请先打开嘉立创 EDA 专业版`），全部失败时命令返回非零退出码，便于脚本判定。

桥接层通过本机 Node 调用 EDA 安装目录内的 CLI Node 入口，读取 `.eprj3` 工程并导出 BOM CSV；JS 脚本只读工程，不回写原理图或 PCB。正式链路只依赖 `tools/wait_ready.js` 与 `tools/export_bom.js` 两个脚本。也可以在 Python 里直接调用：

```python
from easybom.bridge import load_project_bom, load_projects_bom

# 单个工程
items, evidence = load_project_bom("工程.eprj3", "output/工程_bom.csv")

# 多个工程串行加载：逐个进入/退出，单工程失败只记录证据，不阻断其余工程
results, evidences = load_projects_bom(["甲.eprj3", "乙.eprj3"])
```

桥接会遍历工程内全部图页逐页导出，再按位号集合去重、跨页同料号归并；同路径已有会话会被复用，本次新建的 CLI 会话在导出后自动关闭回收。多工程串行编排由 `load_projects_bom` 负责，各工程独立导出目录、证据按工程聚合。同料号跨页/跨工程封装族不一致由审计规则 `mpn_conflict` 报出。极端多开场景仍建议先清理残留 render 会话；网络表/引脚/坐标/焊盘接口已只读探测确认可读，net 一致性、参数回填、位号-PCB 对照列入下阶段增强，当前主链路仍只读 BOM 制造表。

## 样例案例

| 案例 | 文件 | 用途 |
|---|---|---|
| 干净最小系统板 | `cases/clean_minimal_board.csv` | 展示无明显问题时的审计报告 |
| 问题板 | `cases/problem_board.csv` | 命中重复位号、缺封装、数量异常、缺参数值 |
| 改版对比 | `cases/board_v1.csv` / `cases/board_v2.csv` | 展示新增、删除、改值和位号变化 |
| 全规则演示板 | `cases/demo_all_v1.csv` / `cases/demo_all_v2.csv` | v1 一块极简板埋入演示规则集内的问题，v2 逐条修订后清零，用于演示审计→改版→复核→对比闭环 |
| 开源平台分级板 | `cases/openhardware/`（5 块 XLSX，16/76/132/193/317 种） | 不同器件规模下的解析、审计与汇总稳定性验证，来源见目录内 README |

全部样例按 L1 BOM 样例 / L2 EDA 工程样例两层登记，名称、规模、CLI 状态与来源见 [`cases/SAMPLES.md`](cases/SAMPLES.md)。

### 46 块真实开源板的回归结论

20 个嘉立创开源工程、46 块板、1757 行物料，用同一套脚本跑了改前/改后两遍（只换规则代码，不换数据）：
**Error 21→20、Warning 267→125（-53%）、Info 508→495**。降下去的主要是误报（缺 MPN 但能下单、
极性逐行刷屏、位号跳号、库命名差异），同时新增 `purchase_key_missing` 和继电器/蜂鸣器参数检查，
真问题没有被一起放过——S18/S15/S20 三块板各抓到一处「同料号不同容值/尺寸」的贴片错料风险。

逐条改动依据、每块板明细、仍未解决项见 [`docs/results-20boards.md`](docs/results-20boards.md)；
复现：`python tools/audit_samples.py --tag after && python tools/compare_audits.py`。

缺陷演示在副本上注入，不改原始 BOM。五块板注入方案共 38 条改动，分散覆盖全部 25 条离线规则（含替代料缺条件、DNP 标记、系列名料号、关键参数缺失、极性标注缺失、无可采购料号、零数量未标注；替代料/装配状态列只在方案用到时补列）；清单逐条记录规则、目标位号、改动前后与原因；8 条供应链规则依赖数据源字段，由 `cases/supply_catalog_sample.json` 本地目录样例在离线测试中逐条复现，不在五板 XLSX 注入方案内。

```powershell
# 生成指定板缺陷副本与注入清单（产物落在 output/，不入库）
python tools/inject_defects.py cases/openhardware/board1_16_bluetooth_ai_robot.xlsx output/defects
```

## 目录

```
easybom/        主程序：模型、读取、规则、汇总、对比、报告、CLI、EDA 桥接层
tools/          EDA CLI 只读探活/导出 JS 脚本；`inject_defects.py` 在副本上注入可控缺陷用于演示
tests/          pytest 测试案例
cases/          样例 BOM；`cases/openhardware/` 为五块开源平台分级案例（16/76/132/193/317 种）
docs/           设计方案、验收表、路线、合规对照
output/         生成的报告与清单（默认不纳入版本库）
```

## 供应链校验（可选：立创商城实时查询 / 离线目录）

审计分两层：**离线规则层**始终运行、不依赖任何外部服务；**供应链校验层**默认关闭，传 `--lcsc`（立创商城实时查询）或 `--catalog`（本地目录）才启用；用审计台页面时，勾上模式卡下方的「供应链校验：联网核对立创商城」等价于 `--lcsc`。不传时报告明确标注「供应链校验：未启用」，不会假装核对过库存与停产状态。

启用后新增的 8 条检查（接口不给的字段自动跳过，不猜）：

| 规则 | 级别 | 检查内容 |
|---|---|---|
| `part_not_found` | Warning | 料号在库中查不到（写错、下架或不在该库） |
| `part_lifecycle_risk` | Warning | 已停产（EOL）或不推荐用于新设计（NRND） |
| `stock_insufficient` | Warning | 当前库存低于本行需求（附交期） |
| `single_source` | Warning | 无替代料，属单一来源 |
| `footprint_supplier_mismatch` | Warning | 商城封装与 BOM 封装明显不兼容（两边都能识别才判） |
| `moq_below` | Info | 需求低于最小起订量，需凑单 |
| `price_missing` | Info | 取不到价格，成本核算不完整 |
| `rohs_risk` | Warning | 标注为非 RoHS 合规 |

### 方式一：立创商城实时查询（`--lcsc` / 审计台开关，免账号、免 Key）

```powershell
# 单块板子开启实时供应链核对（库存 / 价格 / 生命周期 / RoHS / 封装 / 替代料数）
python -m easybom audit output/.bridge/S13_LiangShan/S13_LiangShan_bom.csv -o output/lcsc_S13.md --lcsc

# checklist / audit-dir / audit-project 同样支持 --lcsc
python -m easybom checklist cases/board.csv --lcsc -o output/checklist_lcsc.csv
python -m easybom audit-dir output/.bridge -o output/batch_lcsc.md --lcsc
```

审计台页面里的用法：勾上「供应链校验：联网核对立创商城」后，当前结果立刻用同一份 BOM 重算并显示状态行（不用重新上传），取消勾选即恢复纯离线；切换不影响三档 AI 模式，导出的 HTML / Word 报告也带这行状态。HTTP 接口：`/api/audit`（JSON 加 `lcsc: true`）、`/api/audit-file?lcsc=1`、`/api/supply` `{enabled}`（切换并重算）。

数据来自立创商城网页端的两个公开查询接口（不需要登录、不需要 API Key）：`so.szlcsc.com/query/product` 按 C 编号查商品，`icsearch.szlcsc.com/pc/p/sub/search/num` 批量查替代料数。实测字段映射：

| 立创接口字段 | 规则里的含义 |
|---|---|
| `stockNumber` | 库存（低于本行需求 → `stock_insufficient`） |
| `productPriceList` 最低档单价 | 价格（取不到才报 `price_missing`） |
| `minBuyNumber` | 起订量（需求低于它 → `moq_below`） |
| `productCycle` / `isMarkAutoOffShelves` | 生命周期（`stop_product`、自动下架 → EOL，→ `part_lifecycle_risk`） |
| `rohsLabal` | RoHS（只认明确标记；商城没标留空，不误报） |
| `encapsulationModel` | 商城封装，与 EDA 封装名做保守兼容判定（→ `footprint_supplier_mismatch`） |
| `subNum`（替代料接口） | 替代料数（=0 → `single_source`） |

**匿名额度与断点续查（重要）**：立创商城对未登录的网页端查询有次数限制——实测同一 IP 连续查约 20 多个料号后，接口返回 `code=411 强制用户登录`。EasyBOM 对此的处理：

- 识别 411 为「额度受限」而不是查询失败：立即停止联网（不刷接口），剩余料号整条跳过，**不会误报** `part_not_found` 或其它供应链结论；
- 已查结果实时落本机缓存（`%APPDATA%\easybom\lcsc_cache.json`，默认 24 小时内有效；命中缓存不耗额度）；
- 报告页眉如实写：「已核对 23（实查 0、缓存 23）、未核对 13（立创商城匿名额度受限，进度已缓存，重跑自动续查）」；
- 稍后重跑同一条命令：已缓存的料号直接命中，只查还没缓存的料号——多跑几次（或等额度恢复 / 换网络）即可把整板查完；
- 登录用户可选：把浏览器里 szlcsc.com 的 Cookie 放进环境变量 `EASYBOM_LCSC_COOKIE` 以提高额度（不填也能用）。

所以 `--lcsc` 适合小中板一次查完；大工程配合缓存分批续查；完全离线、可复现的演示与测试继续用 `--catalog` 本地目录（字段格式相同）。注意这两个接口是商城网页前端内部接口而非官方开放平台 API，商城改版可能变动字段，解析层对缺失字段按「未知」跳过而不是猜。

### 方式二：离线目录 `--catalog`（不需要任何账号，结果可离线复现）

```powershell
python -m easybom audit cases/demo_all_v1.csv --catalog cases/supply_catalog_sample.json -o output/supply_demo.md
```

本地目录格式见 `cases/supply_catalog_sample.json`，字段与真实接口返回一致（`stock`/`lifecycle`/`price`/`moq`/`rohs`/`alternatives`/`package`）。

### 换别家数据源

实现一个类即可（`easybom/lcsc.py` 的 `LcscProvider` 就是现成范例），规则层不用改：

```python
from easybom.supplier import PartInfo, SupplierProvider

class JlcApiProvider:
    name = "嘉立创商城"
    enabled = True

    def lookup(self, part_number: str) -> PartInfo | None:
        # 调接口，把返回字段映射进 PartInfo；查不到返回 None；网络错抛异常
        ...

    def close(self) -> None:
        ...
```

然后把该实例传给 `audit_items(items, provider=provider)` 即可，8 条规则自动生效。

## 可选大模型解读

主流程不依赖大模型；未配置环境变量时，报告使用本地规则摘要。需要启用模型解读时，配置 OpenAI 兼容接口：可在项目根放本地 `.env`（样例见 `.env.example`，已被忽略），或直接设环境变量：

```powershell
# 主用：DeepSeek
$env:EASYBOM_AI_BASE_URL = "https://api.deepseek.com"
$env:EASYBOM_AI_API_KEY = "你的接口密钥"
$env:EASYBOM_AI_MODEL = "deepseek-flash"

# 备用：智谱 GLM（可留空；留空则只走主用）
$env:EASYBOM_AI_BACKUP_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
$env:EASYBOM_AI_BACKUP_API_KEY = "另一家的接口密钥"
$env:EASYBOM_AI_BACKUP_MODEL = "glm-4-flash"
```

- 模型名填平台提供的模型标识（如 `deepseek-flash`、`glm-4-flash`），不要填成项目名称。
- **当前实测记录**：仅 DeepSeek `deepseek-flash` 于 2026-12-20 完成真实调用（2 批、12 行八列表，约 8.1 秒），命令、预期结构、输出摘录与脱敏 JSON 见 [docs/模型实测记录.md](docs/模型实测记录.md)；备选厂商只完成了配置兼容与自动切换代码，尚未实测。
- **主备自动切换**：按 主用 → 备选 顺序尝试，主用超时/报错/额度用尽时自动切备选，两家都失败才回退本地规则摘要。报告「AI 整改建议」段会写明这段文字出自哪家模型；发生切换时附一句切换原因。
- 两家都走 OpenAI 兼容的 `/chat/completions`，换厂商只需改地址/密钥/模型名，不改代码。
- **思考开关** `EASYBOM_AI_THINKING` / `EASYBOM_AI_BACKUP_THINKING` 取 `auto`（默认）、`off`、`on`：`auto` 只对 DeepSeek 端点关思考（其 `thinking` 是专有字段，别家不认识会报 400）；GLM 的 `glm-4.5-flash`/`glm-4.7-flash` 默认开思考会挤占正文额度，需要设 `off`；`glm-5.4` 这类“始终思考”的模型不支持关闭，必须留 `auto` 或填 `on`。
- **超时** `EASYBOM_AI_TIMEOUT` 默认 45 秒：实测国产模型在千字级审计提示词下约需 20 秒，设 20 秒会卡在边界上被误判为失败。
- 规则引擎完成定级，模型只复核规则结果，并在问题相关的物料行上补充待人工核对的线索；不新增 Error/Warning/Info 定级，不绕过规则下结论。请求已关闭深度思考，避免推理令牌挤占正文额度。
- 每条问题先保留规则兜底建议；接入模型后，报告末尾「AI 整改建议」按固定格式输出：一行结论概览（明确错误/风险疑点/信息不足各几条）+ 一张八列表格（位号｜类别｜检查项｜发现｜证据｜风险｜建议动作｜人工确认）。Markdown、Word、HTML 三种报告都把该表格渲染成真实表格，可直接当待确认清单逐列核对。模型不自动选料、不推荐替代料、不修改电路或 PCB，不编造库存/价格/规格书结论。密钥只放环境变量或本地 `.env`，不写入仓库。

## 测试

```powershell
pytest -q
```

预期结果：`517 passed`。用例覆盖 BOM 解析、器件分类推断、重复位号、缺字段、汇总、改版对比、采购表、归并清单 CSV、Word 报告导出、HTML 报告导出、桥接路径匹配、跨页去重合并、多工程串行编排与失败隔离、`audit-project` 报告落盘与失败隔离、`audit-dir` 目录批量审计（隐藏文件/pages 跳过、坏文件不中断、单文件报告镜像落盘）、GBK 编码 CSV 读取、报告来源追踪（生成时间/规则集版本/模型状态）、改版风险分级（删除/封装/料号/数量突变/新增）、采购核对表待确认项、五板批量产物清单、平台表头兼容、XLSX 多工作表读取、数量列无法识别提示、被动器件参数单位/数码法等价归一、封装族与器件类别矛盾检查、问题清单分组聚合、缺陷注入器（五板方案覆盖全部 25 条离线规则、分级一致、扩展列按需补列）、模型离线回退与主备切换、供应链数据源接入（默认零影响 / 接入后 8 条规则逐条命中 / 缺失字段不误判 / 单料号异常不中断 / 封装兼容判定），以及立创商城实时数据源（真实报文形状字段映射 / 查无此料与 411 额度熔断区分 / 断点续查命中缓存 / 替代料接口降级 / 缓存过期与损坏容错）、审计台页面供应链开关（默认关闭不联网 / 勾选后状态行与供应链问题 / 关闭恢复纯离线 / 重开全走缓存不再联网 / 切规则不丢开关 / 导出报告带状态行），DNP/选装变体识别、零数量未标注、替代料缺条件、关键参数缺失、极性方向提示、系列名料号识别及其收窄边界（测试点/RJ45/变压器/跳线不误报），以及演示板 v1 命中演示规则集 / v2 清零的回归断言、BOM↔CPL 一致性检查（CSV/XLSX 解析、角色跳过、缺失/多余/重复/DNP/坐标字段/封装/数量规则、CLI 与页面 API）、AI 动态分批与输出校验重试、立创供应链覆盖率状态拆分。

## 复现说明

### 1. 离线主流程（不依赖 EDA、不依赖模型）

```powershell
git clone https://github.com/MYY2798/easybom.git
cd easybom
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest -q                      # 预期 517 passed

# 审计样例问题板，生成 Markdown 报告
python -m easybom audit cases/problem_board.csv -o output/problem_audit.md

# 两块板归并汇总（Markdown 报告；后缀 .csv 时导出归并清单表格）
python -m easybom merge cases/clean_minimal_board.csv cases/problem_board.csv -o output/merged.md

# 两版改版对比
python -m easybom diff cases/board_v1.csv cases/board_v2.csv -o output/diff.md

# 采购核对表
python -m easybom checklist cases/problem_board.csv -o output/checklist.csv
```

`cases/openhardware/` 下五块真实开源板 XLSX 可直接用 `audit` 审计；缺陷副本由 `tools/inject_defects.py` 在副本上生成，原始板不被改动。

### 2. EDA 工程接入（可选前置）

- 需安装最新版嘉立创 EDA 专业版；桥接通过本机 Node 调用其 CLI 入口，读取 `.eprj3` 工程并导出 BOM CSV。
- 不装 EDA 也能复现离线审计、汇总、对比与核对表；桥接证据与限制见 `DEV_LOG.md` 和 `docs/acceptance.md` 的 A9 项。

### 3. 模型解读（可选）

- 适配器走 OpenAI 兼容 `/chat/completions`；已验证一家厂商：DeepSeek `deepseek-flash`。
- 请求关闭深度思考（`thinking.type=disabled`），`max_tokens=1600`，超时默认 45 秒（`EASYBOM_AI_TIMEOUT` 可调）；提示词附带问题相关物料行字段，要求模型按固定八列表格输出，无法判断的写「无法判断／需工程师核对」，避免猜测。未配置密钥或调用失败时自动回退本地规则摘要，不阻断报告。
- 密钥只放本地 `.env` 或环境变量，不写入仓库、日记与报告。

## 反馈与联系

遇到安装问题、疑似误报/漏报、嘉立创 EDA 兼容性问题或有功能建议，欢迎反馈：

- **GitHub Issues（推荐）**：<https://github.com/MYY2798/easybom/issues/new/choose> ，按模板填写并附脱敏信息，便于公开追踪和后续回归；
- **邮箱（备用）**：<a124739760@foxmail.com> ，主题建议写 `【EasyBOM 反馈】+ 问题简述`，适合没有 GitHub 账号的用户。

反馈时请提供：EasyBOM 版本、EDA 版本、脱敏后的输入片段、实际结果/预期结果与复现步骤；**不要发送未脱敏的客户资料、采购价格或 API Key**。

EasyBOM 不会自动把工程文件或审计结果发送给开发者；只有你主动通过上述任一渠道提交的内容才会被看到。

## 推进路线

见 [docs/roadmap.md](docs/roadmap.md)：按 20、80、150、220、300 器件五块开源板案例分批推进，每轮进度写入 `DEV_LOG.md` 并推送 GitHub。

## 开发记录

见 [DEV_LOG.md](DEV_LOG.md)。




