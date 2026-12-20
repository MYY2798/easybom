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
- 技术进度：从嘉立创开源平台详情页公开“BOM下载”按钮取到 XLSX，按物料种类数梯度归档五块案例到 `cases/openhardware/`：16（蓝牙小智机器人）、76（泰山派 1F 核心板）、132（庐山派 K230）、193（泰山派 3M RK3576）、317（X86 主板），来源链接与行数记入目录 `README.md`。
- 关键决策：平台 BOM 表头 `Name` 映射到内部 `comment` 字段；归档以 BOM 数据行（不含表头）计物料种类；原始工程不改，缺陷后续在副本注入。下载队列存在延迟落盘，逐块操作前先排空残留下载，避免错配上一工程文件。
- 测试结果：五块 XLSX 全部解析成功、位号齐全；规则审计随规模命中上升（Warning/Info 主要为缺制造商料号、位号跳号、分类未识别）；离线 pytest 增至 `18 passed`，新增平台表头兼容与行数断言用例。
- 技术进度：新增 `tools/inject_defects.py` 可控缺陷注入器。原始 BOM 保持不变，脚本读取原始 XLSX 在副本上按方案注入缺陷，并生成 manifest 清单（规则、级别、目标位号、行号、改动前后、注入原因）；副本与清单落在被忽略的 `output/defects/`，仓库只保留可复现脚本与原始案例。
- 关键决策：清空类缺陷必须直接写单元格 `.value = ""`（openpyxl 的 `cell(value=None)` 不会清空已有值）；位号跳号删除中间编号而非最大编号，否则最大号移除后区间内不再缺号；缺供应商料号选保留制造商料号的行，缺参数值选保留料号的行，避免连带触发“无法采购”的 Error。
- 测试结果：第 1 轮小板（16 种）副本注入 9 条缺陷，对应规则全部命中——重复位号、数量为 0、占位料号、缺制造商料号、缺封装、参数不一致、缺供应商料号、位号跳号、缺参数值。原始板 0 Error / 2 Warning / 3 Info，副本 2 Error / 8 Warning / 4 Info；已用 CLI 生成副本审计报告与采购核对表。离线 pytest 增至 `21 passed`，新增注入器副本可解析、声明规则命中、原始板不命中强规则、原始文件不被回写三类用例。
- 技术进度：README 补全复现说明——环境 Python 3.12 与依赖、`pytest -q` 预期 21 passed、audit/merge/diff/checklist 四条命令与产物、五块开源板清单、EDA 桥接可选前置条件、模型可选配置与已验证厂商记录；顶部补参赛话题、仓库链接与视频占位；验收表 A6 测试数勘误为 21。
- 技术进度：新增 `docs/demo_script.md` 演示分镜脚本，按 10 个镜头拆出操作、命令、预期输出与讲解词，附命令清单和录制注意事项，供手动录屏照做。
- 测试结果：复跑离线 pytest 仍为 `21 passed`；脚本引用的五个案例文件逐一核对存在；密钥/邮箱/手机号敏感扫描 0 匹配，`.env` 与 `output/` 未被跟踪。
- 技术进度：离线规则由 11 类扩到 16 类，新增数量与位号个数不一致（`quantity_ref_mismatch`）、相同料号可合并多行（`duplicate_part_row`）、位号前缀与器件分类不符（`designator_prefix_mismatch`）、同料号不同封装族冲突（`mpn_conflict`）、位号格式非法（`invalid_designator`）。
- 关键决策：料号冲突判据收窄到封装主类型（按 `-/_` 取首段并去平台序号后缀），忽略长宽尺寸与阻值写法差异；相同料号同封装族归为 Info 可合并行，不按错误处理；前缀不符为 Info 提示，非法位号为 Warning；频率单位 MHz/kHz/GHz 先剔除，避免其中 `mH` 被误判为电感。
- 技术进度：注入器补 `set_ref`（整列位号改写）与 `copy_row`（复制行到表尾、覆盖位号/封装）两个动作；五板方案分散覆盖全部 16 类规则，`copy_row` 新行数量置 1，避免沿用源行数量连带触发数量与位号数不符。
- 测试结果：离线 pytest 增至 `23 passed`，新增 5 条新规则单测与五板方案"声明规则均在副本命中"断言；五板缺陷副本逐条核对，方案声明规则全部命中，原始板不被回写。
- 技术进度：报告建议分层——每条问题保留规则兜底建议；接入模型后在「AI 整改建议」段由 DeepSeek 按位号逐条归纳可执行动作；prompt 要求输出风险优先级、待确认器件、逐条整改建议，仍不推荐替代料、不改电路 PCB。
- 测试结果：DeepSeek `deepseek-flash` 真实调用跑通，problem 板与五板副本均生成三段中文解读，整改建议按位号对应；无密钥或调用失败自动回退本地规则摘要。
- 测试结果：五板缺陷副本已批量导出审计报告与采购核对表（`output/defects/`，不入库）：16/78/133/194/318 行，问题 19/25/71/63/304 条。
- 技术进度：新增极简全规则演示板 `cases/demo_all_v1.csv` / `demo_all_v2.csv`，用于演示「审计 v1 → 按问题改版 → 复核 v2 → diff 对比」闭环。v1 一块板埋入全部 16 类规则；v2 逐条修订。
- 关键决策：CSV 多位号字段（如 `R1,R2,R5`）必须双引号包裹，否则位号逗号被拆成多列导致整行右移错位；同一料号只在需要演示冲突/重复行时拆分，修订版合并后避免连带触发。
- 测试结果：v1 17 行、20 条问题（Error 3 / Warning 11 / Info 6），规则集合覆盖全部 16 类；v2 修订后 15 行、0 问题；CLI 生成 v1/v2 审计报告与 v1→v2 diff（新增 3 / 删除 3 / 变更 11）；pytest 增至 `25 passed`，新增 v1 命中全集、v2 清零两条回归断言。
- 技术进度：模型解读输出加固——`max_tokens` 由 800 提到 1600；prompt 改为 Error/Warning 按位号逐条给可执行动作，Info 类合并成一段归纳，避免问题较多时逐条建议在中途被截断。
- 测试结果：重跑 v1 演示板报告，AI 段风险优先级、待确认器件、Error/Warning 逐条建议与 Info 归纳完整收尾，无截断；离线 pytest 仍为 `25 passed`。
- 关键决策：录屏分镜脚本仅作本地录制辅助，不纳入版本库；两份脚本移至被忽略的 `output/` 目录，README 去掉脚本路径引用，仓库只保留可复现的代码、案例与交付文档。
- 技术进度：新增 `easybom/report_docx.py` Word（.docx）报告导出；`audit` / `merge` / `diff` 三类报告均支持，CLI 按 `-o` 后缀分派——后缀为 `.docx` 生成 Word 文档，其余仍写 Markdown 文本，未指定路径时打印终端文本。
- 关键决策：原 Markdown 报告函数保持不动作为离线文本归档；Word 明细表与归并清单用 `Table Grid` 网格表格，标题微软雅黑、正文宋体，并显式设置 `w:eastAsia` 中文字体，避免默认西文字体下中文排版发虚；模型不可用时同样回退本地规则摘要。
- 测试结果：`requirements.txt` 新增 `python-docx>=1.1`；新增两条 docx 导出回归（audit 文档保留明细表与规则、diff 文档生成对比段落）；pytest 增至 `27 passed`。真实生成 v1/v2/diff 三份 `.docx` 核对：v1 明细表 18 行、Error 3 / Warning 11 / Info 6、AI 段完整收尾；v2 清零无问题；diff 新增 3 / 删除 3 / 变更 11。
- 技术进度：器件分类推断增强——扩充位号前缀词典（测试点、磁珠、电池、麦克风、连接器/接口、天线、SATA、DIMM 等），补充阻容感/晶振/连接器/测试点/电池/麦克风/结构件的文本与封装关键词；兼容 `YR82`/`YC13`/`FB23`/`YY1` 这类带板号前缀的位号（取末尾核心字母归类）；封装字段参与推断；仍识别不出时返回空串，交由 `missing_category` 规则提示。
- 关键决策：文本关键词优先于位号前缀（位号可能带板号前缀）；测试点判定先于连接器，避免 Test-Point 上的 USB 网络名被误判为连接器；连接器/排针与连接器/接口统一按连接器大类归并。
- 测试结果：五块原始板 `missing_category` 误报全部清零（board3 33→0、board4 17→0、board5 169→0）；新增 11 条分类推断单测覆盖板号前缀、封装关键词、各类器件与中性兜底；pytest 增至 `38 passed`；演示板 v1 仍覆盖全部 16 类规则、v2 修订后清零。
- 技术进度：注入器 `missing_category` 方案改为冷僻前缀 + 中性杂项文本（`MISC-01`），避免目标行被扩充后的分类词典反向识别；同步更新 README 与验收表测试数为 38。
- 技术进度：新增多板归并清单 CSV 导出。`summary.py` 加 `build_merge_csv`，列为分类/参数值/封装/制造商/制造商料号/供应商料号/位号/数量/估算金额/来源工程；`merge -o xxx.csv` 按输出后缀分派导出 CSV，其余仍出 Markdown/Word 汇总报告；沿用采购核对表的 UTF-8 BOM 写法，Excel 打开中文不乱码。
- 关键决策：归并行金额缺失时单元格留空、不补 0；位号与来源工程多值用 `, ` 拼接；CSV 列集对齐归并清单报告表格，便于与 Markdown/Word 报告逐条对照。
- 测试结果：新增 2 条归并 CSV 回归（表头与归并行/位号合并、CLI 写出且含两个工程来源）；pytest 增至 `40 passed`。顺带修 `problem_board.csv` R3 行缺失的一个空列——原行少写一列，`csv.DictReader` 按位置套表头导致料号/数量/分类错位；真实导出两块板归并 CSV 核对，同料号归并数量与估算金额正确（10k 电阻归并数量 3、金额 0.03）。
- 技术进度：新增 `easybom/report_html.py` 自包含 HTML 报告；audit/merge/diff 三类均支持，CLI 按 `-o` 后缀分派——`.html` 写完整网页，`.docx` 出 Word，其余 Markdown；页面内联样式无外部依赖，UTF-8 编码，明细表网格、Error/Warning/Info 级别徽章着色，AI 段沿用本地兜底。
- 关键决策：HTML 单元格与文本统一用标准库 `html.escape` 转义，避免料号/备注里的 `<>&` 造成注入或破版；空值统一占位符 `—`；样式内联在 `<style>`，不引用外部 CSS/字体，离线双击即可打开。
- 测试结果：新增 3 条 HTML 回归（audit 页面保留明细表头/位号/规则与级别徽章、merge 含来源工程、diff 含对比计数）；pytest 增至 `43 passed`；真实导出 problem 板与两板归并 HTML 核对，表格、徽章、AI 段完整收尾。
- 技术进度：桥接层补 `load_projects_bom` 多工程串行编排入口。逐个进入/退出 `.eprj3`，各工程独立临时目录，证据按工程聚合；单工程抛错只记入证据、不阻断其余工程；`loader` 回调可注入，离线用假回调验证顺序、失败隔离与路径隔离，无需启动 EDA。
- 关键决策：会话回收仍交由单工程 `load_project_bom` 的 finally 保证（新建会话关闭、复用会话保留），批量函数不重复管理会话；封装族一致性复用现有 `mpn_conflict` 规则在归并后 BOM 上检查，不新造重复规则；原理图 net 级一致性需 EDA 开放网络数据，BOM 无网络字段，不硬造离线核对。
- 测试结果：新增 2 条桥接串行回归（失败工程被隔离且不影响后续、默认 loader 指向真实加载函数）；pytest 增至 `45 passed`。
- 技术进度：新增 `tools/export_openhardware.py` 五板批量导出。逐板加载原始 XLSX 出审计报告 `.md` 与核对表 `.csv`；调注入器生成缺陷副本与 manifest，再出副本报告/核对表；五板原始归并 `merged_all.csv`；写 `index.json`（机器可读：来源链接、行数、E/W/I 计数、规则集合、产物路径）与 `index.md`（人读对照表）。产物落 `output/openhardware/` 不入库，脚本与案例入库可复现。
- 关键决策：索引只存计数与规则集合，不把问题明细/AI 正文写进 index；原始板不回写，缺陷只落在副本；批量脚本通过 importlib 加载同目录注入器，`tools` 不作为 Python 包。
- 测试结果：新增 1 条五板批量回归（索引齐全、行数与期望一致、各产物非空、归并 CSV 带表头、MD 含标题与链接）；pytest 增至 `46 passed`。实测五板原始 Error/Warning/Info：0/2/1、1/7/8、0/29/6、0/18/24、0/76/58；缺陷副本：3/12/2、4/11/9、1/30/7、2/21/23、0/77/59。
- 技术进度：跳号规则 `designator_gap` 不再把缺失位号截断到前 10 条，缺失位号清单与消息文本全量列出，便于长板号系列逐条核对漏料/改位号。
- 技术进度：分类推断补词典与关键词——蜂鸣器封装 `buz-`；PCIe/3GIO、NGFF/M.2、SSD 插槽归连接器；专用前缀 `PCIEX`/`PEX`/`SSD` 优先于末尾字母兜底。
- 关键决策：晶振的频率数值匹配改在剔除频率单位后的文本上进行，避免蜂鸣器等带 kHz 标称频率的器件被误判成晶振；测试点网络名带 `LED+`、RJ45 网口指示灯维持文本优先的现有归类，证据不足不强行改判。
- 测试结果：新增 3 条回归（蜂鸣器不判晶振、PCIe/M.2 插槽归连接器、跳号位号全量列出）；pytest 增至 `49 passed`；五板原始板 `missing_category` 仍为 0。
- 技术进度：XLSX 读取改为遍历全部工作表，各表独立识别表头后合并；多工作表时来源标注 `文件名::工作表名`，空表与无表头工作表自动跳过。
- 技术进度：新增 `quantity_unparseable` Warning：数量列填了内容但解析不出数字时提示，与真正留空区分；`BomItem` 保留 `quantity_raw` 原始文本，避免被静默当成空数量。
- 技术进度：表头别名扩充（refdes、part#、mfr、采购编号等）；空值标记集合补 `...`/`…`/`nil`/`tbd`/`unknown`/`待定` 等占位写法，统一归一为空。
- 技术进度：MD/HTML/Word 三类报告问题清单改为按规则分组聚合——位号与行号去重汇总、消息去重保留代表项并标注同类条数；位号按字母前缀+数字自然排序（R2 先于 R11）。
- 关键决策：未补"无料号按描述合并"规则——实测测试点网络名各异、IC 型号有别，comment 多为泛称，按描述归并会误报；归并仍只按料号，保持保守。新增数量无法识别规则未纳入演示全集与五板注入方案，子集/不相交断言不受影响。
- 测试结果：新增 3 条回归（数量无法识别与留空区分、多工作表合并、分组聚合与自然序）；pytest 增至 `52 passed`。
- 技术进度：模型层支持主用 + 备选两家候选，按顺序尝试 `/chat/completions`；主用超时/报错/额度用尽自动切备选，两家都失败才回退本地规则摘要；`AIResult` 新增 `note`（切换说明）与 `attempts`（逐家失败原因），报告标注实际出文的厂商。
- 技术进度：备选厂商配置独立成 `EASYBOM_AI_BACKUP_*` 四项；`EASYBOM_AI_PROVIDER`/`_BACKUP_PROVIDER` 只用于报告显示名；`EASYBOM_AI_TIMEOUT` 可调超时。主备填成同一家同一模型时自动去重，避免重复计费。
- 关键决策：`thinking` 参数是 DeepSeek 专有字段，改为仅对 base_url 含 deepseek 时下发，避免别家按未知参数返回 400；备选选智谱 GLM（`https://open.bigmodel.cn/api/paas/v4`，`glm-4.7-flash` 免费），学生预算下可作为长期备用。
- 测试结果：用本地假 OpenAI 接口跑真实 HTTP 链路验证三条路径——主用死端口切备选成功、单主用正常不带切换说明、主备双失败回退本地摘要；新增 6 条离线回归（无配置回退、主用成功、主用失败切备选、双失败回退、thinking 仅下发 DeepSeek、主备同配置去重），pytest 增至 `57 passed`。
- 技术进度：思考开关改为按厂商显式控制（`EASYBOM_AI_THINKING` / `EASYBOM_AI_BACKUP_THINKING`，取值 auto/off/on）：auto 仅对 DeepSeek 端点关思考，GLM 的 4.5/4.7 默认开思考会挤占正文额度需设 off，glm-5.4 这类“始终思考”模型关闭会被 400 拒绝必须不下发。
- 技术进度：单次请求超时默认由 20 秒调到 45 秒——实测国产模型在 1250 字级审计提示词下耗时约 20.1 秒，正好卡在 20 秒边界，会被误判为失败。
- 关键决策：备选默认模型定为 `glm-4-flash`。实测同一密钥下 glm-4.7-flash 免费档限流较严（429）、glm-4.6-flash 无权限（403）、glm-5.4 不支持关思考且属付费档，glm-4-flash 稳定可用且免费，更适合作为演示备用。
- 测试结果：真实密钥端到端验证——把主用地址指向不可达端口，审计自动切到智谱真实接口出文，Markdown 与 Word 报告均正确标注 `模型：glm/glm-4-flash` 并附切换原因；新增 1 条思考开关回归并修正测试环境变量隔离（本地 `.env` 中的厂商名会污染测试），pytest 增至 `58 passed`。
- 遗留问题：演示视频尚未录制；原理图网络（net）级一致性核对待 EDA 开放网络数据；模型凭据仅保存在本地 `.env`。

