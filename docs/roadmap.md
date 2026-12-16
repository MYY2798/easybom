# EasyBOM 一个月推进路线

## 1. 总体目标

在 2027-02-12 赛事提交截止前，完成一个可复现的工具生态赛道项目：

- 读取真实嘉立创开源工程导出的 BOM；
- 离线规则完成物料审计、多板汇总、改版对比和采购核对表；
- 可选接入大模型，对审计结果做中文解读和风险提示；
- 用 5 块不同器件规模的板子形成完整案例链；
- GitHub 公开仓库保留连续开发记录、测试、复现说明和演示视频。

## 2. 大模型接入原则

### 已确定边界

- 大模型只做**规则结果复核、报告归纳、补充待人工核对的线索**；定级权始终在离线规则引擎，模型不新增问题级别、不绕过规则下结论；
- 不让模型自动选料、推荐替代料、改写电路、修改 PCB；
- 规则引擎离线可跑；未配置模型密钥时，CLI 主流程必须正常输出报告；
- 模型适配器采用 OpenAI 兼容接口；首选 DeepSeek，备选智谱 GLM（`glm-4-flash`，免费稳定档）；
- 密钥只通过环境变量读取，不写入仓库、日记、报告或提交信息。

### 计划接口

- `EASYBOM_AI_BASE_URL`：主用模型服务地址；
- `EASYBOM_AI_API_KEY`：主用接口密钥；
- `EASYBOM_AI_MODEL`：主用模型名称；
- `EASYBOM_AI_PROVIDER`：主用厂商显示名（仅用于报告标注）；
- `EASYBOM_AI_BACKUP_BASE_URL` / `_API_KEY` / `_MODEL` / `_PROVIDER` / `_THINKING`：备选厂商同名字段，留空则不启用备选；
- `EASYBOM_AI_THINKING`：思考开关 `auto`/`off`/`on`，`auto` 仅对 DeepSeek 端点关思考；
- `EASYBOM_AI_TIMEOUT`：单次请求超时秒数，默认 45；
- `easybom.ai.summarize_issues(issues, context, items=None)`：返回中文解读；`items` 为原始物料行，模型只在规则命中位号相关行上复核与补充线索；按 主用 → 备选 顺序尝试，全部失败时回退本地规则摘要。

## 3. 五块测试板规划

| 轮次 | 目标器件数 | 板子来源 | 缺陷处理方式 | 日记记录内容 |
|---|---:|---|---|---|
| 第 1 轮 | 约 20 | 嘉立创开源硬件平台真实工程/BOM | 在副本中注入可控缺陷 | 工程链接、器件数、缺陷类型、命中规则、命令与输出 |
| 第 2 轮 | 约 80 | 嘉立创开源硬件平台真实工程/BOM | 在副本中注入可控缺陷 | 同上，补充与 20 器件板的规则表现对比 |
| 第 3 轮 | 约 150 | 嘉立创开源硬件平台真实工程/BOM | 在副本中注入可控缺陷 | 同上，检查分类汇总和批量问题识别 |
| 第 4 轮 | 约 220 | 嘉立创开源硬件平台真实工程/BOM | 在副本中注入可控缺陷 | 同上，检查报告可读性与性能 |
| 第 5 轮 | 约 300 | 嘉立创开源硬件平台真实工程/BOM | 在副本中注入可控缺陷 | 同上，形成最终完整演示案例 |

> 说明：真实开源板子不一定本身带缺陷。为保证审计案例可复现，原始工程保持不变；缺陷在 BOM 副本中按规则注入，并在日记中逐项记录注入原因，不伪装成原工程缺陷。

> 当前进度：五块案例 BOM 已收集归档（`cases/openhardware/`），实际物料种类 16/76/132/193/317，对应 ~20/80/150/220/300 档位；五块板均已用 `tools/inject_defects.py` 生成缺陷副本与 manifest（注入条目 14/5/4/4/3），声明的离线规则在副本上逐条断言命中，原始板不被回写。

## 3.1 规则后续边界

已落地的离线规则聚焦 BOM 结构层可判断的问题。2026-12 用真实工程对 CLI 做了只读探测，边界按可达性分三类，不在本月硬做：

