# EasyBOM 样例清单

样例按用途分两层。AI 复核与规则审计的直接输入是物料行（L1）；完整 EDA 工程只用于验证 CLI 提取 BOM / 网络 / 坐标链路（L2）。

- **L1 BOM 样例**：CSV / XLSX 物料表，离线可跑规则审计与 AI 复核，不要求复刻原理图或 PCB。
- **L2 工程样例**：本机嘉立创 EDA 工程（`.eprj3` 目录格式），经桥接 CLI 导出 BOM 后复用审计流程；工程二进制在本机，不随仓库分发。

## L1 开源平台分级板（`cases/openhardware/`）

按器件规模梯度收集的真实开源工程 BOM，来源链接见各板条目；原始工程保持不变，缺陷只在副本注入。

| 编号 | 名称 | 文件 | 物料种类 | 规模档 | 平台来源 |
|---|---|---|---:|---|---|
| B1 | 立创蓝牙模组插件版小智 AI 机器人 | `board1_16_bluetooth_ai_robot.xlsx` | 16 | 小（~20） | [链接](https://oshwhub.com/li-chuang-kai-fa-ban/ji-yu-li-chuang-kai-yuan-lan-ya-mo-zu-de-xiao-zhi-ai-dui-hua-ji-qi-ren) |
| B2 | 泰山派 RK3566-1F 金手指核心板 | `board2_76_taishan1f_core.xlsx` | 76 | 中（~80） | [链接](https://oshwhub.com/li-chuang-kai-fa-ban/tai-shan-pai-1f-jin-shou-zhi-he-xin-ban) |
| B3 | 庐山派 K230-CanMV 开发板 | `board3_132_lushan_k230.xlsx` | 132 | 中（~150） | [链接](https://oshwhub.com/li-chuang-kai-fa-ban/li-chuang-lu-shan-pai-k230-canmv-kai-fa-ban) |
| B4 | 泰山派 3M（RK3576）开发板 | `board4_193_taishan3m_rk3576.xlsx` | 193 | 大（~220） | [链接](https://oshwhub.com/li-chuang-kai-fa-ban/project_gzzvrwqn) |
| B5 | X86 架构 PC 电脑主板 | `board5_317_x86_mainboard.xlsx` | 317 | 大（~300） | [链接](https://oshwhub.com/oshwhub/dian-nao-zhu-ban) |

五板合计 **734** 个物料行，覆盖电阻、电容、电感、集成电路/模块、连接器、二极管、三极管、发光二极管、晶振、测试点、结构件、电池、磁珠、保险丝、麦克风、按键/开关、天线、蜂鸣器、麦克风等分类。

## L1 CSV 演示板（`cases/`）

| 名称 | 文件 | 行数 | 用途 |
|---|---|---:|---|
| 干净最小系统板 | `clean_minimal_board.csv` | 5 | 展示无明显问题时的审计报告 |
| 问题板 | `problem_board.csv` | 5 | 命中重复位号、缺封装、数量异常、缺参数值 |
| 改版对比 v1 | `board_v1.csv` | 3 | 改版对比旧版基线 |
| 改版对比 v2 | `board_v2.csv` | 4 | 改版对比新版（新增/删除/改值/位号变化） |
| 全规则演示板 v1 | `demo_all_v1.csv` | 18 | 埋入演示规则集内的问题 |
| 全规则演示板 v2 | `demo_all_v2.csv` | 15 | v1 逐条修订后清零，演示审计→改版→复核→对比闭环 |

## L2 本机 EDA 工程样例

工程文件在本机 `C:\Users\myy\Desktop\嘉立创\` 下，仅登记元数据，不入库。CLI 只认新版 `.eprj3` 目录工程。

| 编号 | 名称 | 工程路径 | 格式 | CLI 状态 | 物料 / 图页 | 备注 |
|---|---|---|---|---|---|---|
| P1 | 浇花_EasyBOM样例 | `C:\Users\myy\Desktop\嘉立创\浇花_EasyBOM样例\浇花_EasyBOM样例.eprj3` | `.eprj3` 目录 | 可读（回归通过） | 18 物料 / 2 图页 | 当前唯一可走桥接链路的真实工程 |
| P2 | 51 单片机核心板 | `C:\Users\myy\Desktop\嘉立创\51单片机核心板.eprj` | `.eprj` SQLite 老格式 | 不可读：CLI 图页返回 0；GUI 文件树可选中，但双击/链接均不触发载入 | — | 老格式在当前客户端无法打开，不能靠另存挽救 |
| P3 | GD32F103CBT6 最小系统 | `C:\Users\myy\Desktop\嘉立创\GD32F103CBT6最小系统.eprj2` | `.eprj2` SQLite 老格式 | 不可读：CLI 图页返回 0；GUI 打开后 main 图页画布空白、无器件 | — | 图页数据本就缺失（SQLite documents=0），转存也无可审计物料 |

## L2 开源工程样例（`cases/eda_native/`）

20 个来自嘉立创开源广场的真实工程，`.epro2` 包经桌面 EDA 导入、导出 BOM 后登记在 `cases/eda_native/manifest.json`（唯一真源，含每块工程的状态、图页数、物料数、按板明细）。

| 统计口径 | 数值（2026-12-15） |
|---|---|
| 工程数 | 20（全部 `audited`） |
| 原理图页数 | 177 |
| 按板拆分后板数 | 33（9 个多板工程：S20 11 板、S08/S18 各 4 板、S01/S07/S14 各 3 板、S05/S06 各 2 板、S10 1 板） |
| 唯一物料合计 | 1774 条（多板工程按板求和） |
| 审计报告 | 20 份项目级 + 32 份按板，均带 DeepSeek 复核 |

口径说明：多板工程一律按板出报告，项目级合并表只作整包物料总量统计——合并后跨板同号会被 `duplicate_designator` 误判，判定边界见 `docs/design.md` 4.3。

## 扩充目标与边界

- **目标**：L1 补到 10–20 块、总器件 1000+，覆盖更多分类与参数档位；每块登记名称、来源、行数、分类与审计分级计数。
- **L2 新增路径**：平台下载工程包（需登录态）后经 `sys_FileManager.importProjectByProjectFile` 导入，或在 EDA GUI 另存 `.eprj3`；CLI 不能凭空生成完整工程。
- **登录态闸门（本轮 GUI 实测）**：当前客户端为半离线访客身份，菜单栏、开始页、设置弹窗与右上角状态图标均未暴露可点击的账号登录入口；云端开源工程的打开/下载/另存依赖登录会话，凭证或扫码只能本人完成，CLI 与脚本拿不到登录态。登录后可行链路：浏览器 oshwhub 选板 → 专业版打开或下载工程包 → 另存 `.eprj3` → CLI 校验登记。
- **不做**：脚本批量生成完整大板——批量取库器件在 CLI 不可用、工程目录落盘受权限门控；自动摆器件 / 绕线 / 改板不跟进。