- 技术进度：新增被动器件参数归一化——电阻(Ω)/电容(F)解析常见单位写法与三位数码法（10k/10kΩ/103、100nF/0.1uF/104），Comment 与 Value 仅单位/写法不同且数值等价（容差 2%）时不再报 `comment_value_mismatch`；新增 Warning 规则 `footprint_category_mismatch`：封装码族（R####→电阻、C####→电容、IND*→电感、CAP*→电容）与器件分类明显矛盾时提示人工复核。
- 关键决策：SOT/SOD 封装被三极管、二极管、逻辑 IC 共用，不登记为强信号，IC 挂 SOT 不报矛盾；极性标注、耐压/精度字段完整性、net 级一致性、料号在线校验受数据边界限制，不硬造规则，列入 roadmap；未登记封装族不猜测分类。
- 测试结果：新增 3 条回归（参数等价解析、等价写法不误报不一致、封装矛盾只报阻容码互换且 SOT-IC 不误判）；五块真实板新增规则 0 命中、参数不一致 0 命中，无新增误报；演示板 v1 命中新规则、v2 清零；pytest 增至 `61 passed`。
- 遗留问题：`quantity_unparseable` 与 `footprint_category_mismatch` 尚未进五板注入方案；演示视频未录；桥接未挂 CLI 子命令；net 级核对待 EDA 开放网络数据。

- 技术进度：新增 `easybom.supplier` 供应链数据接入层——`SupplierProvider` 协议（`lookup()` 返回 `PartInfo`）、`NullProvider`（默认，不联网、不改变审计结果）、`CatalogProvider`（读本地 JSON 目录，字段格式与真实接口一致，可无账号复现）。`audit_items(items, provider=None)` 新增可选数据源参数，未传时行为与接入前完全一致。
- 技术进度：新增 8 条供应链规则——`part_not_found`、`part_lifecycle_risk`（EOL/NRND）、`stock_insufficient`（附交期）、`single_source`、`footprint_supplier_mismatch`（官方封装与 BOM 封装族比对）、`moq_below`、`price_missing`、`rohs_risk`。规则总数 18 → 26。
- 技术进度：CLI `audit` 新增 `--catalog` 开关；MD/HTML/Word 三类报告新增状态行，如实标注「供应链校验：未启用/已启用（来源，N 个料号已核对）」，避免读者误以为已核过库存与停产。新增离线样例 `cases/supply_catalog_sample.json`。
- 关键决策：接口未提供的字段留 `None` 即跳过判定，不把「未知」当「有问题」；单料号查询异常按「查不到」处理但不中断整体审计；同一料号只查一次做缓存，避免重复计费；供应链层默认关闭，保证离线复现与现有 71 项回归不受影响。
- 测试结果：新增 `tests/test_supplier.py` 10 条回归（默认零影响、大小写不敏感、8 条规则逐条命中、缺失字段不误判、封装交叉核对正反例、批量去重与缓存、接口异常不中断、CLI 状态标注）；全量 `71 passed`。端到端实测演示板 v1：`--catalog` 下 8 条规则全部命中，状态行显示 13 个料号已核对；不传时显示未启用、14 个料号未核对。
- 关键决策：不承诺「接入接口后 100% 覆盖」——器件库接口能补供应链 7 项（覆盖率对全集口径约 50% → 63%），但工程裕量（降额/精度/温度）需工况数据、电气网表类需 EDA 网络数据，属仿真范畴，已在设计文档与路线图写明边界。
- 关键决策：调研嘉立创/LCSC 商城接入通路后，暂缓实现在线 Provider。国内开放平台入驻需公司主体与审核，海外 LCSC Agent API 需注册账号并申请接口权限，当前竞赛阶段不具备开通条件；保留 `SupplierProvider` 抽象、`CatalogProvider` 离线复现与 8 条供应链规则，后续凭证/权限具备后只需实现 `lookup()`。立创商城免费 Agent Key 仅走官方 Skill/MCP，无公开 HTTP 接口，不写入 CLI。
- 遗留问题：在线商城接口待开通后接入（`productdetails` 参数名与返回字段映射需真实料号探针校正）；供应链规则未进五板注入方案；演示视频未录；桥接未挂 CLI 子命令。

- 技术进度：新增 CLI 子命令 `audit-project`，把已有的 `.eprj3` 工程桥接从「只有 Python 接口」变成「一条命令可复现」：`easybom audit-project 工程.eprj3 -o 报告.docx`。内部复用 `load_projects_bom` 与 audit 流程，报告按后缀分派 Markdown / Word / HTML。
- 技术进度：新增终端读取摘要（`_bridge_summary_lines`），逐工程输出状态、物料数、图页数、报告路径与失败原因，回答「读了哪些工程、多少物料、写到哪、为什么失败」；多工程时 `-o` 视为目录并按工程名分别落盘，避免互相覆盖；全部工程失败返回退出码 1，路径写错返回 2，便于脚本判定。
- 关键决策：桥接依赖运行中的 EDA 实例（本地命名管道），因此 `audit-project` 不做静默启动，失败时直接给可执行提示「请先打开嘉立创 EDA 专业版」，而不是抛底层异常。
- 技术进度：README 开头新增「三步快速体验」（装环境 → 审计演示板出 Word → 从工程直接审计），原命令罗列改为「完整命令清单」；真实工程接入小节补充 CLI 用法、摘要示例与正式链路只依赖 `wait_ready.js`/`export_bom.js` 的说明。
- 测试结果：新增 `tests/test_cli_project.py` 5 条离线回归（单工程写报告、多工程按目录分写、单工程失败不阻断、全部失败返回 1、路径不存在返回 2），用假 `load_projects_bom` 替代真实 EDA；全量 `76 passed`。真实浇花工程端到端实测：`工程总数 1，成功 1，失败 0`，18 种物料、2 个图页，报告正常落盘。
- 遗留问题：演示视频未录；五板案例注入方案仍缺 `quantity_unparseable`、`footprint_category_mismatch` 与 8 条供应链规则；`tools/` 下 4 个早期 probe 脚本待清理或归档。

- 技术进度：报告增加来源追踪段——生成时间、规则集版本、输入文件、模型状态。规则集版本与级别条数控在 `rules.py` 的 `RULESET_VERSION`/`RULESET_LEVELS`（18 条离线规则登记表），`ruleset_info()` 按登记表现算各级别条数，避免版本号与统计手工维护后对不上；审计报告、多板汇总、改版对比三类报告的 Markdown / Word / HTML 三种载体都带上该段。
- 技术进度：改版对比加入风险分级。删除物料、封装变化、制造商料号变化记为高风险；参数值变化与数量突变（幅度≥50% 且绝对差≥2）记为中风险；新增物料记为提示。报告头部给出三级计数并新增「高风险变化」小节，先列需人工复核的项，再列增删明细；`DiffResult.risks` 按 高→中→提示 排序，`risk_counts()` 供报告与测试共用。
- 关键决策：数量突变设双阈值（比例≥50% 且绝对差≥2），避免 1→2 这类小改刷屏；风险判定只用 BOM 内可见事实，不推断电气影响，因此不写“可能引起短路”这类结论。
- 技术进度：采购核对表新增「待确认项 / 最高等级 / 行号」三列，把审计结论带进采购环节；`checklist` 新增 `--catalog`，传了就并入供应链规则命中。不传 `issues` 时仍可生成旧版字段的核对表，保持向后兼容。
- 测试结果：新增 `tests/test_provenance_risk.py` 10 条回归（规则集登记表条数与级别分布、三类报告含来源追踪、Word/HTML 载体含来源追踪、删除/封装/数量突变/新增的风险分级与排序、小改不误报、核对表带待确认项与空列兼容）；全量 `86 passed`。实测演示板 v1→v2：高风险 6（2 条封装变化 + 4 条物料删除）、中风险 2、提示 3。
- 关键决策：采购核对表改为面向人读，而不是面向规则引擎——规则名全部中文化（`rules.RULE_TITLES` 26 条登记），括号内保留英文规则键便于与审计报告对照；等级列改为「错误/警告/提示」；空单元格统一写「—」，避免 Excel 里空白被误读成“没问题”；列顺序按核对动作重排，新增「序号」，把「来源文件」后置。
- 技术进度：`checklist` 表的「待确认项」按中文名排序、用「；」分隔，一个料号命中多条规则时不再挤成英文顿号长串；新增 `rule_title()` 供其他输出复用，未登记规则回退原键不出现空标签。
- 测试结果：核对表相关回归更新为校验中文标签、占位符与 13 列结构，新增 1 条「中文名覆盖全部 26 条规则」的守护测试；全量 `87 passed`。
- 技术进度：核对表新增「建议动作」列（`rules.RULE_ACTIONS` 26 条，动词开头的可执行指令，如「补封装」「按起订量凑单或换供应商」「索取 RoHS 报告」），位置紧跟在「待确认项」右侧，顺序与左侧问题一一对应；同一行多条规则给出相同动作时自动去重，避免出现「补封装；补封装」。
- 关键决策：建议动作只写动作、不重复规则名与参数，保持列窄可读；动作与规则的中文名一起放进 `rules.py` 统一维护，未登记规则回退空串而不是硬编「请人工确认」，避免用套话糊住未知情况。
- 测试结果：核对表结构断言由 13 列更新为 14 列，「中文名与建议动作覆盖全部 26 条规则」守护测试同时校验两张表；全量 `87 passed`。

## 2026-12-15

