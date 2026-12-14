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
- 已创建 GitHub 公开仓库 `MYY2798/easybom`；本地提交已推送到 `origin/master`，包含项目骨架、核心功能与样例案例。
- 已完成离线核心骨架：BOM 模型、CSV/XLSX 表头归一、审计规则、多板归并、改版对比、Markdown 中文报告与 CLI（`audit` / `merge` / `diff`）。
- 已补充 4 份样例 BOM：干净板、问题板、两版改版板；pytest 7 项通过。
- 已确定补充要求：项目周期按一个月推进；每次合作完成的进度都要写入本日记并推送 GitHub；测试板优先从嘉立创开源硬件平台获取；规划 20、80、150、220、300 器件五块分级案例。
- 工程化约束：真实开源板默认不伪装为缺陷板；原始 BOM 保持不变，缺陷在副本中按规则注入，并在日记记录来源、器件数、注入缺陷类型和审计命中结果。
- 大模型定位为可选增强：只做审计结果中文解读和建议归纳，不做自动选料、替代料推荐或硬件修改；未配置密钥时主流程离线可跑。
- 已完成 `easybom.ai` 适配器骨架：支持 OpenAI 兼容环境变量配置；未配置密钥或调用失败时回退本地规则摘要；新增回退测试，当前 7 项测试通过。
- 大模型接入暂定首选 DeepSeek；密钥不必在第一阶段获取，先完成离线审计和小/中规模板子案例，演示视频前完成一次真实模型调用验证即可。
- 参考赛事群交流后确定取舍：采纳“CLI 读取原生工程、连续 Git 记录、建议由人工确认”的做法；不跟进自动摆器件/自动绕线等高风险链路，也不依赖多模型订阅或非官方中转渠道。
- 待办：下一轮先收集约 20 器件开源板，整理真实 BOM 与缺陷副本；随后依次推进 80、150、220、300 器件板；同时补汇总 CSV/HTML 导出、演示视频和最终提交材料。

## 2026-12-14

- 技术进度：在新版 EDA 中把旧 `.epro` 浇花工程迁移为 `.eprj3` 工程，目录为 `Desktop\嘉立创\浇花_EasyBOM样例`；CLI `open` 可返回 `sessionId`、`renderId` 和工程路径。
- 测试结果：CLI 工程树读取到 2 个图页；主图页“浇花”遍历到 66 个图元（含网络标识和标题栏符号），BOM 接口导出 18 行采购物料 CSV；EasyBOM 解析该真实导出文件并生成审计报告。
- 测试结果：为 EDA 导出的 UTF-16 BOM、Tab 分隔和制造商料号表头补充兼容；新增对应离线测试。
- 技术进度：补充位号前缀/关键词分类推断；识别 `{Manufacturer Part!}` 类占位料号；检查 Comment 与 Value 不一致；区分制造商料号、供应商料号缺失；新增采购核对表 CSV 导出。
- 测试结果：新增占位料号、Comment/Value 不一致和采购表测试；真实浇花板 BOM 重新生成审计报告与核对表，当前 `10 passed`。
- 关键决策：接入层拆成 `easybom/bridge.py` + `tools/*.js`：Python 只负责调用本机 CLI、收集会话/图页/导出结果，JS 在 EDA 命令空间内只读工程并导出 BOM，业务审计仍复用现有解析与规则模块。
- 真实工程观察：浇花板 BOM 中 Q1/Q2 仍带 `{Manufacturer Part!}` 占位文本；部分电阻 Comment 与 Value 不一致；多行器件缺少制造商/供应商料号；后续规则需要区分占位料号、Comment/Value 一致性和料号缺失。
- 技术进度：清理多开残留会话后，Python 桥接在干净 EDA 实例中完成一次端到端导出：打开浇花 `.eprj3`、读取工程树元数据、选择主图页“浇花”、导出 BOM，EasyBOM 解析到 18 行物料。
- 关键决策：CLI 调用改为经本机 Node 执行 `resources/app/cli-node.js`，并通过本机 `JLCEDAPro*` 命名管道识别桥接 endpoint；图页元数据读取与图页打开/器件读取分阶段调用，避免单条 invoke 占用 60 秒预算。
- 测试结果：桥接导出的 `jiaohua_python_bridge.csv` 重新生成审计报告和采购核对表；离线 pytest 仍为 `10 passed`。
- 技术进度：桥接改为遍历工程全部图页逐页导出单页 CSV，再跨页合并；合并先按位号集合去重，跨页同料号才归并位号与数量，同一页内各行不强行归并，避免同阻值/同封装电阻被错误合并。
- 技术进度：会话管理加固；`session list` 按规范化路径匹配同路径 alive 会话复用；本次新建的 CLI 会话在导出完成后 `session close --destroy` 回收 renderer，用户在 GUI 打开的会话保持不动。
- 测试结果：真实浇花板跨页流程验证通过——主图页 18 行、空白分页 0 行，合并后 18 行；新建会话导出后自动关闭，未残留 alive CLI 会话。离线 pytest 增至 `15 passed`，新增路径归一、跨页去重合并、同页保留和 CSV 回写用例。
- 技术进度：把可选模型解读接入 `audit_report`：问题清单后追加“模型解读”段；调用成功展示模型分级归纳，未配置或调用失败时回退本地规则摘要，不阻断报告。
- 关键决策：模型只对既有规则结果做中文归纳，请求关闭深度思考（`thinking.type=disabled`），避免推理令牌挤占正文额度；模型标识使用平台模型名（`deepseek-flash`），项目名称不作为模型名。
- 测试结果：真实浇花板 BOM 经模型生成完整三段解读（风险优先级、待人工确认器件、整改建议）；离线回归清掉环境变量后 `15 passed`，回退路径正常。
- 技术进度：新增极简本地 `.env` 加载（标准库解析，不覆盖已有环境变量），`.env` 被 .gitignore 忽略，样例见 `.env.example`；离线测试删除环境变量后仍走回退路径，不被本地 `.env` 重新注入。
- 遗留问题：多工程串行切换、跨页网络/封装一致性核对和五块分级案例尚未覆盖；模型凭据仅保存在本地 `.env`，未做跨机同步。