- **A 类：CLI 已实测可读，列入下阶段工程增强（不联网）**：
  - net 连接关系：`sch_Netlist.getNetlist()` 的 `pinInfoMap` 给引脚号↔网络名，可做悬空/未连接引脚提示、原理图-PCB 位号对照；
  - 器件额定参数：网络表 `props`/PCB `otherProperty` 带额定电流/电压/温度/封装/MPN/datasheet，可回填物料行；
  - 贴片坐标：激活 PCB 文档后 `getPickAndPlaceFile` 导出坐标/层别/角度/SMD 标志，可做位号漏装/多装、SMD 与封装族对照；
  - 焊盘：`pcb_PrimitivePad.getAll()` 可核对焊盘数与封装引脚数。
- **B 类：基础数据可读，但需库几何解析（远期，误报风险高）**：极性 Pin1 与符号/封装朝向映射，要解析 `lib_Symbol`/`lib_Footprint` 几何；离线保留 `polarity_note_missing` 文本提示。
- **C 类：CLI 与本地拿不到，维持外部依赖或仿真范畴**：采购损耗、MOQ 合并、备料核算、库存/价格/EOL 依赖商城接口；降额/精度/温度裕量是否满足工况需工况数据与仿真；短路等 ERC 判定 CLI 未开放规则接口；多份 Gerber/钢网版本一致性比对价值低，不做。
- 阻容参数 E96 代号已支持解析，后续可补容值/阻值与封装尺寸（0402/0603）承载能力的宽松提示。

## 3.2 供应链层：接口已预留，真实商城接入暂缓

供应链校验的**接口协议、8 条规则、离线可复现路径、测试**已全部就位，当前默认关闭（`NullProvider`）。本轮调研了官方接入通路，结论是竞赛阶段暂不具备开通条件，因此不实现在线 Provider，只保留接入位：

| 阶段 | 状态 |
|---|---|
| 数据源协议 `SupplierProvider` | 已完成 |
| 8 条供应链规则（查不到/EOL/NRND/库存/单一来源/封装不符/MOQ/价格/RoHS） | 已完成 |
| 本地目录 `CatalogProvider` + 离线样例 | 已完成，可无账号复现 |
| `audit --catalog` 开关与报告状态标注 | 已完成 |
| 嘉立创/LCSC 在线接口实现 | **暂缓**：需账号注册与平台审批，凭证/权限具备后再实现 |

已调研的两条程序化通路：

- 国内 `open.jlc.com` 开放平台：有"元器件&MRO"业务线，但入驻需提交公司主体并走审核流程；
- 海外 LCSC Agent API：`/rest/api/agent/product/v1/productdetails`（按料号查详情）与 `/keywordsearch`（型号反查），需注册账号并申请接口权限；鉴权为请求头 `key/nonce/timestamp/signature`，签名是 SHA-256 小写 hex。

后续若取得凭证：新增一个实现 `lookup()` 的 Provider 即可，规则层与 CLI 不用改；`productdetails` 的请求参数名与返回字段映射需用真实料号探针校正。立创商城免费 Agent Key 仅走官方 Skill/MCP，无公开 HTTP 接口，不写入 CLI。

接入后覆盖率大致变化：纯 BOM 结构层约 86% → 加上供应链约 63%（对全集 38 项口径），再加上 EDA 网表比对可到约 68%。**工程裕量（降额/精度/温度）与电气网表类无法靠器件库接口解决**，需工况数据与网表，属仿真范畴，不承诺覆盖。

## 3.3 样例库扩充（阶段二：AI 复核样本）

目标：把样例扩到 10–20 块、总器件 1000+，让规则审计与 AI 复核在更多分类、参数档位上稳定输出固定八列审计表。样例分两层推进（见 `docs/design.md` 6.1）：

- **L1 BOM 样例（先行，离线可做）**：在 `cases/openhardware/` 继续按规模梯度补板（小 ~20、中 ~80–150、大 ~200–300），来源为开源平台导出的 BOM 表；每块登记名称、来源链接、物料行数、分类覆盖与审计分级计数。现有五板合计 734 行，距 1000+ 仍需补若干板。
- **L2 工程样例（CLI 链路）**：当前浇花 `.eprj3` 一块；新增工程需平台下载工程包（登录态）后经 `importProjectByProjectFile` 导入，或在 GUI 另存 `.eprj3`。老格式 `.eprj/.eprj2` CLI 读不到图页，GUI 复核一块画布空白、一块无法载入，不挽救、不纳入；平台登录会话需本人完成，CLI/脚本取不到。
- **AI 复核产出**：每块样例经规则引擎定级后，由模型在相关物料行上复核，输出「位号｜类别｜检查项｜发现｜证据｜风险｜建议动作｜人工确认」八列表；模型不选料、不推替代料、不改板，无法判断写「无法判断／需工程师核对」。
- **不做**：脚本批量生成完整大板（批量取库器件在 CLI 不可用、工程目录落盘受权限门控）；自动摆器件/绕线不跟进。