- 技术进度：补齐赛前 P0 三件——新增 MIT LICENSE；新增 GitHub Actions 测试工作流 `.github/workflows/test.yml`（Ubuntu + Python 3.12，安装 requirements.txt 后跑 `pytest -q`，push 与 PR 触发），README 标题下加测试状态徽章；`docs/design.md` 同步到当前代码现状：模块划分补 `checklist` 与 `audit-project`，新增「报告与核对表设计」小节（来源追踪、改版风险分级、核对表 14 列与中文规则名/建议动作），案例规划补五板实际物料数 16/76/132/193/317。
- 测试结果：本轮只改文档/许可/工作流，未动业务代码；离线 pytest 基线仍为 `87 passed`。CI 跑同一离线套件，模型层在无密钥环境走本地回退路径，工作流内不配置任何模型密钥。
- 关键决策：LICENSE 选用 MIT，版权人写 `EasyBOM contributors`，不写真实姓名/手机号；CI 只跑离线回归，真实商城与模型接口不进工作流。
- 遗留问题：演示视频未录（分镜脚本已在仓库，需本人录屏）；五板注入方案仍缺 `quantity_unparseable`、`footprint_category_mismatch` 与 8 条供应链规则；`tools/` 下 4 个早期 probe 脚本待清理或归档。

- 技术进度：五板注入方案补齐剩余两条离线规则——board3 R5 数量列改「3只」命中 quantity_unparseable；board4 R1 电阻行封装改 C0603 命中 footprint_category_mismatch。至此 18 条离线规则全部进入五板注入方案，manifest 条目 14/5/4/4/3，声明规则在副本上逐条断言命中；8 条供应链规则依赖数据源字段，不进 XLSX 注入，由 test_supplier.py 与本地目录样例离线复现。
- 关键决策：修复分类推断的 Ω/ω 兼容——文本先 lower() 后大写 Ω(U+03A9) 转小写 ω，电阻正则只匹配大写 Ω 会漏判；model.py 与 rules.py 关键词正则改为字符类 [Ωω]，两类字形都匹配；补一条分类回归（510kΩ / 10kω 均判电阻）。
- 测试结果：全量 pytest 88 passed。五板原始/副本分级计数（Error/Warning/Info）：board1 0/2/1 → 3/13/2；board2 1/7/8 → 4/12/9；board3 0/29/6 → 1/31/7；board4 0/18/24 → 2/22/24；board5 0/77/58 → 0/78/59。
- 观察：board5 原始板 SC37（comment 100kΩ、footprint C0402）在 Ω 兼容修复后被报 footprint_category_mismatch（Warning，提示人工核对封装与参数是否挂反）；board2 原始板 U7 在源 BOM 单元格内重复，命中 duplicate_designator Error，属源数据自身情况，非注入引入。
- 技术进度：文档口径对齐——README/验收表测试数统一为 88；A2/A11 写清 18 条离线 + 8 条供应链的分层覆盖；roadmap 去掉已完成的注入补齐项；五板案例 README 补供应链规则覆盖说明。
- 技术进度：按官方评审四段（目标用户场景 → 真实操作演示 → 完成情况 → 限制）重写 output/demo_script.md，命令清单与案例路径逐条核对存在；EDA 工程桥接段与模型解读段标注为可选。
- 遗留问题：演示视频仍待本人录屏（分镜脚本已备）；tools/ 下 4 个早期 probe 脚本待清理或归档；在线商城接口待凭证；net 级一致性、极性/耐压/精度/功率裕量列入后续。

