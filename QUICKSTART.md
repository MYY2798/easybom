# EasyBOM 快速上手（Windows 安装包）

## 1. 安装与启动

1. 双击 `EasyBOM-Setup-v0.6.7-x64.exe`，按向导完成安装（默认装到当前用户目录，不需要管理员权限）。安装包已内置 Python 运行时与本地服务，**不需要自己安装 Python 或配置虚拟环境**。
   > 当前安装包未做商业代码签名，Windows 首次运行可能弹出 SmartScreen 提示；点“更多信息 → 仍要运行”即可。
2. 从开始菜单或桌面打开 **EasyBOM**；启动器会自动启动本地审计服务（仅监听 `127.0.0.1`，默认 8787，被占用会自动换端口）。
3. 点击 **打开审计工作台** 即可在浏览器中审计 BOM。

> 关闭启动器会停止本次由它启动的本地服务；再次打开会复用仍在运行的服务。

## 2. 安装嘉立创 EDA 扩展

1. 在启动器点击 **安装 EDA 扩展**（会打开扩展包所在文件夹并复制路径）。
2. 在嘉立创 EDA 专业版中进入 设置 / 高级 → 扩展管理 → 导入扩展，选择 `easybom_v0.6.7.eext`。
3. 打开工程后点击菜单 **高级 → EasyBOM → BOM 审计…**，审计台会以面板形式打开并支持点击问题定位原理图/PCB。

## 3. 第一次审计

- 在审计台拖入或选择 BOM（CSV/XLSX）；
- 默认只跑离线规则，不联网、不需要 AI Key；
- 需要模型复核时，可在页面里配置自己的 API Key，或使用已登录的 DeepSeek 网页版模式；
- 需要实时核对库存/价格/生命周期时可开启立创商城实时查询（未登录时有匿名额度限制）；
- 审计完成后，在结果区「采购料号参数交叉核对」里选择本地参数目录 JSON（示例见仓库 `cases/verify_catalog.json`），点击「开始参数核对」，即可核对 R/C/L 参数、封装与料号身份；证据编号可点击回查原始值/归一值/来源。

## 4. 环境诊断

启动器里点击 **运行诊断**，或命令行执行：

```powershell
easybom doctor
```

诊断不会输出 API Key、Cookie 或完整 BOM。

## 5. 卸载与数据

在 Windows「设置 → 应用」卸载 EasyBOM，或打开安装目录里的 `EasyBOM-Uninstall.exe`。
卸载时会询问是否保留 `%APPDATA%\easybom` 中的配置、规则与用户数据。

## 6. 便携版

`EasyBOM-Portable-v0.6.7-x64.zip` 解压后直接运行 `EasyBOM.exe` 即可，无需安装。

## v0.6.1 参数核对面板

- 参数目录支持 JSON / CSV / XLSX，可点「下载目录模板」按表头填写；
- 勾选「复用本次供应链结果」可复用本机立创商城缓存，不会重新联网；
- 概览展示六项可信度指标（身份匹配率、设计要求完整率、目录参数完整率、可比较率、核对完成率、符合率），旧覆盖率仅作兼容参考；
- 检查项明细可按状态筛选，并可导出未完成清单 CSV。

## v0.6.2 工程实例同步与 EDA 深化

- 从 EDA 工程采集统一快照（原理图图页 + PCB 器件 + 板信息），生成每个位号的统一实例索引（支持 BOM 一行多位号拆分、多板同位号歧义标记）。
- 工程修改后自动检测变化并逐字段列出前后值，旧结果标记 Stale；页面提供「重新核对相关器件」（增量）与「全量重新审计」。
- 增量复审保留未受影响行问题并重映射 BOM 行号，全局规则全量重算，与全量结果不一致时自动回退。
- 问题支持人工豁免/恢复，问题状态 Open / Resolved / Changed / Stale / Removed / Waived / Unverified；多标签页/多工程状态按 auditId 隔离。
- CLI：`easybom project-snapshot 工程.eprj3 -o snapshot.json`、`easybom instances BOM --snapshot snapshot.json -o instances.json`。

## v0.6.3 多源工程一致性检查