## 4. 外部反馈参考与不跟进项

从赛事群交流中只参考可复现的工程做法，不跟随聊天里的模型订阅、中转渠道或高风险自动布线话题：

- **采纳**：优先通过 EDA CLI 读取原生工程；保留从项目启动开始的连续 Git 记录；工具给出建议后由人工确认，不自动改写硬件设计。
- **不跟进**：自动摆器件、自动绕线、全流程自动画板；这类链路不确定性高，一个月内难以稳定复现，不适合保底。
- **不依赖**：多模型折腾、昂贵订阅或非官方中转；工具生态赛道按需接入一家可复现模型即可。

## 5. 每次合作的固定产出

1. 完成本轮可运行进度；
2. 补对应测试或样例；
3. 更新 README / 验收表 / 设计方案；
4. 在 `DEV_LOG.md` 只记录技术进度、测试结果、关键决策、遗留问题；报名、入群、账号状态等行政流程不写入；
5. 只有具备上述技术记录的提交才推送到 GitHub `master`；
6. 下一轮开始前先读取上一轮日记和验收表。

## 6. 四周里程碑

### 第 1 周：基础链路与小案例

- 完成 AI 适配器骨架和离线回退；
- 收集 20 器件开源板并形成缺陷副本；
- 跑通审计、报告、测试和 GitHub 记录。

### 第 2 周：中规模案例与汇总对比

- 完成 80、150 器件案例；
- 补多板汇总、改版对比和采购核对表导出；
- 验证规则在批量物料下的稳定性。

### 第 3 周：大规模案例与模型解读

- 完成 220、300 器件案例；
- 接入一个可用模型厂商跑通解读示例；
- 优化中文报告分类、风险分级和可读性。

### 第 4 周：交付整理

- 补齐 5 板案例、测试、复现说明；
- 录制演示视频；
- 检查仓库公开访问、话题标签、提交记录和赛事提交材料。

## 7. 评估文档落地跟踪（2026-12-16，v0.5.0）

按《EasyBOM 项目深度评估与改进方案》先落地可靠性与生产文件一致性，不引入自研 DFM/仿真/自动选料：

- 已完成（v0.5.0）：AI 复核动态分批 + 八列表格/截断校验与重试回退；供应链核对覆盖率与状态拆分（核实/查无此料/失败/额度跳过/未核对/时间）；BOM↔贴片坐标（CPL）一致性检查（页面面板 + `cpl-check` CLI + `/api/cpl-check`，覆盖缺失/多余/重复/DNP/选装/坐标字段/封装/数量与跳过原因统计）；R/C/L 参数归一扩展（电阻 `4R7`/`0R`、电感 `10uH`/`4R7`/`100nH`/`2.2mH`）；修复修改记录 JSON（CLI `fix --record`、`/api/export/fix-record.json`、页面「导出修改记录」，含前后值/规则/行号/人工项统计，原 BOM 不改写）；示例与 265 passed 回归。
- 待后续：真实工程人工标注 Benchmark（准确率/误报率/漏报率）、修复记录的可视化预览与一键撤销、点击问题定位 EDA 器件、R/C/L 参数与采购料号字段深度交叉核对、Windows 一键安装包，以及 v0.6–v1.0 其余路线图项。

## 8. v0.5.1–v0.5.2 落地（2026-12-16）

- 已完成：真实工程 Benchmark 评测体系（统一引擎、五类数据集、注入/CPL 回归集、基线防回退、JSON/Markdown/HTML 报告、问题反馈 API/页面导出）；安全修复预览与勾选应用（部分选择、计划绑定源文件哈希、修改记录 schema 2.0）、安全撤销与人工修改冲突保护（CLI undo、页面上传修订 BOM 撤销、服务端 history 接口）。
- 测试：全量 281 passed；benchmark validate/run/compare 通过。
- 继续待办：真实工程人工标注 Benchmark 数据、EDA 点击定位、Windows 安装包、采购料号参数交叉核对、生产文件联合核对、成本/库存阶梯价、本地标准物料库、ECO/产品版本、AI 工程证据、团队工程化与 v1.0 稳定性。

## 9. v0.5.3 落地（2026-12-16）