- 技术进度：修复 GitHub Actions CI 连续三次失败。根因定位在 `bridge._norm_path`：原先用 `Path(path).resolve()` 归一工程路径，在 Linux/CI 上反斜杠不被识别为路径分隔符，`C:\Users\...` 被当成含反斜杠的相对路径拼到当前工作目录，与正斜杠写法归一后不相等，`test_bridge.py::test_norm_path_unifies_separator_and_case` 断言失败；Windows 本地两种斜杠都被 Path 接受，因此本地 88 全过而 CI 挂 1 条（1 failed, 87 passed）。
- 关键决策：路径归一改为纯字符串处理（`\` 统一为 `/`、折叠重复分隔符、转小写），不再调用平台相关的 `resolve()`；会话匹配两端都是 EDA 返回的本机绝对路径，字符串级归一即可保证跨平台一致，避免在非 Windows 平台把 Windows 路径误判为相对路径。
- 测试结果：本地全量 88 passed；修复提交 `3c51169` 推送后，CI run #4（Ubuntu + Python 3.12）同样 88 passed，工作流 success。
- 遗留问题：演示视频待本人录屏；tools/ 早期 probe 脚本待归档；在线商城接口待凭证。

- 技术进度：对照《EDA工程BOM审计方法》逐条核对现有离线规则，把单份 BOM 文本内可判定的缺口补成规则，规则集 v1.1.0 → v1.2.0，离线 18 → 24 条（Error 3 / Warning 14 / Info 7），供应链 8 条不变，合计 32 条。新增 6 条：`zero_qty_unmarked`（Warning，零数量未标 DNP/选装）、`dnp_marked`（Info，已标注变体记录采购排除）、`alternative_missing_condition`（Warning，替代料缺批准/适用条件）、`param_spec_missing`（Info，无料号电阻缺精度/功率、电容缺耐压）、`polarity_note_missing`（Info，二极管/LED/电解钽电容未注明方向）、`mpn_series_only`（Warning，料号疑似纯系列名缺完整后缀）。
- 关键决策：数量 0 分流——负数仍报 `quantity_invalid` Error，零数量未标注报 Warning，已标 DNP/选装记变体 Info；DNP/选装行跳过数量有效性、数量-位号数比对与参数/极性缺失提示。需网表/坐标/Gerber/几何/外部库存才能判的项（Pin1 焊盘映射、坐标角度旋转、钢网焊盘尺寸、多文件 Gerber 版本一致性、采购损耗/MOQ 核算、首件检验）写入 design 4.2 能力边界，不硬造规则。
- 关键决策：误报收窄——极性判定排除连接器类别与 test-point/rj45/tran/header 封装，普通陶瓷电容不报，仅电解/钽电容关键词命中；参数缺失跳过 DNP/选装与 0Ω 跳线短接片；NC 用精确匹配识别，避免料号/网络名带 nc 被误判；备注包含型号视为补充说明而非 Comment/Value 冲突。
- 测试结果：新增 `tests/test_gap_rules.py` 22 条专项回归（含 NC 识别、测试点/RJ45/变压器/跳线收窄边界、DNP 数量 1 仍记变体）；全量 110 passed。五板复核 Error/Warning 零增量，增量全部为 Info；board2/board3 的 14 条 `dnp_marked` 逐行核对均为 comment=NC、值为空的真实预留位；剩余极性提示与真实二极管/LED 数量吻合，参数提示均为未填阻值的占位电阻。
- 遗留问题：演示视频待本人录屏；本轮 6 条新规则未进五板注入 PLANS，由真实 BOM 复核与专项单测覆盖；在线商城接口待凭证。

- 技术进度：对真实浇花工程做一轮 EDA CLI 边界接口只读探测（未回写工程），确认可读数据：网络表 `sch_Netlist.getNetlist()` 返回 JSON，`components[].pinInfoMap` 按引脚号给网络名（空 net 即未连接），`props` 带额定电流/额定·工作电压/工作温度/封装/MPN/供应商/datasheet；原理图器件 `sch_PrimitiveComponent.getAll()` 带 x/y/rotation/mirror 与 symbol/footprint/component 引用；`sch_PrimitiveWire.getAll()` 导线带 net；按 PCB 页 uuid 激活 PCB 文档后，`pcb_PrimitiveComponent.getAll()` 带 layer/x/y/rotation/footprint/pads（焊盘号+网络），`pcb_PrimitivePad.getAll()` 带焊盘号/坐标/安装孔/金属化/焊盘类型/钢网扩展量，`getPickAndPlaceFile` 导出坐标 CSV（位号/器件/封装/Mid X·Y/层/角度/SMD/值/供应商/datasheet）；库侧 `lib_Symbol`/`lib_Footprint` 的 getGeometry、`lib_Device.search` 接口在位。
- 关键决策：边界按可达性分三类重写 `design.md` 4.2 与 `roadmap.md` 3.1——A 类 CLI 已开放、字段齐备（net 一致性、额定参数回填、位号-PCB 对照、PnP 坐标层别、焊盘数核对），下阶段在 bridge 层以新增只读 JS 脚本+读取函数接入，现有 BOM 主链路不动；B 类需解析符号/封装库几何（极性 Pin1 朝向），远期、误报风险高，不纳入保底；C 类库存/价格/EOL、降额工况、ERC 短路判定、多版本 Gerber 比对，属外部依赖或仿真范畴，本地不猜。
- 测试结果：本轮只更正文档边界口径，未动业务代码；全量 `110 passed`。
- 遗留问题：A 类增强尚未接主链路；极性 Pin1 与符号/封装朝向映射待库几何解析；`tools/` 下 probe 脚本赛后归档；商城接口待凭证；演示视频待本人录屏。

- 技术进度：阶段一 AI 复核层升级。`ai.summarize_issues(issues, context, items=None)` 新增可选物料行入参；提示词改为两段式——「规则复核动作」按 Error→Warning→Info 逐条给可执行动作，「补充观察」只在问题相关物料行上列规则未覆盖、值得人工核对的疑点并注明位号；物料行只附规则命中位号对应的行（规则未定位到位号时回退前 50 行），避免大板全表撑爆上下文；Markdown/Docx/HTML 三处报告把 `items` 传入适配器。
- 关键决策：定级权始终留在离线规则引擎，模型不新增 Error/Warning/Info 级别、不绕过规则下结论；补充观察只作待人工核对线索，不作定级；提示词约束模型不编造库存/价格/规格书结论、不推荐替代料、不改电路或 PCB；不做模型微调，用提示词把规则交给现成 DeepSeek 模型；`items` 为可选参数，旧的两参调用完全兼容。
- 测试结果：新增 4 条 AI 回归（相关物料行字段进入提示词、不传 items 跳过物料表、按位号过滤物料行、无位号回退前 50 行）；全量 `114 passed`。
- 遗留问题：补充观察当前为自然语言分段，结构化字段（待确认器件/疑点类型）留待样例补够后再拆；阶段二工程级新旧板对比与 3D 挂载核对待排；在线商城接口待凭证；演示视频待本人录屏。

- 技术进度：按《AI 辅助 BOM 审计与 DeepSeek 接入指南》第 5.3 节补固定输出格式。模型输出改为「一行结论概览 + 一张八列表格」（位号｜类别｜检查项｜发现｜证据｜风险｜建议动作｜人工确认），类别限定「明确错误/风险疑点/信息不足」表示把握程度而非严重级别，无法判断的写「无法判断」并在人工确认栏写「需工程师核对」。新增 `easybom.aitable.split_summary` 把模型返回切成文字段与表格段，Word 与 HTML 报告把表格渲染成原生表格（Markdown 直接保留表格语法），三种载体都能当待确认清单逐列核对。
- 关键决策：类别只表达模型把握程度，问题严重级别仍由规则引擎的 Error/Warning/Info 决定，避免模型自造定级；表格中的「证据」栏只允许写输入里实际出现的字段值或规则命中项，禁止编造；提示词补「不要判断替代料是否电气等效」，与指南第 3 节列的不可交 AI 决定项一致。
- 关键发现：`tests/` 有多个报告用例在本地 `.env` 带真实密钥时会真的调用 DeepSeek，全量测试耗时约 111 秒中有 100 多秒是网络请求，且模型输出长度变化会让断言时好时坏（本次即因模型新增表格导致 Word 表格数从 1 变 2 而失败）。已在 `tests/conftest.py` 加全局自动 fixture 清空模型配置，套件默认离线；耗时降到约 5 秒，断言不再受模型输出影响。
- 测试结果：新增 `tests/test_ai_table.py` 6 条（段落与表格切分、无表格回退、只有表头回退、HTML 渲染表格、Word 渲染表格、提示词固定表头）；全量 `119 passed`。真实 DeepSeek 端到端复跑 problem_board：输出 2 条明确错误、6 条风险疑点、4 条信息不足，Word 与 HTML 均生成 8 列 15 行真实表格。
- 遗留问题：指南里「已有结果的历史 BOM 做对照评估（漏报/误报统计）」需要样例支撑，等样例补齐后做；阶段二工程级新旧板对比与 3D 挂载核对待排；商城接口待凭证；演示视频待本人录屏。

- 技术进度：启动样例库扩充阶段。盘点本机 `Desktop\嘉立创` 全部工程；验证 CLI 格式支持——仅新版 `.eprj3` 目录工程可读，浇花工程回归 18 物料 / 2 图页通过；两块老格式 SQLite 工程（51 单片机核心板 `.eprj`、GD32F103CBT6 最小系统 `.eprj2`）会话能建立，但 `getAllSchematicPagesInfo` 返回 0 页，CLI 读不到图页，不纳入样例链。只读枚举 119 个 CLI 命名空间的方法名，确认写回 RPC 通道存在（`createProject/createSchematicPage/createBoard/component.create/wire.create/importProjectByProjectFile` 等），并记下限制：`lib_Device.batchSearchDevices` 在 CLI 抛 `UNSUPPORTED ... unavailable in cli`，批量取库器件不可用；`sys_FileSystem` 直读直写受扩展白名单门控；器件 `create` 的位号/坐标/属性参数尚未逐项实测。
- 关键决策：样例分两层登记到 `cases/SAMPLES.md`——L1 BOM 样例（CSV/XLSX，离线喂规则审计与 AI 复核，是模型直接输入），L2 工程样例（`.eprj3`，只验证 CLI 提取链路）；保底链路保持只读，写回仅作远期研究项，不自动摆器件/绕线/改板；完整工程以平台下载包导入或 GUI 另存 `.eprj3` 为主，不脚本批量生成大板。
- 测试结果：本轮只新增清单文档与边界口径，未动业务代码；全量 `119 passed`。真实 DeepSeek 端到端复跑 board1（16 行）：输出 0 条明确错误、4 条风险疑点、1 条信息不足，八列审计表正常生成。
- 遗留问题：L1 五板合计 734 行，距 10–20 板 / 1000+ 仍需补若干板；L2 第二块工程待平台登录下载后经 `importProjectByProjectFile` 导入；写回方法参数签名待逐项实测（仅作研究）；漏报/误报对照评估待样例补齐后做；商城接口待凭证；演示视频待本人录屏。


- 技术进度：在可见主桌面启动 EDA 开始页做 GUI 复核。两块老格式工程实测：GD32 .eprj2 打开后 main 图页画布空白、无器件（与 SQLite documents=0 一致，图页数据本就缺失）；51 .eprj 文件树可选中，但双击与链接 invoke 均不触发载入导航，老格式在当前客户端无法打开。排查菜单栏（文件/视图/工具/高级/设置/帮助）、开始页、设置弹窗与右上角状态图标，均未暴露可点击的账号登录入口。
- 关键决策：L2 工程扩充的现实闸门是平台登录态——云端开源工程的打开/下载/另存依赖登录会话，CLI 与脚本拿不到会话，凭证或扫码只能本人完成；登录后可行链路为浏览器 oshwhub 选板 → 专业版打开或下载工程包 → 另存 .eprj3 → CLI 校验登记。GD32/51 两块老工程不再尝试挽救，从样例链剔除。
- 测试结果：本轮只更正文档边界口径并归档探测脚本，未动业务代码；全量 119 passed。
- 遗留问题：L2 待登录后下载首批工程并经 importProjectByProjectFile 导入；写回方法参数签名待逐项实测（仅作研究）；漏报/误报对照评估待样例补齐后做；商城接口待凭证；演示视频待本人录屏。

- 技术进度：四类器件按审计相关维度细分。`model.py` 新增电容/二极管/三极管/保险丝四族集合（`CAPACITOR/DIODE/TRANSISTOR/FUSE_CATEGORIES`）与 `CATEGORY_BASE` 子类→父类归一表、`base_category()`；`_category_by_text` 先匹配细分子类关键词再回退父类——电容：钽电容/铝电解电容/薄膜电容/普通电容；二极管：TVS·ESD 保护管/压敏电阻/普通二极管；三极管：IGBT·可控硅/MOSFET 场效应管/BJT；保险丝：自恢复保险丝/一次性保险丝。`rules.py` 被动件容值解析、电容参数完整性改家族集合包含；封装族矛盾、位号前缀矛盾比对前先用 `base_category` 归一父类；`_keyword_category` 改为复用 `model._category_by_text`，去掉第二份重复关键词；极性集合补 TVS/ESD 保护管、铝电解电容、钽电容，压敏/薄膜/MOSFET 不列有极性。顺带修复结构件裸词 `m3` 命中 STM32 芯片型号子串的误判（改为词边界匹配）。
- 关键决策：位号前缀只能定位父类，子类只由备注/参数/封装文本识别；规则判断按家族集合包含，不按单子类名硬匹配；父类名保留为默认回退，旧 BOM 与既有测试用父类名构造的用例不受影响；电源管理 IC 的 LDO/DC-DC/AC-DC/PMIC 等细分不拆——对 BOM 审计同属「集成电路/模块」，不产生不同结论。
- 测试结果：新增分类细分、子类归一父类、极性拆分、电容族参数完整性、封装族归一对照回归用例；全量 `128 passed`。
- 遗留问题：子类关键词覆盖仍待真实 BOM 复核后补；样例库 S03–S20 待导入回填物料数与图页；商城接口待凭证；演示视频待本人录屏。

- 技术进度：20 个开源工程全部经桌面 EDA 导入并完成 BOM 导出，合计 1774 条唯一物料 / 177 页。多板工程改为按板拆分：9 个工程拆成 33 块板（S20 键盘 11 板、S08 拓展坞 4 板、S18 ESP-Hi 4 板、S01/S07/S14 各 3 板、S05/S06 各 2 板、S10 主模块 1 板），逐板导出 BOM 并逐板调 DeepSeek 出审计报告，按板报告 32 份。`export_bom_from_primitives.js` 增加按 board 聚合与完整文本回传；台账 `manifest.json` 的 `board_materials` 改为 `{板名: 物料数}` 字典，`materials_scope` 标 `per_board_sum`。
- 关键决策：`duplicate_designator` 的判定边界写进 `docs/design.md` 4.3——跨板同号是误报（位号本按板独立编号，S20 项目级 196 条按板拆分后清零），同板跨页同号与同板同页同号都是真冲突（S10 20 条：17 条五页各自独立编号、3 条万用表页重复放置，坐标 (215,200)/(155,765) 等已逐条核对）；同一块板不得再按页拆分，否则会把跨页真冲突抹掉，页只能作为定位信息。
- 关键发现：EDA 侧三个约束——`readFileFromFileSystem` 只能在客户端允许目录（桌面/下载）读文件，重打包包写到仓库目录会读空；按路径打开的 `.eprj3` 工程树异步加载，未就绪时读图元得 0 个器件，需 `wait_ready` 并重试；headless 会话读按路径工程图元不稳定，改可见会话后稳定。离线工程的 uuid 只在导入它的会话内可寻址，导入与导出必须同会话完成。
- 测试结果：全量 `128 passed`；S10 按板重出报告后 20 条 Error 保留，S20 主控板剩 1 条 `NC1`。
- 遗留问题：`duplicate_designator` 目前对所有非空位号判定，未区分 `NC`/`TP`/`MH` 这类非电气位号，S20 的 `NC1` 落在此区间待人工确认，后续按图元类型收窄；逐页导出存在重复劳动（`getBomFile` 返回全工程 BOM，各页 CSV 内容相同），性能优化未落地；演示视频待本人录屏；商城接口待凭证。

- 技术进度：产品形态从「命令行 + 文件报告」推进到「可视化审计台」。新增 `pyproject.toml`（`pip install -e .` 后可全局使用 `easybom` 命令）；新增 `easybom serve`（stdlib `ThreadingHTTPServer`，`GET /` 出页面、`POST /api/audit` 收文本、`POST /api/audit-file` 收文件字节、`GET /api/health` 探活，默认只监听 127.0.0.1:8787）；新增 `easybom render`（把结果内联进单文件 HTML，双击即看，相当于可分享的静态快照）。页面为单文件 HTML（`server_page.py`），含统计卡、按规则分组可折叠的分级问题表、位号搜索、物料明细、AI 复核三块，支持导出 CSV/Markdown。
- 关键决策：审计逻辑不复制到前端——页面只负责展示与筛选，规则与 AI 仍在 Python 侧，`serve` 与 CLI 共用 `audit_items`；后续 EDA 扩展用 `sys_IFrame.openIFrame` 指向同一地址即可在编辑器内弹出同一张表，规则只有一份。数据边界：文件只在浏览器与 127.0.0.1 之间传输，不落外网；未勾选 AI 时不调用模型，响应里 `ai.available=false` 如实标注。
- 测试结果：新增 `tests/test_server.py` 6 条（健康检查、页面关键元素与占位符替换、文本审计计数与字段、文件字节约审计、空请求体 400、未知路径 404）；全量 `134 passed`。手工验证：`easybom render` 对 S10 主模块产出 109 行 / Error 20 / Warning 6 / Info 12 的页面，表格分级配色与规则分组正常。
- 遗留问题：EDA 扩展壳（菜单 + iframe + `.eext` 打包）未做，待第二步；页面暂不支持两版对比与多板汇总的可视化，仍走 CLI；演示视频待本人录屏；商城接口待凭证。
## 2026-12-16

- 技术进度：审计台的「离线页面」补齐四件日常操作，全部在 EDA 弹窗里完成，不用回命令行。
  - 报告导出：问题清单右上新增「导出 HTML 报告 / 导出 Word 报告」，`POST /api/report` 由本机服务生成并落盘，toast 回显完整路径。导出走 `skip_ai=True`，不再为了出报告付一次模型钱（meta 里注明「未调用」）。
  - 改版对比：新增 Tab，`GET /api/diff` 取同一工程最近两次审计做对比，先列高风险（封装/料号变化、删除物料），再列改动物料与新增/删除行；只审过一次时返回可读提示而不是断连。
  - Key 配置：页头「设置 Key」面板读写 `/api/config`，配置落 `%APPDATA%\easybom\config.json`；页面只回 `has_key` + 掩码（`sk-2…5453`），空 Key 保存表示「不改」，不抹已存值。`EASYBOM_AI_*` 环境变量仍优先。
  - 规则开关：页头「规则开关」列出 32 条规则（id + 标题 + 级别），勾掉的规则不进审计也不进报告，保存后服务端用存下的 BOM 原文立即重算并回推新结果。
- 关键决策：会话从单槽改成分桶（`_SESSIONS[key]` + `_HISTORY[key]` 最近 3 次），否则「同一工程先后审两次」会被第二次覆盖，diff 永远只有一条基线；`_LOCK` 从 `Lock` 改 `RLock`——`_current()` 自己也加锁，rerun/导出/diff 在持锁时再调用会自锁死（实测 5 条用例 TimeoutError，改 RLock 后恢复）。
- 关键决策：端口不再写死。服务端 `bind_server()` 从 8787 起试 5 个端口，先 `socket.create_connection` 探活再 bind——Windows 的 `SO_REUSEADDR` 允许两个进程抢同一端口，只靠 bind 抛错判断会误判「端口空闲」。扩展的启动页按同一顺序（8787–8791）探测，探到哪个就在哪个上重写文档并注入对应 `<base>`。
- 技术进度：仓库里放预打包扩展 `release/easybom_v0.2.2.eext`，clone 下来不用装 node、不用打包，EDA 里「扩展管理器 → 导入」即可；CI 增加「校验扩展安装包能打出来」步骤（打包 + 断言 zip 根目录有 `extension.json` 和入口文件）。README 补两张 EDA 内实拍截图（`docs/shots/`）与「页面里能直接改的东西」一节。
- 测试结果：新增 7 条用例（配置掩码与空 Key 不覆盖、规则开关关闭后命中消失/全关剩物料/恢复后回归、HTML+Word 报告落盘与 skip_ai、未审计时导出 400、diff 单次审计 400、diff 增删行与风险计数、端口被占自动换端口）；全量 `162 passed`。页面脚本 `node --check` 通过；`render_page()` 无转义告警。
- EDA 内实测（S10 XMPowerKit v2，V4.1.128）：菜单「高级 → EasyBOM → BOM 审计…」弹出新页面，自动读工程 109 物料 / Error 0 / Warning 6 / Info 9；「导出 HTML 报告」toast `C:\Users\myy\Downloads\当前工程-审计报告.html`（21 KB，含「未调用」标注）、「导出 Word 报告」生成 45 KB `.docx`；「改版对比」正确显示 01:10:11 → 01:10:26 两次审计、`两次 BOM 完全一致`；「规则开关」勾掉一条后 toast「已停用 1 条规则并重算」，恢复后「已恢复全部规则并重算」；「设置 Key」显示 `已保存 sk-2…5453（环境变量）`，配置目录 `%APPDATA%\easybom\config.json`。
- 遗留问题：GitHub push 仍受本地网络影响（Connection reset/443 超时），本轮先 commit；演示视频待本人录屏；`.eext` 同时保留 `release/` 与 `build/` 两份（后者 gitignore），后续发版以 `release/` 为准。

- 技术进度：新增 `tools/audit_samples.py`（按板批量审计 → 汇总 JSON/Markdown）与 `tools/compare_audits.py`（改前/改后规则命中对照），把 20 个工程 46 块板、1757 行物料跑成可对比数据。改前基线用 `git archive HEAD` 建临时仓库、同一脚本跑出，保证差值只反映规则变化。
- 测试结果：改前 Error 21 / Warning 267 / Info 508 → 改后 Error 20 / Warning 125（-53%）/ Info 495。Warning 下降来自三类调整，不是少查：缺 MPN 但已有立创编号从 Warning 降 Info（166→51）、极性提示按板汇总（117→36）、位号跳号降 Info（80 条）；同时新增 `purchase_key_missing`（111 条 Warning）接住真正不能下单的行。
- 关键发现（真实样板上的解析 bug）：
  - `U4(NC)` 被判“位号格式非法”、`R1,R1,NC1` 被判“位号重复”+数量不符——NC 是装配状态，不是位号；
  - 料号列写 `NC` 被当成系列名/料号冲突，`15kΩ(NC)`、`NC/0Ω` 被当成参数冲突；
  - 电容值 `680pF` 挂在 `R0402` 封装上（46 板里 66 行）被判成电阻，进而刷“位号前缀与类别不符”；
  - `SODIMM260` 被 `^sod` 判成二极管，误报极性；
  - `USB 限流开关芯片`、`模拟开关`、`G-SWITCH` 电源座被“开关”二字判成按键；
  - `USB1` 挂排针因连接器三个细分名互不相等而误报前缀不符；X 前缀的 FPC 座被判成“晶振当连接器”。
- 关键决策：封装码 `R0402/C0603` 不再作为“封装与类别矛盾”的证据——0402 阻容焊盘一致，按封装名判只会刷噪声；真错由「位号前缀 vs 参数」和「同料号尺寸码 vs 参数值」两条规则抓。`duplicate_part_row`/`mpn_conflict` 改为按尺寸码（0402/0603）+ 参数归一（10k=10kΩ、100nF=0.1uF）判定，尺寸一致但库命名不同只算“可合并”。
- 真实缺陷（不是统计）：S18 ESP-Hi 的 `0402B102K500NT`（1nF）同时标 1nF 与 2.2nF；S15 庐山派的 `CL05A475MP5NRNC`（0402 4.7uF）同时挂 R0603/R0402；S20 键盘的 `0402B104J250NT` 同时挂 C0201/C0402——三处都会让贴片按料号发错尺寸的料。S10 的 20 条位号重复确认是四合一工程合并导出（四个子板 R1 重名），按板导出不会出现，规则消息已写明这一情形。
- 技术进度：分类补齐 `LDO/BZ/BUZ/LS/SPK/T/VR/RP/POT` 前缀；继电器/蜂鸣器纳入 `param_spec_missing`（线圈/额定电压），S04 的 K1–K4 立即命中。规则集升到 v1.3.0（离线 25 条 + 供应链 8 条），页面与 README 里写死的“32 条”改为按实际条数表述。
- 测试结果：新增 `tests/test_real_bom_regressions.py` 11 条用例，逐条对应本轮发现的真实写法；全量 `173 passed`。
- 文档：新增 `docs/results-20boards.md`（口径、逐条改动依据、每块板明细、规则前后对照、真实缺陷清单、未解决项），README 增「46 块真实开源板的回归结论」并指向该文档。
- 遗留问题：合并导出的 BOM 只能提示、不能替用户拆板；`U` 当排针/LED 用这类位号规范保留 Info；焊盘/丝印/装配方向需要 PCB/DFM 数据，超出 BOM 文本能力；蜂鸣器样本为 0、继电器仅 S04 四只，等新工程验证；供应链 8 条仍用本地 catalog。
- 联网后补记：`git push` 恢复。原因是 GitHub 走 HTTP/2 被本地网络重置（`Recv failure: Connection reset`），`git config --local http.version HTTP/1.1` 后推送成功，`4c8d529` 的 CI 为 success。
- 技术进度：新增 `easybom audit-dir <目录>` 批量审计子命令（`easybom/batch.py`）：递归扫描全部 CSV/XLSX，逐文件跑离线规则，输出汇总表（文件 / 行数 / E·W·I / 主要问题）+ 规则命中排行（含建议动作）；`--details` 按相对路径镜像写单文件离线报告；跳过隐藏文件、`~$` 锁文件和桥接的 `pages/` 逐页中间表；单个文件读不了只记录原因、不中断整批（读失败退出码 1，目录不存在/没有 BOM 退出码 2）；批量模式不调用模型。
- 技术进度：`_read_csv_text` 增加 GB18030 回退——中文 Windows 下 Excel 另存的 GBK CSV 之前直接 `UnicodeDecodeError`，现在能读；仍解不开才抛错。
- 技术进度：版本升到 v0.2.3（`__init__.py` / `pyproject.toml` / `extension.json`），扩展描述里的「32 条离线规则」改为「离线 25 条规则」，重建并替换预打包 `release/easybom_v0.2.3.eext`。
- 文档：统一过期数字——README 的 `162 passed` → `179 passed`，design.md 的规则分级清单按 v1.3.0 重写（Error 3 / Warning 13 / Info 9，含 `purchase_key_missing`、`missing_manufacturer_pn` 与 `designator_gap` 已降级）、「24/32 条」→ 25 条；results.md 标注已被 `results-20boards.md` 取代，并把 24/128 改为 25/179。
- 测试结果：新增 `tests/test_audit_dir.py` 6 条（跳过隐藏/锁文件/pages、汇总与单文件报告落盘、坏文件不中断且退出码 1、空目录/不存在退出码 2、计数与直接审计一致、GBK CSV 可读）；全量 `179 passed`。
- 实测：`easybom audit-dir output/.bridge -o output/audit20/bridge_dir_summary.md` 跳过 pages 后扫到 63 个 BOM，全部读成功。
- 发布：打 `v0.2.3` 标签并发 GitHub Release（附 `easybom_v0.2.3.eext`），README 增加 Releases 下载入口；本地服务重启后 `/api/health` 返回 `version: 0.2.3`、规则集 `v1.3.0`。

- 技术进度（接入立创商城）：新增 `easybom/lcsc.py`（`LcscProvider`，实现 `SupplierProvider` 协议）：免账号实时查立创商城网页端两个公开查询接口——`so.szlcsc.com/query/product`（库存 stockNumber / 阶梯价 / 起订量 / productCycle + 自动下架→EOL / RoHS 标记 / 封装）与 `icsearch.szlcsc.com/pc/p/sub/search/num`（批量 subNum 替代料数）；`audit` / `checklist` / `audit-dir` / `audit-project` 四个子命令新增 `--lcsc` 开关（与 `--catalog` 同时传时以 `--lcsc` 为准）；查询结果落 `%APPDATA%\easybom\lcsc_cache.json`（TTL 24h、坏文件容错、临时文件原子替换），命中缓存不耗额度；查询前批量预取替代料数（50 个/批），替代料接口失败静默降级不误报。
- 关键技术发现（真实接口实测）：未登录调用 `so.szlcsc.com/query/product`，同一 IP 约 20 多个料号后返回 `code=411 强制用户登录`（放缓到 1 秒一个也照样触发，属次数配额而非请求速率）；EasyBOM 把 411 识别为 `LcscQuotaExceeded` 并熔断本次查询（不再刷接口），已查结果实时落盘，报告页眉如实写「已核对 X（实查/缓存）、未核对 Y（立创商城匿名额度受限，进度已缓存，重跑自动续查）」，重跑同一命令只查未缓存料号（断点续查）；登录用户可选 `EASYBOM_LCSC_COOKIE` 提高额度。另修一处隐患：查询异常不再被当成“查无此料”——`fetch_infos` 改记 `_lookup_error` 占位、`_audit_supply` 跳过该料号（旧用例 `test_provider_failure_does_not_break_audit` 同步改为断言不误报）。
- 真实板实测（S13 梁山派：38 行、36 个料号）：首轮实查 24 个（C301923 查无此料；C407681 库存 0；C362089 等无替代料）后触发 411；重跑 23 个命中缓存、13 个标注未核对（0 误报）。对照真实数据发现 `footprint_supplier_mismatch` 用旧“封装首段比较”几乎条条误报（DO-214AA(SMB) vs SMB_L4.6-W3.6…、DFN1006-2L vs DFN-SMD_L1.0-W0.6-BI、0402 vs led0402-rd、1008 vs ind-smd_l2.5-w2.0…、SMD3215-2P vs crystal-smd_l3.2-w1.5-1），改为 `_package_key` 保守归一（英制尺寸码/毫米尺寸反查、JEDEC 别名、SOT/TO/IC/晶振外形；引脚数未知只比种类；识别不了返回 None 不判）。S13 报告 Warning 35→14，封装误报清零。
- 测试结果：新增 `tests/test_lcsc.py` 13 条（字段映射、查无此料≠搜错命中、替代料批量预取、生命周期/RoHS 三态、网络失败不缓存、替代料降级、缓存持久化与过期、坏缓存容错、411 熔断、断点续查、411 不重试、状态行统计、CLI `--lcsc` 走假接口并落盘缓存）；`tests/test_supplier.py` 增加封装兼容判定真实对照参数化用例（19 兼容 / 9 不兼容 / 4 不判）与键归一示例；全量 `225 passed`。
- 版本/文档：版本升到 v0.3.0（`__init__.py` / `pyproject.toml` / `extension.json`），重建并替换预打包 `release/easybom_v0.3.0.eext`；README 重写「供应链校验」整节（`--lcsc` 用法、接口字段映射表、匿名额度与断点续查说明、`--catalog` 离线目录保留、换数据源示例）；发布 `v0.3.0` Release。
- 遗留问题：`--lcsc` 目前是 CLI 开关，尚未接进 `serve` 审计台页面；匿名额度有限，20 板共 501 个唯一料号要分多次重跑（或用登录 Cookie）才能查完；两个立创接口属商城网页前端内部接口（非官方开放平台 API），商城改版需同步调整解析。

- 技术进度（审计台接入立创商城开关）：`server.py` 的 `audit_bytes/audit_text/build_payload` 增加 `lcsc` 与 `supply` 摘要；`/api/audit`（JSON `lcsc`）与 `/api/audit-file?lcsc=1` 可开启实时核对；新增 `/api/supply` `{enabled}` 用同一份 BOM 原文切换开关并重算（关闭恢复纯离线、开启已缓存料号直接命中）；`rerun_mode` 保留 supply，`rerun_rules` 保留原会话的 lcsc 设置；`build_report` 把 `supply.status` 传给 HTML/Word 报告；立创查询在服务端做，大 BOM 控制台刷进度，结束后 `close()` 落盘缓存，匿名 411 熔断与断点续查逻辑原样复用。
- 页面变化：模式卡下方新增「供应链校验：联网核对立创商城」勾选框（默认不勾、不联网）；勾选/取消立即 POST `/api/supply` 重算，不用重新上传；结果区顶部显示状态行（已核对 X（实查 a、缓存 b）、查无此料 n、未核对 u）；三档模式、EDA 扩展读取当前工程（`readFromEda`）、文件上传与粘贴文本都会带上 `lcsc` 设置；导出的 Markdown 摘要也带状态行。
- 测试结果：`tests/test_server.py` 新增 5 条（页面有开关且默认关 / 审计 lcsc 开与默认为纯离线 / audit-file 的 lcsc=1 / `/api/supply` 开关往返与重开全走缓存、切规则不丢开关、HTML 报告带状态行 / 没有原文的 XLSX 会话明确 400）；全量 `230 passed`。
- 版本/文档：版本升到 v0.3.1（`__init__.py` / `pyproject.toml` / `extension.json`，扩展描述补「可选立创商城实时核对」），重建并替换预打包 `release/easybom_v0.3.1.eext`；README 供应链节、页面可改项与测试数字同步。
- 遗留问题：浏览器页面里对 XLSX 来源的会话切换供应链开关需要重新上传（服务端只保留 CSV/文本原文用于重算）；匿名额度仍有限（约 20 多个料号/轮，缓存 24h 断点续查）；`LcscProvider` 两个接口仍是商城网页前端内部接口，改版需同步调整解析。

- 体验修复（模式②从「网页粘贴回填」改为「AI 一键分析」）：不再让用户复制提示词、再粘贴回复。新增 `easybom/ai_web.py`，用 Playwright 驱动本机已安装的 Edge/Chrome（不下载额外内核）：打开 DeepSeek 网页版 → 新建对话 → 填入规则审计提示词 → 发送 → 等回复稳定 → 把页面渲染的 HTML 表格还原成 Markdown 管道表 → 复用 `parse_audit_table` 解析成八列审计表；登录态保存在 `%APPDATA%\easybom\web_profile`，首次需在弹出的窗口登录一次（超时返回 408 并提示重点），之后自动复用。
- 模式②策略：新增 `POST /api/ai/web` 与 `server.run_web_ai()`；本机已配置 API Key（`.env` → `EASYBOM_AI_*` 或页面「设置 Key」）时直连模型最快（问题 ≤35 单次请求，>35 自动分批），按估算量计费；未配置 Key 时自动走 DeepSeek 网页版（0 元）。前端移除 `#promptBox` / `#replyBox` / 复制按钮 / 回填解析按钮，改为 `#webAiCard` 一张卡：点模式②或「一键 AI 分析」后自动等待并切换到「AI 审计表」；导入 BOM / 从 EDA 读取时若当前已在模式②也会自动分析；卡片显示当前引擎、行数与估算费用/0 元。
- 测试结果：新增 `tests/test_web_ai.py` 4 条（页面不再含手动粘贴控件、`/api/ai/web` 生成并写回八列表、登录超时返回 408、本地 mock DeepSeek 页面用真实 Edge 无头跑通「填词→回车→HTML 表格转 Markdown→解析」）；全量 `234 passed`。本机实测：问题板 problem_board 离线审计后点模式②，4.7 秒生成 12 行 AI 审计表，估算 ¥0.0036；真实 DeepSeek 登录页判定与登录超时错误分支也跑通。
- 版本/文档：版本升到 v0.3.2（`__init__.py` / `pyproject.toml` / `extension.json`），`playwright>=1.40` 加入依赖；README 三档模式表与说明改为「AI 一键分析」并说明 0 元网页版与 Key 直连的差异；重建并替换预打包 `release/easybom_v0.3.2.eext`。
- 遗留问题：真实登录态下的 DeepSeek 对话抓取目前靠本地 mock 页面回归 + 官网前端脚本中的 `.ds-markdown` 类名/输入框 placeholder 佐证，本机没有可用登录账号做端到端实跑；如 DeepSeek 网页版改版，输入框/回复容器选择器可能需要同步调整。无 Key 首次使用需在弹出窗口扫码登录一次。