- 审计结果区新增「多源工程一致性 · 原理图 / PCB / BOM / CPL / 采购核对」面板：选择分级模板（个人打样 / 工程严格 / SMT 批量 / 完整生产），上传工程快照 JSON、PCB 导出清单（CSV/XLSX）、CPL 坐标、参数目录（可选），或勾选「复用最近一次参数核对」。
- 在嘉立创 EDA 内打开审计台时，不选工程快照文件会自动读取当前工程快照；缺少的数据源会记入「未执行」并在矩阵中显示 `?`，不会当作通过。
- 输出一致性矩阵（✓ / ✗ / ? / —）、检查总清单与 14 条跨源规则问题列表，可下载 JSON 与 Markdown 报告；缺必需数据时结论为 `INCOMPLETE`，存在阻塞问题为 `BLOCKED`，需人工确认事项为 `REVIEW`，全部满足为 `PASS`。
- CLI：`easybom consistency BOM.csv --snapshot snapshot.json --pcb pcb.csv --cpl cpl.csv --profile strict -o 报告.html`（`--json` 输出 JSON，`--strict` 在 BLOCKED / INCOMPLETE 时返回 1）。

## v0.6.4 打样前一键检查

- 审计结果区顶部新增「打样前一键检查」：选择交付场景模板（个人打样 / SMT 贴片 / 工程严格 / 企业批量生产 / 仅离线检查），点击后自动汇总 BOM 审计、数量与位号、参数核对（复用最近一次结果或所选目录）、多源一致性（复用已选工程快照/PCB/CPL/目录）、供应链与成本估算（复用当前会话供应链结果）。
- 输出四种交付状态：`PASS` 通过 / `REVIEW` 需人工确认 / `BLOCKED` 存在阻塞问题 / `INCOMPLETE` 缺少必需资料；状态可并存，缺失数据不会显示为通过。
- 页面展示检查清单、已完成必需检查 N / M、阻塞问题与待确认事项，可下载 JSON / Markdown 报告；CLI：`easybom preflight BOM.csv --cpl cpl.csv --profile smt --json --strict`。

## v0.6.5 生产交付中心

- 打样前一键检查结果页新增「导出生产交付包」「导出内部完整包」：生产包用于发给工厂，不含内部参考价格、采购历史、内部审核记录与完整证据链；内部完整包用于项目归档，保留参考价格明细、内部审核记录与完整证据链。
- 交付 ZIP 按 `00_交付说明 / 01_BOM / 02_贴片装配 / 03_采购 / 04_审计报告 / 05_工程变更 / 06_证据` 分目录（v0.6.6 起对齐文档规范并带项目根目录），附 `manifest.json` 与 `SHA256SUMS.txt`。
- CLI：`easybom package BOM.csv --cpl cpl.csv --profile smt --mode production -o delivery.zip`；`easybom package-check delivery.zip` 校验目录、manifest、SHA256 与对外生产包脱敏约束。

## v0.6.6 遗留问题闭环

- **真实 PDF 报告**：交付包 `04_审计报告/综合审计报告.pdf` 由内置 reportlab 直接生成（中文自动回退字体、页码页脚），不再依赖浏览器打印；对外生产包不输出价格明细。
- **文档交付目录**：ZIP 根目录 `EasyBOM_<工程>_<变体>/`，内含 `00_交付说明 / 01_BOM / 02_贴片装配 / 03_采购 / 04_审计报告 / 05_工程变更 / 06_证据`、`manifest.json`、`SHA256SUMS.txt`；`package-check` 同时兼容旧 v0.6.5 扁平包。
- **工程变更**：`05_工程变更` 提供修复记录 JSON、变更摘要 CSV 与版本对比报告 HTML；CLI 可用 `--change-record change.json --previous-bom 上一版.csv` 传入显式变更记录与上一版 BOM。
- **企业批量模板**：新增批准物料（`--approved approved.json`）、变更记录（`--change-record change.json`）、豁免记录（`--waivers waivers.json`）与交付完整性四项必需检查；未批准/禁用料号阻塞交付，豁免记录缺少说明或批准人时转人工确认，有效豁免的不再阻塞。
- **页面入口**：打样前一键检查面板新增「批准物料清单 / 变更记录 / 上一版 BOM」三个文件选择框，导出交付包时自动复用。