- 已完成：问题清单 EDA 点击定位（原理图/PCB，多候选选择、选中+缩放）、复制位号兜底；工程上下文 context 上报与展示；auditId 绑定修复计划/修改记录与请求头会话隔离；docs/eda-capabilities.md 能力核实记录。
- 测试：全量 285 passed；Playwright mock EDA 定位实测通过。
- 继续待办：Windows 安装包、v0.6 采购料号参数交叉核对、生产文件联合核对、成本/库存阶梯价、标准物料库、ECO/产品版本、AI 工程证据、团队策略、真实工程人工标注 Benchmark 与 v1.0 发布。

## 10. v0.5.4 落地（2026-12-16）

- 已完成：Windows 当前用户安装包（Setup exe）、便携版 zip、随包 EDA 扩展与 SHA256；桌面启动器（复用/自启本地服务、自动选端口、诊断、EDA 扩展引导、登录自启动）；`easybom doctor`；`/api/health` 能力与端口字段；PyInstaller 多入口与一键构建脚本。
- 测试：全量 293 passed；冻结版服务端口回退、中文路径安装/卸载、诊断输出实测通过。
- 继续待办：v0.6 采购料号参数交叉核对（本日继续）、生产文件联合核对、成本/库存阶梯价、标准物料库、ECO/产品版本、AI 工程证据、团队工程化、真实工程人工标注 Benchmark 与 v1.0 发布。

## 11. v0.6.0 落地（2026-12-16）

- 已完成：采购料号参数交叉核对（本地参数目录 JSON + `sources[]` 多来源；R/C/L 参数/精度/功率/耐压/介质/极性/Isat/Irms/DCR/封装/料号身份共 18 条规则；多来源冲突 Warning 不贸然判对错；目录缺字段只报 Info；查不到料号单列不计错误）；参数归一模块 `parameters.py` 并统一审计规则阻容感解析；覆盖率摘要与 `EV-` 连续证据链；Markdown/HTML/JSON 报告；CLI `verify`、`/api/verify`、`/api/verification/latest`、`/api/evidence/<id>` 与审计台核对面板；样例 `cases/verify_catalog.json` + `cases/verify_bom.csv`。
- 测试：新增 `tests/test_v06_verify.py` 8 条；全量 301 passed；CLI 与 Playwright + Edge 页面实测通过。
- 继续待办：生产文件联合核对、成本/库存阶梯价、标准物料库、ECO/产品版本、AI 工程证据、团队工程化、真实工程人工标注 Benchmark 与 v1.0 发布。

## 12. v0.6.1 落地（2026-12-16）

- 已完成（任务 A 可信度口径）：旧 `coverage` 字段兼容保留并标注 `legacy_hit_only`；新增 `parameterChecks` 检查级状态与六项指标 `identity_match_rate / requirement_coverage / catalog_parameter_coverage / comparable_rate / verification_completion_rate / parameter_conformance_rate`；未匹配、冲突、缺值不再计入完成率，报告 Markdown/HTML/页面同步展示。
- 已完成（任务 B 目录导入）：新增 `easybom/catalog.py`，支持 CSV/XLSX/JSON、UTF-8/GBK/UTF-16、中英文表头别名、多工作表、重复料号合并多来源、原值保留、未知列/坏单位告警、模板生成与目录校验；审计台与服务端支持上传与模板下载。
- 已完成（任务 C CLI）：新增 `easybom catalog template|import|validate`；`easybom verify --catalog` 直接支持 CSV/XLSX；错误返回结构化提示。
- 已完成（任务 D 供应链复用）：`/api/verify` 支持 `reuseSupply`，从本机立创缓存读取已查询到的包装/型号/来源，不发起网络请求；页面增加开关。
- 已完成（任务 E 身份匹配）：采购料号优先、厂商+MPN 次之、唯一 MPN 兜底；MPN 完整精确相等，禁止子串；多候选报 `ambiguous_identity` 不自动选；重复 supplier_pn 合并为多来源。
- 已完成（任务 F 证据绑定）：结果绑定 `verificationId/auditId/sourceBomHash/sourceCatalogHash/rulesetVersion/parserVersion`；新增 `/api/verifications/<vid>` 与 `/api/verifications/<vid>/evidence/<eid>`，旧 `/api/evidence/<id>` 兼容并按标签页优先。
- 已完成（任务 G 页面）：目录上传支持 JSON/CSV/XLSX、模板下载、导入映射摘要、六项指标卡、检查项筛选、未完成清单 CSV 导出。
- 已完成（任务 H Benchmark）：新增 `REG-verify-all-rules`（20 条、18 规则全覆盖）与 `REG-verify-clean`（零误报）；`VERIFY_RULE_LEVELS` 纳入统一评测，9/9 案例 TP 60 / FP 0 / FN 0，无回退，新增 `benchmark/baselines/v0.6.1.json`。
- 测试：新增 `tests/test_v061_verify_upgrade.py` 12 条；全量 pytest `313 passed`；Playwright 页面实测记录见 DEV_LOG。
- 遗留问题：成本/库存阶梯价、标准物料库、ECO/产品版本、AI 工程证据、团队工程化与真实工程人工标注 Benchmark 仍待后续版本。