- CI 修复（v0.3.3）：`Test #27` 在 GitHub Ubuntu runner 失败在 `test_browser_automation_against_mock_deepseek_page` —— 原先把「浏览器启动 + 页面打开」计入 20 秒回复超时，runner 冷启动 Chrome 较慢时还没真正等回复就耗尽预算，报「发送提示词后没等到 DeepSeek 回复」。改为回复等待单独计时（发送后起算 `timeout_s`），浏览器启动/登录不再挤占 AI 生成等待时间；新增 `EASYBOM_WEB_OPEN_WAIT`（测试缩短打开等待）与 `EASYBOM_WEB_CHANNEL`（可强制 Edge/Chrome 通道）环境变量；超时错误区分「没发出去」和「没等到回复」。本地 `234 passed`，GitHub Actions run `49751846358` 通过；版本升到 v0.3.3 并重建 `release/easybom_v0.3.3.eext`。

- 技术进度（v0.3.4 打样下单清单）：针对「只打 1–2 块板」的普通用户重做审计台底部下单区——默认 1 套（1 块完整板），可选 1/2/3/5/10 套；只列本工程要贴的物料，同料合并（立创编号 → 制造商料号 → 值+封装）、剔除 DNP/NC 与零数量行、位号自然排序；页面实时给出本单需求与预计采购量，导出 BOM 数量按「单套用量 × 套数」计算，不再按批量采购误导。新增 `GET /api/order-plan?boards=N` 与 `GET /api/export/bom.csv?boards=N`，payload 带 `order` 计划。
- 技术进度（下单前参考价）：`LcscProvider.quotes()` 只读本次已核对缓存（不额外联网），`/api/supply` 结果带当前 BOM 料号的参考单价/起订量/库存，打样下单清单据此显示参考单价、起订量、预计采购量、参考小计与预计合计；分档单价取自公开接口最低起订档，页面明确标注「仅供预估，价格与交期以立创页面为准」，未核对料号显示「以立创为准」不编造价格。
- 关键技术判断：EDA 扩展 `getComponentsOrderUrl()` 打开的立创 BOM 配单页本身就是单个工程 1 套清单（实测手机床工程 4 种物料、采购套数 1 套、总价 ¥13.21），误解来自立创按起订量/整盘取整的「购买数量」（如单套 2 个电阻显示购买 100 个）；因此保留该一键配单页作为主路径，EasyBOM 负责跳转前把单套/套数、物料与参考成本讲清楚。
- 测试结果：新增 `test_order_plan_uses_lcsc_quotes_and_drops_zero_quantity`，全量 `236 passed`；Playwright 页面实测默认 1 套/切 2 套/报价列/导出预览无报错，缓存命中料号实测参考价与起订量取整正确。
- 遗留问题：立创匿名额度约 20 多个料号/轮，超过后下单清单仅有部分报价；参考价未含运费、优惠与交期差异；EDA iframe 内新下单卡尚未实机验收；下单后如需自动回填立创 BOM 仍需评估商城是否提供可写入口。


