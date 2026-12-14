# 开发日记

## 2026-12-13

- 确定项目方向：EasyBOM · 硬件工程物料与改版审计助手，工具生态赛道。
- 梳理功能边界：审计、多板汇总、改版对比、采购清单与报告；不做自动选料、布线与硬件修改。
- 本机环境核查：Git 已安装；存在 Python 3.8 与 Python 3.14 Alpha，准备安装稳定 Python 3.12；嘉立创 EDA 当前为 2.2.40.8，需升级到 4.1.128。
- 建立项目目录骨架、README、设计方案、验收表与初始依赖清单。
- 本机已安装稳定 Python 3.12.10，项目虚拟环境 `.venv` 已创建，pytest 冒烟测试通过；依赖 openpyxl、pytest。
- 已建立项目目录：`easybom/`、`tests/`、`cases/`、`docs/`、`output/`，并初始化本地 Git 仓库（身份信息待 GitHub 账号确认后配置）。
- 核实旧 `.epro` 工程为 ZIP 包，内部含 `SHEET/*.esch`、`PCB/*.epcb`、`SYMBOL/*.esym`、`FOOTPRINT/*`；新版 EDA 安装后需另存为 `.eprj3`。
- EDA 已升级到 4.1.128（package.json：`4.1.128.eafc08c8`）；安装包 SHA256 与官方响应头一致。
- CLI 已跑通：`lceda-pro doctor` 返回 `ok:true`；`open --headless true` 可创建会话；`session list` 能看到 alive 会话；`invoke` 可在编辑器命令空间执行 JS。
- 已核实 BOM 接口：`eda.sch_ManufactureData.getBomFile(fileName, fileType, ...)`，返回 File/undefined；接口为 beta。原理图器件读取前需先通过 `dmt_Schematic.getAllSchematicPagesInfo()` 取图页 UUID，再用 `dmt_EditorControl.openDocument(uuid)` 激活图页。
- 旧工程格式：`.eprj` 为 SQLite 数据库；`.epro` 为 ZIP（内含 `SHEET/*.esch`、`PCB/*.epcb`、`SYMBOL/*.esym`）。新版 CLI 打开旧 `.eprj` 后文档树暂未取到图页，需要在 GUI 中打开并另存/迁移为 `.eprj3` 后再稳定读取。
- 已在赛事活动页提交立项：赛道为工具生态赛道，项目名称为 `EasyBOM · 硬件工程物料与改版审计助手`；页面状态显示“审核中”。立项简述覆盖场景痛点、审计/汇总/对比功能边界、CLI 与 `.eprj3` 接入方案，以及三类真实工程验证计划。
- 已创建 GitHub 公开仓库 `MYY2798/easybom`；本地提交已推送到 `origin/master`，包含项目骨架、核心功能与样例案例。
- 已完成离线核心骨架：BOM 模型、CSV/XLSX 表头归一、审计规则、多板归并、改版对比、Markdown 中文报告与 CLI（`audit` / `merge` / `diff`）。
- 已补充 4 份样例 BOM：干净板、问题板、两版改版板；pytest 7 项通过。
- 已确定补充要求：项目周期按一个月推进；每次合作完成的进度都要写入本日记并推送 GitHub；测试板优先从嘉立创开源硬件平台获取；规划 20、80、150、220、300 器件五块分级案例。
- 工程化约束：真实开源板默认不伪装为缺陷板；原始 BOM 保持不变，缺陷在副本中按规则注入，并在日记记录来源、器件数、注入缺陷类型和审计命中结果。
- 大模型定位为可选增强：只做审计结果中文解读和建议归纳，不做自动选料、替代料推荐或硬件修改；未配置密钥时主流程离线可跑。
- 已完成 `easybom.ai` 适配器骨架：支持 OpenAI 兼容环境变量配置；未配置密钥或调用失败时回退本地规则摘要；新增回退测试，当前 7 项测试通过。
- 大模型接入暂定首选 DeepSeek；密钥不必在第一阶段获取，先完成离线审计和小/中规模板子案例，演示视频前完成一次真实模型调用验证即可。
- 立项状态复查：仍为“审核中”；赛道与项目名称回显正确。
- 参考赛事群交流后确定取舍：采纳“CLI 读取原生工程、连续 Git 记录、建议由人工确认”的做法；不跟进自动摆器件/自动绕线等高风险链路，也不依赖多模型订阅或非官方中转渠道。
- 待办：下一轮先收集约 20 器件开源板，整理真实 BOM 与缺陷副本；随后依次推进 80、150、220、300 器件板；同时补汇总 CSV/HTML 导出、演示视频和最终提交材料。