## 13. v0.6.2 工程实例同步与问题定位深化（2026-12-16）

- 已完成：统一器件实例模型（`easybom/instances.py`：BOM 多位号拆实例、原理图/PCB/BOM/CPL/采购关联、角色与装配方式推断、多板歧义）；EDA 工程快照只读导出（`tools/export_project_snapshot.js`、`bridge.load_project_snapshot`、CLI `project-snapshot` / `instances`）；工程修改检测与逐字段差异、Stale 标记、快速复审（局部规则增量 + 全局规则全量 + 全量一致性校验/回退/行号重映射）；问题状态生命周期与人工豁免；多工程按 auditId 隔离。
- 接口与页面：新增 `GET /api/project/instances`、`POST /api/project/snapshot`、`POST /api/project/recheck`、`POST /api/issue-status`；审计台结果区新增「工程实例与修改同步」面板（刷新快照、重新核对相关器件、全量重新审计、问题状态标签与豁免按钮）。
- 测试：新增 `tests/test_v062_project_sync.py` 9 条；全量 pytest 322 passed；Playwright + mock EDA 页面实测通过。
- 遗留问题：真实 EDA 工程快照采集尚需在已启动的嘉立创 EDA 专业版实测；v0.6.3 多源工程一致性、v0.6.5 生产交付中心待继续。

## 14. v0.6.3 多源工程一致性（2026-12-16）

- 已完成：新增 `easybom/consistency.py`（14 条跨源规则：原理图/BOM/PCB/CPL 缺失与封装/值冲突、装配面冲突、装配变体/生产修订不一致、来源过期、实例身份歧义；一致性矩阵 ✓/✗/?/—；6 组检查总清单；结论状态 PASS/REVIEW/BLOCKED/INCOMPLETE 并保留多状态；分级模板 personal/strict/smt/production；联合核对报告 Markdown/HTML/JSON；PCB 导出 CSV/XLSX 解析、CPL 解析复用、来源 sidecar 元数据）。
- 接口与页面：CLI 新增 `easybom consistency`（`--snapshot/--pcb/--cpl/--catalog/--meta/--profile/--variant/--revision/--json/--strict/-o`）；服务端新增 `POST /api/consistency`、`GET /api/consistency/latest`，health 返回 `consistency` 能力；审计台新增「多源工程一致性」面板（模板选择、快照/PCB/CPL/目录上传、复用参数核对、矩阵/总清单/问题表与下载）。
- 测试：新增 `tests/test_v063_consistency.py` 11 条；全量 pytest 333 passed；Playwright + mock EDA 页面实测 PASS（12/14 规则执行、0 问题）；页面脚本 `node --check` 通过。
- 遗留问题：v0.6.5 生产交付中心（打样前一键检查、交付 ZIP、package-check）待继续。
## 15. v0.6.4 打样前一键检查与交付状态（2026-12-16）

- 已完成：新增 `easybom/preflight.py`（汇总 BOM 审计、数量位号、采购参数、多源一致性、供应链与成本估算；PASS/REVIEW/BLOCKED/INCOMPLETE 多状态并存；5 种交付场景模板 personal/smt/strict/batch/offline；只读供应链报价估算参考成本，不编造价格；Markdown/HTML/JSON 报告）。
- 接口与页面：CLI 新增 `easybom preflight`（`--snapshot/--pcb/--cpl/--catalog/--meta/--supply/--profile/--boards/--json/--strict/-o`）；服务端新增 `POST /api/preflight`、`GET /api/preflight/latest` 与 health 能力；审计台顶部新增「打样前一键检查」面板（场景模板、状态卡、检查清单、阻塞/待确认列表、下载 JSON/Markdown）。
- 测试：新增 `tests/test_v064_preflight.py` 8 条；全量 pytest 341 passed；Playwright + mock EDA 实测 PASS（SMT 模板 3/3 必需检查完成）；页面脚本 `node --check` 通过。
- 遗留问题：v0.6.5 生产交付包（ZIP 目录、内部完整包 vs 对外生产包、package-check）待继续。
## 16. v0.6.5 生产交付中心与交付包校验（2026-12-16）