## v0.4.0：规则包、修复闭环、整机 BOM、CI 门禁与追问（2026-12-16）

- 技术进度：新增 `rulepack.py`（内置 strict 规则包 + 自定义 JSON 规则包，页面可导入并立即重算）、`fixplan.py`（确定性自动修复分类/数量 + 修订 BOM CSV 导出）、`product.py`（多板/变体/外购件整机 BOM 归并与报价）、`gate.py` + `notify.py`（CI 阈值门禁、忽略规则、Markdown 摘要、飞书/钉钉/企业微信/通用 webhook）、`ask.py`（基于当前审计/下单结果的本地追问与可选 AI 深答，失败回退本地）；`lcsc.py` 补 productId/替代料数/商品链接，下单清单新增库存不足、EOL、NRND 风险标记与风险物料统计。
- EDA 集成：扩展内页面新增「写回 EDA（分类）」按钮，仅对自动修复项调用 `sch_PrimitiveComponent.modify` 写入器件自定义属性「分类」，不改位号/封装/连接；权限与接口边界遵守只读桥接层。
- 修复：页面脚本中 `askOut` 提示语里的裸换行导致整个页面 JS 语法错误，改为转义 `\n`；新增 `test_page_script_has_valid_javascript`（用 `node --check` 静态检查页面脚本，无 node 时跳过）。
- 测试结果：新增 `tests/test_v04_features.py` 9 项用例；全量 `245 passed`（本地 Windows，pytest 51s）；Playwright 实测页面导入 problem_board.csv、规则包切换、提问、修复计划渲染无 pageerror；CLI 实测 gate（clean 退出 0 / problem 退出 1）、fix、product（standard/lite 变体）输出正常。
- 版本/发布：版本升到 v0.4.0（`__init__.py` / `pyproject.toml` / `extension.json`），重建 `release/easybom_v0.4.0.eext`；README 同步 v0.4 能力与命令，测试数字更新为 245 passed。

- 技术进度（缺陷注入器补齐 25/25）：`tools/inject_defects.py` 新增 7 条离线规则注入——board1 H2 料号改纯系列名 `HDR`（`mpn_series_only`）、MIC1 数量改 0 且不标 DNP（`zero_qty_unmarked`）；board2 U1 同时清空制造商料号与供应商料号（`purchase_key_missing`）、R2 清空料号保留普通阻值名称（`param_spec_missing`）；board3 R7 装配状态写 `DNP`（`dnp_marked`）；board4 C82 名称改「10uF 电解电容」且无极性标注（`polarity_note_missing`）；board5 R790 补「替代料」列填替代型号且无条件说明（`alternative_missing_condition`）。五板方案共 38 条改动，声明规则并集覆盖全部 25 条离线规则。
- 关键决策：扩展列（`装配状态`、`替代料` 等）只在方案确实用到时补到副本表尾，并在 manifest 记录 `added_columns` 便于修复脚本还原；`Value` 列沿用旧行为；`RULE_LEVEL` 同步修正 `missing_manufacturer_pn`、`designator_gap` 为 Info 并补 `purchase_key_missing`，与 `RULESET_LEVELS` 对齐。
- 测试结果：新增「五板方案并集覆盖全部离线规则且分级一致」「扩展列按需补列且副本可解析」两条回归；`tests/test_inject_defects.py` 6 passed；五板注入实测声明规则全部逐条命中（含目标位号进入对应 issue），原始板文件未改动。全量 `247 passed`（本地 Windows，pytest 49s）。

## v0.5.0：评估文档首批可靠性增强（2026-12-16）

- 背景：按《EasyBOM 项目深度评估与改进方案》优先处理“可靠性与生产文件一致性”，不扩展自研 DFM/仿真/自动选料。
- 技术进度（BOM↔CPL）：新增 `easybom/cpl.py`，支持 CSV/XLSX 坐标文件解析（位号 + X/Y 必填，层别/角度/封装可选）、BOM 器件角色分类（SMT / DNP / 选装 / 手焊直插 / 测试点结构件 / 零数量，跳过项按原因计数），并实现 10 条一致性规则：`bom_missing_in_cpl`、`cpl_missing_in_bom`、`duplicate_cpl_ref`、`dnp_in_cpl`、`variant_mismatch`、`invalid_coordinate`、`invalid_rotation`、`invalid_layer`、`cpl_package_mismatch`、`assembly_qty_mismatch`；新增 CLI `cpl-check`（别名 `cpl`，支持 Markdown/JSON 输出与 `--strict` 退出码），新增服务端 `POST /api/cpl-check` 和审计台页面「生产文件一致性」面板。
- 技术进度（AI 复核）：`summarize_batched` 改为动态分批（默认每批 ≤12 条 + 6000 字符提示词预算 + 30 批上限 + 4096 输出预算）；新增 `validate_audit_reply` 校验八列表格与 `finish_reason=length` 截断，失败同厂商放大额度重试一次后切备选/回退；`parse_audit_table` 兼容模型漏写行首 `|` 的情况；服务端默认分批参数同步为 12/30。
- 技术进度（供应链透明度）：`LcscProvider.coverage(total_parts)` 返回核实/查无此料/失败/额度跳过/未核对/覆盖率百分比/数据时间等状态拆分；状态行追加「覆盖率 P%」；`/api/audit*` 的 `supply.coverage` 返回该结构，兼容原有状态行断言。
- 技术进度（修复追溯与 R/C/L）：`fixplan.fix_change_record` 生成修复修改记录 JSON，CLI `fix --record`、服务端 `GET /api/export/fix-record.json`、页面「导出修改记录」均可导出（自动修复前后值/规则/行号 + 人工项数量）；`rules.py` 扩充电阻 `4R7`/`0R` 与电感 `10uH`/`4R7`/`100nH`/`2.2mH` 归一，减少备注与参数等价误报并保留真实不一致告警。
- 关键决策：CPL 检查按“辅助核对生产文件”定位，不判断坐标是否在板框内或角度方向；手焊件/测试点按原因跳过并计数，避免误报；新增 `cases/cpl_demo.csv` 与 `cases/cpl_demo_mismatch.csv` 用于复现。
- 测试结果：新增 `tests/test_cpl.py` 7 条、AI 校验/动态分批 4 条、供应链覆盖率 2 条、服务端页面与 `/api/cpl-check` 2 条、R/C/L 归一 3 条；全量 `265 passed`（本地 Windows，pytest 51.63s）；CLI 实测 `cpl-check` 正常/异常样例与 JSON/Markdown 输出通过。
- 版本/文档：版本升到 v0.5.0（`__init__.py` / `pyproject.toml` / `extension.json`），重建 `build/easybom_v0.5.0.eext` 并复制到 `release/easybom_v0.5.0.eext`；README 同步 v0.5 能力（CPL 一致性、修复修改记录、R/C/L 归一）、命令与测试数字 265 passed。
- 遗留问题（未在本轮实现）：真实工程人工标注的准确率/误报率/漏报率 Benchmark、修复事务记录/恢复、点击问题定位 EDA 器件、R/C/L 参数与采购料号交叉核对、Windows 一键安装包，以及 v0.6–v1.0 其余路线图项。

## v0.5.1–v0.5.2：Benchmark 评测体系与安全修复撤销（2026-12-16）

- 技术进度（v0.5.1 Benchmark）：新增 `easybom/benchmark.py` 与 CLI `benchmark run|validate|compare|report`，支持 `real_annotated` / `injected` / `regression` / `public` / `holdout` 五类数据集；输出 TP/FP/FN/TN、Precision/Recall/F1/FPR/FNR 与规则排行，无有效分母输出 `N/A`，未全量标注的案例把未知命中记为未审核而不冒充无误报。新增 `benchmark/` 目录（schemas、tools、injected 五板注入集、CPL 回归集、real_annotated 标注规范、v0.5.0 基线、JSON/Markdown/HTML 报告），CI 增加 validate/run/compare 防回退步骤。问题反馈接口 `GET/POST /api/feedback` 与页面「确认问题/误报/设计允许/稍后处理 + 导出问题反馈」落地。
- 技术进度（v0.5.2 安全修复）：`fixplan.py` 为自动修复分配 `CH-xxx`、`risk=low`、`selected`，支持按 `selected_ids` 部分应用；修改记录升级 schema 2.0（`transaction_id`、源/结果 SHA-256、`selectedCount`、逐项 `selected/apply_status`，保留旧 `autoFixes[]` 兼容）。新增 `get_undo_status/undo_fix_items/undo_preview/undo_fix_csv`：只恢复当前值仍等于修订后值的项；人工修改过的项记冲突并保留现值；已恢复项幂等跳过；未勾选应用的记录项不参与撤销。CLI `fix` 新增 `--preview/--plan/--apply-plan/--select/--force`（计划绑定源文件哈希，源文件变化拒绝应用），新增 `undo` 子命令；服务端新增 `GET /api/fix/history`、`POST /api/fix/preview|apply|undo-preview|undo`，页面修复建议区新增勾选框、已选计数、「上传修订 BOM 撤销」按钮与撤销冲突提示。
- 关键修复：修复 `_items_to_csv` 在数量无法解析时导出空值的问题（改为保留原始 `quantity_raw` 文本）；修复重复 UTF-8 BOM 导致表头识别失败；修复 `_current()` 浅拷贝导致 `lastFix/fixHistory` 写入不生效（新增 `_current_ref()`）；撤销仅统计已应用变更，避免部分勾选场景误报冲突。
- 测试结果：新增 `tests/test_benchmark.py` 9 条、`tests/test_fix_safety.py` 7 条；全量 `281 passed`（本地 Windows，pytest 52.85s）；`benchmark validate/run/compare --fail-on-regression` 通过。
- 版本/文档：版本升到 v0.5.2（`__init__.py` / `pyproject.toml` / `extension.json`），重建 `release/easybom_v0.5.2.eext`；README 补 v0.5.1/v0.5.2 章节与命令。
- 遗留问题：真实工程人工标注 Benchmark 尚无数据；EDA 点击定位、Windows 安装包、R/C/L 采购料号参数交叉核对、生产文件联合核对、成本/库存阶梯价、标准物料库、ECO/变体、AI 工程证据等路线图项尚未实现。

## v0.5.3：EDA 点击定位与审计任务上下文（2026-12-16）