- 已完成：新增 `easybom/delivery.py`，基于 v0.6.4 打样前一键检查结果生成 `00_交付说明 / 01_BOM / 02_CPL / 03_参数目录 / 04_采购核对 / 05_报告 / 06_证据` 分目录 ZIP，附 `manifest.json` 与 `SHA256SUMS.txt`；综合审计报告为自包含可打印 HTML（浏览器打印可导出 PDF）。
- 交付边界：`production` 对外生产交付包仅含生产 BOM/CPL、必要检查状态与脱敏证据，不含内部参考价格明细、采购历史、内部审核记录与完整证据链；`internal` 内部工程完整包保留参考价格明细、内部审核记录与完整证据链，并提示请勿直接外发工厂。
- 校验与接口：`check_delivery_package` 校验 ZIP 路径安全/重复条目、manifest 文件列表与大小/SHA256、`SHA256SUMS.txt` 完整性、必需交付文件及对外生产包脱敏约束；CLI 新增 `easybom package`（`--mode production|internal`、`--profile`、`--strict`、`--json`、`-o`）与 `easybom package-check`（`--json`）；服务端新增 `POST /api/package`（返回 application/zip 下载，`mode` 非法返回 400），health 增加 `package` / `package_modes`；审计台打样前检查结果区新增「导出生产交付包」「导出内部完整包」按钮。
- 测试：新增 `tests/test_v065_delivery.py` 6 条通过；全量 pytest `347 passed`；`ui_v065_check.py` Playwright + mock EDA 实测 UI OK（生产包 19 个文件、内部包 21 个文件均通过 `package-check`，pageerrors []）；页面脚本 `node --check` 通过。
- 遗留问题：综合审计报告 PDF 依赖浏览器打印；企业批量模板的批准物料/变更记录字段待后续补充。
## 17. v0.6.6 遗留问题闭环：真实 PDF、文档交付目录与企业批量资料（2026-12-16）

- 已完成（PDF）：新增 `easybom/pdf_report.py`，基于 reportlab Platypus 生成真正的 `综合审计报告.pdf`（交付状态、检查总览、阻塞/待确认、BOM 审计、参数核对、多源一致性、供应链与成本估算、企业批量资料、免责声明与页码页脚），中文字体自动回退；对外生产包不输出参考价格明细。
- 已完成（交付目录）：交付 ZIP 按文档规范采用根目录 `EasyBOM_<工程>_<变体>/`，下设 `00_交付说明 / 01_BOM / 02_贴片装配 / 03_采购 / 04_审计报告 / 05_工程变更 / 06_证据` 及 `manifest.json`、`SHA256SUMS.txt`，`manifest` 升级到 schema 1.1；`05_工程变更` 支持显式变更记录、审计修复预览、变更摘要与基于 `--previous-bom` 的版本对比报告。
- 已完成（企业批量模板）：`batch` 模板补齐 `approved`（批准物料核对）、`change_record`（变更记录核对）、`waivers`（豁免记录核对，有效豁免按 findingId 剔除对应审计问题）与 `delivery`（交付完整性检查），必需检查由 6 项增至 10 项；`preflight` / `package` CLI 与服务端 API、Web 页面均支持传入批准清单、变更记录与上一版 BOM。
- 兼容性：`package-check` 同时校验新根目录布局（schema 1.1）并兼容旧 v0.6.5 扁平包（schema 1.0）。
- 测试：`tests/test_v065_delivery.py` 适配新布局，新增 `tests/test_v066_leftovers.py`；全量 pytest 与页面脚本检查见提交记录。
- 后续版本（规划文档）：v0.7.0 采购成本与 BOM 计价、v0.7.5 本地标准物料库、v0.8.0 ECO 变更单、v0.8.5 AI 证据链、v0.9.0 团队质量看板、v0.9.5 稳定性、v1.0.0 正式版。

- 遗留问题：真实嘉立创 EDA 工程快照与真实工厂回传交付格式仍建议在实机项目验收；规划文档 v0.7.0 起的采购成本/标准物料库/ECO 等属于后续版本，不在本版范围。