- 技术进度：核实本机 EDA 专业版 SDK（`pro-api/0.3.101.420b48f4/api-types.d.ts`）的工程树、图页打开/等待就绪、原理图/PCB 器件读取、选中与缩放到选中接口，记录到 `docs/eda-capabilities.md`。
- 技术进度：问题清单每条带位号的问题新增「定位原理图 / 定位 PCB / 复制位号」；定位按工程树遍历所有图页/PCB，逐页打开后按位号查找，多候选（多板/多页同名位号）展示候选列表供选择，定位后调用 `doSelectPrimitives` + `zoomToSelectedPrimitives`，支持收起；非 EDA 环境用复制位号兜底。
- 技术进度：审计结果新增 `auditId` 与 `context`（工程名、板数、各板图页/PCB 名称），修复计划与修改记录绑定 `auditId`；页面 `/api` 请求自动携带 `X-EasyBOM-Audit-Id`，服务端按审计 ID 查找会话，解决多标签页/旧页面操作串到另一块板的问题；不带请求头时保持最近一次审计兼容行为。
- 测试结果：新增 `tests/test_v053_eda_locate.py` 4 条（上下文绑定、auditId 请求头隔离、页面定位控件、能力文档）；全量 `285 passed in 53.33s`；Playwright + mock EDA 实测页面点击「定位原理图」选中 `P-R1` 并缩放，点击「定位 PCB」选中 `PCB-R1`，无 pageerror。
- 版本/文档：版本升到 v0.5.3，重建 `release/easybom_v0.5.3.eext`；README 补 v0.5.3 章节。
- 遗留问题：Windows 安装包、采购料号参数交叉核对、生产文件联合核对、成本/库存阶梯价、标准物料库、ECO/变体、AI 工程证据、团队工程化与真实工程人工标注 Benchmark 尚未完成。

## v0.5.4：Windows 安装包、启动器与环境诊断（2026-12-16）

- 技术进度（启动器）：新增 `easybom/gui.py` 与 `tools/entry_gui.py`，tkinter 启动器自动探测已运行的 EasyBOM 服务（重复启动直接复用，不产生第二个冲突服务），否则从 8787 起自动挑空闲端口拉起步服务；提供打开审计台、安装 EDA 扩展（打开目录+复制路径+导入指引）、运行诊断、检查更新、登录 Windows 自启动开关，关闭时只停止自己启动的服务。
- 技术进度（诊断与健康检查）：新增 `easybom/doctor.py` 与 CLI `easybom doctor [--json] [--service-url URL]`，检查运行环境、本地规则资源、Web 页面内联资源、配置目录可写、BOM/CPL 样例解析、本地服务、AI 配置与 EDA 扩展提示；`/api/health` 增加 `application`、`status`、`api_version`、`port`、`capabilities`，并保留旧字段兼容。
- 技术进度（Windows 打包）：新增 `tools/easybom.spec`（PyInstaller 多入口 onedir 同时生成 `EasyBOM.exe` 与 `EasyBOM-Server.exe`）、`tools/installer.py`（当前用户安装器：默认 `%LOCALAPPDATA%\Programs\EasyBOM`、开始菜单/桌面快捷方式、HKCU 卸载登记、静默模式与中文/空格路径支持）、`tools/uninstaller.py`（图形/静默卸载，询问是否保留用户配置）和 `tools/build_windows_package.py` 一键构建脚本；`release/` 生成 `EasyBOM-Setup-v0.5.4-x64.exe`、`EasyBOM-Portable-v0.5.4-x64.zip`、`easybom_v0.5.4.eext`、`SHA256SUMS.txt`、`QUICKSTART.md`。
- 关键修复：修复安装器把 `/S` 直接传给 argparse 导致双击启动抛出 `invalid option string '/S'` 的问题（统一转换为 `--silent`）；修复窗口卸载器使用 `timeout` 失败导致目录残留的问题（改为 `cmd /c ping ... & rmdir` 并正确传整条命令行）；修复 PyInstaller 打包后中文控制台输出乱码（Server 入口统一 stdout/stderr UTF-8）。
- 测试结果：新增 `tests/test_v054_package.py` 8 条（doctor 报告/服务探测、health capabilities、GUI 探测/端口选择/命令构造、CLI doctor JSON、无 tkinter 导入、扩展包查找）；全量 `293 passed`（本地 Windows，pytest 91.38s）；实测冻结版 `EasyBOM-Server.exe doctor` 中文输出正常、8787 被占时自动回退 8788、中文+空格路径静默安装成功、卸载器静默卸载并清理目录。
- 版本/文档：版本升到 v0.5.4（`__init__.py` / `pyproject.toml` / `extension.json`），重建 `release/easybom_v0.5.4.eext`；README 增加 Windows 一键安装与 v0.5.4 章节，新增 `QUICKSTART.md`。
- 遗留问题：采购料号参数交叉核对（v0.6）、生产文件联合核对、成本/库存阶梯价、标准物料库、ECO/变体、AI 工程证据、团队工程化与真实工程人工标注 Benchmark 尚未完成。

## v0.6.0：采购料号参数交叉核对（2026-12-16）

- 技术进度（参数归一）：新增 `easybom/parameters.py`，统一解析阻值/容值/感值/精度/功率/耐压/电流/DCR/介质/极性到 SI 单位；电阻区分大写 `M`（兆欧）与小写 `m`（毫欧），支持 `4R7`/`R47`/三位数码法，修复旧规则 `4.7MΩ` 被小写化误判的问题；`parse_polarity` 先判无极性关键词，修复「无极性」被「极性」子串误判。`rules.py` 的 `_parse_resistor/_parse_capacitor/_parse_inductor` 改为委托该模块。
- 技术进度（核对引擎）：新增 `easybom/verify.py`。本地参数目录 JSON（按采购料号/制造商料号索引，支持 `parameters` 嵌套与 `sources[]` 多来源）；只核对 BOM 明确写出的参数要求，支持 `params` 按位号或 `supplier_pn:`/`mpn:` 补充要求；DNP/选装与非 R/C/L 器件跳过，缺料号单独标 `incomplete`，目录未收录标 `not_in_catalog` 不计参数错误，目录缺字段只报 `parameter_verification_incomplete`（Info）。实现 18 条规则：料号身份 3 条、电阻 3 条、电容 5 条、电感 4 条、封装 1 条、多来源冲突 1 条（Warning，冲突不贸然判对错）、信息不足 1 条（Info）。输出逐行状态、覆盖率（要求/已比对/一致/不符/缺目录值/未判定/冲突/覆盖率）、连续证据编号 `EV-000001`（原始值、归一值、单位、来源、来源链接、数据时间）与 Markdown/HTML/JSON 报告。
- 技术进度（CLI/服务/页面）：CLI 新增 `easybom verify BOM --catalog catalog.json [--params params.json] [-o .md|.html|.json] [--strict] [--json]`；服务端新增 `POST /api/verify`（无 bomText 时复用当前审计会话 items，兼容 XLSX）、`GET /api/verification/latest`、`GET /api/evidence/<id>`，结果最多保留最近 5 次并按 `X-EasyBOM-Audit-Id` 隔离；审计台结果区新增「采购料号参数交叉核对」面板，支持上传目录/要求 JSON、核对摘要、问题表、覆盖率明细、证据链与点击证据编号回查（展示原始值/归一值/单位/来源/数据时间），并可下载核对 JSON。
- 示例与测试：新增 `cases/verify_catalog.json`、`cases/verify_bom.csv`（23 行覆盖全部 18 条规则）及 `tests/test_v06_verify.py` 8 条（参数解析边界、18 规则/状态/证据链、多来源冲突、只核显式要求与 params 覆盖、CLI MD/HTML/JSON + strict、服务端 `/api/verify`/latest/evidence、复用审计会话、页面控件）。全量 `301 passed in 67.18s`；Playwright + Edge 实测页面上传目录核对成功（Error 12 / Warning 5 / Info 3，覆盖率 97.2%，144 条证据，详情含归一值，无 pageerror）；CLI 实测 `verify_demo.md/html/json` 与 `--strict` 退出码 1。
- 关键决策：参数目录为本地可复现数据，不自动选料/不推替代料、不联网补参数；目录多来源不一致时只报 Warning 并保留冲突值；覆盖率同时统计缺目录值与无法判定要求；Windows 安装包/便携包/扩展同步升到 v0.6.0。
- 版本/文档：版本升到 0.6.0（`__init__.py` / `pyproject.toml` / `extension.json`），更新 README、QUICKSTART 与 roadmap，重建 `release/easybom_v0.6.0.eext` 及 Windows 发布包。
- 遗留问题：生产文件联合核对、成本/库存阶梯价、标准物料库、ECO/变体、AI 工程证据、团队工程化、真实工程人工标注 Benchmark 与 v1.0 发布尚未完成。


## v0.6.1：参数可信度、目录导入与 Benchmark 升级（2026-12-16）

- 技术进度（可信度口径）：保留旧 `coverage` 字段兼容并标注 `legacy_hit_only`；新增 `parameterChecks` 检查级状态与六项指标；未匹配/来源冲突/缺值不计入完成率。样例 23 行 BOM：旧口径 140/144 = 97.2%（仅目录命中 19 行），新口径总检查项 156、完成 139（89.1%）、身份匹配 19/21（90.5%）、目录参数完整 140/156（89.7%）、可比较 139/156（89.1%）、参数符合 123/139（88.5%）。
- 技术进度（目录导入）：新增 `easybom/catalog.py`，CSV/XLSX/JSON 导入、编码识别、表头别名映射、多工作表、重复料号多来源合并、rawFields 留存、未知列与无法解析单位告警、模板生成与目录校验；CLI 新增 `catalog template/import/validate`。
- 技术进度（身份与证据）：MPN 改为完整精确比较，多候选报 `ambiguous_identity`；结果新增 `verificationId/auditId/sourceBomHash/sourceCatalogHash/rulesetVersion/parserVersion`，新增按 verificationId 隔离的整次结果与证据接口。
- 技术进度（供应链复用与页面）：`/api/verify` 支持 `reuseSupply` 读取本机立创缓存；页面升级 JSON/CSV/XLSX 目录上传、模板下载、导入摘要、指标卡、检查项筛选与未完成清单导出。
- 技术进度（Benchmark）：新增 `REG-verify-all-rules` 与 `REG-verify-clean` 回归案例并将 18 条参数规则纳入规则级统计；9/9 案例 TP 60 / FP 0 / FN 0，对 v0.5.0 无回退，新增 v0.6.1 基线。
- 测试结果：新增 `tests/test_v061_verify_upgrade.py` 12 条；全量 pytest `313 passed`（79.78s）；Playwright + Edge 页面实测通过——上传 BOM 与 JSON 参数目录、指标文案与数值显示、`source_conflict` 筛选定位检查项、`.evlink` 隔离证据详情（EV-000012，10kΩ vs 4.7kΩ）、模板保存提示、`verificationId=VF-0001`、`rulesetVersion=1.0`、`pageerrors: []`。
- 遗留问题：成本/库存阶梯价、标准物料库、ECO/变体、AI 工程证据、团队工程化与真实工程人工标注 Benchmark 尚未完成。

## v0.6.2：工程实例同步、修改检测与增量复审（2026-12-16）

- 技术进度（实例模型）：新增 `easybom/instances.py`，把 BOM 行（含一行多位号）拆为统一实例，关联原理图/PCB/BOM/CPL/采购字段；支持多板同位号歧义标记 `component_identity_ambiguous`；按位号前缀与 BOM 文本推断器件角色（电气/测试点/机械/安装孔/光学定位/文档/未识别）与装配方式（SMT/THT/手焊/机械/外购/DNP/选装/未识别）；快照归一化、摘要哈希、快照对比与字段级 `detect_changes`、问题状态机（Open/Resolved/Changed/Removed/Waived，支持 Stale 备注）、`quick_recheck` 增量复审（受影响 BOM 行局部规则 + 全局规则全量；未受影响问题按当前 BOM 行号重映射；与全量结果比对不一致自动回退）。
- 技术进度（EDA 桥接与 CLI）：新增 `tools/export_project_snapshot.js` 只读采集工程各板原理图页与 PCB 器件（位号/器件ID/值/封装/是否入BOM/MPN/厂商/采购料号/PCB 层/坐标/角度）；`bridge.load_project_snapshot`；CLI 新增 `project-snapshot` 与 `instances`。
- 技术进度（服务端与页面）：`server.py` 会话保存快照/实例索引/变更报告/问题状态/豁免；首次快照为基线，后续变化标记 Stale；新增 `GET /api/project/instances`、`POST /api/project/snapshot`、`POST /api/project/recheck`（affected/full，lcsc 会话强制全量）、`POST /api/issue-status`；页面新增工程同步面板、状态徽标与豁免按钮，多工程按 `X-EasyBOM-Audit-Id` 隔离。
- 测试结果：新增 `tests/test_v062_project_sync.py` 9 条；单文件 9 passed；全量 pytest 322 passed；页面脚本 `node --check` 通过。
- 版本/文档：版本升到 0.6.2（`__init__.py` / `pyproject.toml` / `extension.json`），README / QUICKSTART / roadmap 增加 v0.6.2 说明。
- 遗留问题：真实嘉立创 EDA 工程中的快照脚本需人工打开软件后复测；v0.6.3 多源工程一致性与 v0.6.5 生产交付中心待实现。

## v0.6.3：多源工程一致性检查（2026-12-16）

- 技术进度（规则与矩阵）：新增 `easybom/consistency.py`，基于统一实例索引实现 14 条跨源规则（7 条原理图/BOM/PCB 缺失与封装/值冲突、3 条 PCB/BOM↔CPL 复用去重规则、装配变体、生产修订、来源过期、实例身份歧义）；一致性矩阵逐位号给出原理图/PCB/BOM/CPL/采购核对五列状态；器件角色与装配方式沿用实例模型推断；缺数据源时规则进入 skipped 并给出原因，不当作通过；参数等值比较支持 4K7/4700Ω、100nF/0.1uF 等归一写法；PCB 元件导出支持 CSV/XLSX。
- 技术进度（模板与报告）：四种分级模板 personal（BOM）/strict（BOM+原理图+PCB+CPL）/smt（BOM+CPL）/production（全部+参数目录）；结论优先级 BLOCKED > INCOMPLETE > REVIEW > PASS 且保留多状态；联合核对报告输出 JSON/Markdown/HTML，含数据源、结论总清单、问题列表、矩阵、BOM/CPL/采购差异、角色装配、未通过规则证据、不通过项证据与全部规则总清单。
- 技术进度（CLI/服务端/页面）：CLI 新增 `consistency` 子命令；`server.py` 新增 `POST /api/consistency`（支持 BOM 文本/会话 BOM、快照/会话快照、PCB 文件或行、CPL 文件或文本、参数目录文件或对象、最近参数核对复用）、`GET /api/consistency/latest` 与 health 能力；审计台新增「多源工程一致性」面板，EDA 内自动采集当前工程快照，页面脚本通过 `node --check`。
- 测试结果：新增 `tests/test_v063_consistency.py` 11 passed；全量 pytest 333 passed；Playwright + Edge + mock EDA 实测 PASS；CLI strict 模式缺数据返回 1。
- 版本/文档：版本升到 0.6.3（`__init__.py` / `pyproject.toml` / `extension.json`），README / QUICKSTART / roadmap 增加 v0.6.3 说明。
- 遗留问题：真实嘉立创 EDA 工程快照与真实 PCB 导出清单尚未人工复测；v0.6.5 生产交付中心待实现。
## v0.6.4：打样前一键检查与交付状态（2026-12-16）

- 技术进度（preflight 引擎）：新增 `easybom/preflight.py`，汇总六项检查：BOM 结构审计（离线规则）、数量与位号、采购参数核对（复用 verify 结果）、多源一致性（复用 v0.6.3 引擎与分级模板）、供应链与库存（只读传入 supply 结果，未查询/查无此料/额度受限标记 REVIEW）、成本估算（只使用已取得的供应链参考单价，未报价行不编造价格）；统一交付状态 PASS/REVIEW/BLOCKED/INCOMPLETE 且支持多状态并存；5 种交付场景模板 personal/smt/strict/batch/offline 决定必需检查。
- 技术进度（CLI/服务端/页面）：CLI 新增 `preflight` 子命令（支持 snapshot/pcb/cpl/catalog/meta/supply、--profile、--boards、--json、--strict、-o）；`server.py` 新增 `POST /api/preflight`（默认复用当前会话 BOM/工程快照/供应链结果/当前标签页最近一次参数核对，可显式传 BOM、CPL/PCB/目录与 supply）、`GET /api/preflight/latest`、health capabilities `preflight`；审计台顶部新增「打样前一键检查」面板（场景选择、一键运行、状态/检查清单/阻塞与待确认列表、下载 JSON/Markdown），页面脚本通过 `node --check`。
- 测试结果：新增 `tests/test_v064_preflight.py` 8 passed；全量 pytest 341 passed；Playwright + Edge + mock EDA 实测 PASS（SMT 模板 3/3 必需检查完成）。
- 版本/文档：版本升到 0.6.4（`__init__.py` / `pyproject.toml` / `extension.json`），README / QUICKSTART / roadmap 增加 v0.6.4 说明。
- 遗留问题：v0.6.5 生产交付中心（交付 ZIP、内部完整包与对外生产包区分、package-check 校验）待实现；企业批量模板的批准物料/变更记录字段待后续补充。
## v0.6.5：生产交付中心与交付包校验（2026-12-16）

- 技术进度（交付包引擎）：新增 `easybom/delivery.py`，生成 `00_交付说明 / 01_BOM / 02_CPL / 03_参数目录 / 04_采购核对 / 05_报告 / 06_证据` 分目录 ZIP，含 `manifest.json`（文件大小/SHA256/状态/场景/工程信息）与 `SHA256SUMS.txt`；综合审计报告为自包含可打印 HTML（浏览器打印即可导出 PDF），未提供的 CPL/目录生成缺失说明报告而不是伪造通过。
- 技术进度（交付边界）：`production` 对外生产交付包排除 `参考价格明细.csv`、`内部审核记录.json`、`内部证据完整.json` 与供应链报价/采购历史/用户配置；`internal` 内部工程完整包保留参考价格明细、内部审核记录与完整证据链，并在记录中提示请勿直接外发工厂。
- 技术进度（校验/CLI/服务端/页面）：`check_delivery_package` 校验 ZIP 路径安全、重复条目、manifest 文件列表/大小/SHA256、`SHA256SUMS.txt`、核心交付文件与生产包脱敏约束；CLI 新增 `package`（`--mode`、`--profile`、`--json`、`--strict`、`-o`）与 `package-check`；服务端新增 `POST /api/package`（application/zip 下载，文件名 ASCII 安全，`mode` 非法返回 400）与 health `package` / `package_modes`；审计台打样前一键检查结果区新增「导出生产交付包」「导出内部完整包」按钮。
- 测试结果：新增 `tests/test_v065_delivery.py` 6 passed；全量 pytest `347 passed`（106.91s）；Playwright + Edge + mock EDA 实测 UI OK（生产包 19 个文件、内部包 21 个文件均通过 `package-check`，pageerrors []）；页面脚本 `node --check` 通过。
- 版本/文档：版本升到 0.6.5（`__init__.py` / `pyproject.toml` / `extension.json`），README / QUICKSTART / roadmap 增加 v0.6.5 说明。
- 遗留问题：综合审计报告首版采用可打印 HTML，尚未内置服务端 PDF 渲染；真实工厂交付格式与企业批量模板批准物料/变更记录字段待后续补充。
## v0.6.6：遗留问题闭环——真实 PDF、文档交付目录与企业批量生产资料（2026-12-16）

- 技术进度（PDF 报告）：新增 `easybom/pdf_report.py`（reportlab Platypus），交付包 `04_审计报告/综合审计报告.pdf` 为真正 PDF，包含状态卡、检查总览、阻塞/待确认、BOM 审计、参数核对、多源一致性、供应链与成本估算（`production` 模式不输出参考价格明细）、企业批量资料、下一步与免责声明、页码页脚；中文字体按 Windows/Linux/macOS 候选自动回退到 CID 字体。
- 技术进度（交付目录与变更）：重写 `easybom/delivery.py`，ZIP 根目录 `EasyBOM_<工程>_<变体>/`，下设 `00_交付说明 / 01_BOM / 02_贴片装配 / 03_采购 / 04_审计报告 / 05_工程变更 / 06_证据` 与 `manifest.json`、`SHA256SUMS.txt`（schema 1.1）；`05_工程变更` 写入修复记录（显式变更记录优先，否则生成 preview 预览）、变更摘要 CSV、版本对比报告 HTML（支持 `--previous-bom`；缺上一版时明确提示未对比）；`package-check` 兼容旧 v0.6.5 扁平包（schema 1.0）。
- 技术进度（企业批量模板）：`preflight.py` 新增四项 batch 必需检查：`approved` 批准物料核对（支持字符串/对象/映射格式及禁用清单，未批准/禁用料号进入阻塞项）、`change_record` 变更记录核对（preview/draft/修订号不一致/无变更转 REVIEW）、`waivers` 豁免记录核对（必须有说明和批准人，有效豁免按 findingId 从审计阻塞中剔除）、`delivery` 交付资料完整性检查；新增 `finding_id_for_issue` / `normalize_approved` / `normalize_waivers`。`cli.py` 的 `preflight`、`package` 增加 `--approved/--change-record/--waivers`，`package` 增加 `--previous-bom`；`server.py` `/api/preflight`、`/api/package` 支持对应字段并复用会话豁免与修复记录；`server_page.py` 打样前检查面板新增三个文件选择输入。
- 测试结果：`tests/test_v065_delivery.py` 更新为新目录布局与边界断言（6 passed）；新增 `tests/test_v066_leftovers.py` 7 passed（企业批量四项检查、批准/禁用/变更/豁免边界、真实 PDF、版本对比、CLI batch、旧扁平包兼容、服务端批量与 PDF）；全量 pytest `354 passed in 111.84s`；`ui_v066_check.py` Playwright + Edge + mock EDA 实测 UI OK（SMT 模板 PASS，生产包 22 文件 / 内部包 24 文件均通过 `package-check`，生产包根目录 `EasyBOM_MockProj_STANDARD` 且含真实 PDF；企业批量模板页面传入批准清单/变更记录/上一版 BOM 后四项新检查均识别，导出包含 TX-UI-1 与版本对比，pageerrors []）；页面脚本 `node --check` 通过；Windows 冻结版 doctor v0.6.6 全部 PASS，冻结版 package / package-check 通过（21 个文件已核对，内含 118624 字节 `%PDF-1.4` 综合审计报告）。
- 版本/文档：版本升到 0.6.6（`__init__.py` / `pyproject.toml` / `extension.json`），`pyproject.toml` 与 `requirements.txt` 新增 `reportlab>=4.0` 依赖；README / QUICKSTART / roadmap 增加 v0.6.6 说明并修复 QUICKSTART 尾部损坏内容。
- 遗留问题：真实嘉立创 EDA 工程快照与真实工厂回传交付格式仍建议在实机项目验收；规划文档 v0.7.0 起的采购成本、本地标准物料库、ECO 等属于后续版本。

## v0.6.7：生产正确性闭环与正式发布（2026-12-20）

- 技术进度（CPL 与坐标）：CPL 坐标改为整串严格解析，非法数字进入行级错误并阻断交付；X/Y 跨轴混用单位报 `cpl_axis_unit_mismatch`；工程快照统一携带 `unit` 与完整 `coordinate` 基准，缺失基准返回 `UNVERIFIED` 而不是静默比较；活动 CPL 与当前 BOM 版本、快照摘要、文件哈希绑定，换 CPL 或换快照后旧 `PASS` 立即失效。
- 技术进度（生产资格与交付）：统一 `productionEligible` 判定，只有预检 PASS 才能导出正式生产包；旧 CPL `FAILED`、缺失基准 `UNVERIFIED`、REVIEW 仅允许内部审计包；新增独立 `easybom package-check` 校验模式、清单、CPL 哈希、脱敏约束与文件完整性；人工豁免在页面填写批准人与说明并留痕；生产包备注自由文本脱敏；PDF 增加缺字回退。
- 真实 EDA 验收（嘉立创 EDA 专业版 V4.1.128）：RC1 阶段在真实「浇花」工程验证 2 块板/26 器件快照；旧 CPL 的 R1 ΔX=2.0066 mm 超过 0.05 mm 容差 → `FAILED` → 预检 `BLOCKED`、正式生产包 HTTP 400 被拒；新 CPL 24/24 `PASSED`；缺失基准为 `UNVERIFIED`；换 CPL 后旧通过状态失效，重新预检恢复。
- 真实 EDA 正式流程（「51单片机核心板」演示副本）：BOM 16 行、快照 40 实例、35 个 SMT 位号；BOM↔CPL 与 PCB↔CPL 均 35/35、容差 0.05 mm；首次预检 `REVIEW`（7 项 `purchase_key_missing`，必需检查 3/4）→ GUI 逐条填人工豁免（批准人「张三」，带 finding / 时间 / auditId 留痕）→ 重新预检 `PASS`（4/4）→ GUI 导出正式生产包 `51_production_v0.6.7.zip`（161,446 bytes，SHA256 `2515a4f447a91e3f1446db8118c8d3e11d4517cd047d19999321e4e92ada56c3`，manifest `status=PASS`、`toolVersion=0.6.7`，7 条豁免均有效）。
- 测试结果：2026-12-20 全量 `pytest -q tests --color=no` → **517 passed in 122.67s**；全新 venv 仓库外安装 wheel 后完成 audit → 快照 → CPL 2/2 PASSED → 预检 PASS → 正式包 → `package-check` `ok=true`。
- 安装与发布：v0.6.7 正式 Release 提供 Windows 一键安装包、便携版、标准 wheel、两个 `.eext` 与演示/文档资产，共 11 个资产；静默安装、内置服务 `/api/health`、卸载和便携版启动均通过。发布标签 `v0.6.7` 指向提交 `cb8d7f5`；扩展广场包处于审核中，安装包尚未做商业代码签名。
- 决策与口径：`2.0066 mm` 旧 CPL 偏移及 `EasyBOM-Demo/` 为明确标注的合成演示数据；真实「浇花」工程 26 个器件全部为插件/通孔，不作为 SMT 坐标演示对象。
- 供应链口径修正：`LcscProvider` 已在 v0.3.0 / v0.3.1 接入，CLI `--lcsc` 与审计台开关可用；依赖立创商城网页前端内部接口（非官方开放平台 API），匿名约 20 多个料号后触发 411，结果缓存 24 小时并支持断点续查。此前验收表中的“预留未接入”已更正。
- 模型实测：2026-12-20 重新执行 `render cases/problem_board.csv --ai`，真实调用 DeepSeek `deepseek-flash` 成功，2 批、12 行八列表格、耗时 8.1 秒、估算约 ¥0.0039；离线定级保持 Error 2 / Warning 5 / Info 6。记录见 `docs/模型实测记录.md` 与 `docs/evidence/model_repro_deepseek_2026-12-20.json`；备选厂商仅有配置与切换代码，尚未实测。
- 证据入口：新增 `docs/验收证据_v0.6.7.md`、`docs/模型实测记录.md` 与 `docs/reviews/v0.6.7-release/` 最终验收报告；README 首屏集中链接验收证据；`release/SHA256SUMS.txt` 补齐为覆盖 Release 中除自身外全部 10 个资产；A10 / A12 / A13 与 `docs/compliance.md` 已统一口径。
- 遗留问题：备选模型厂商尚未做真实调用；扩展广场审核结果待定；外部真实用户试用与社区反馈仍在起步阶段；参赛报名/立项通过时间记录需参赛者自行留存并向主办方确认。