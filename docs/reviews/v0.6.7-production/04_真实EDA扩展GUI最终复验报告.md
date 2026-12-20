# 真实 EDA 扩展 GUI 最终复验报告（v0.6.7 第五轮）

## 1. 验收环境与证据口径

| 项目 | 值 |
| --- | --- |
| 操作系统/界面 | Windows 桌面，1920×1080；嘉立创 EDA 专业版 **V4.1.128**（`C:\Program Files\lceda-pro\lceda-pro.exe`） |
| 被测代码 | 分支 `fix/v0.6.7-core-correctness`，HEAD `4085e91f820c1f989d69dffd6d29ad1a50e35d0e` |
| 服务 | 隔离测试服务 `python -m easybom serve --port 8797 --no-open`，最终端口 8797（PID 230016）；未启动/修改 8787 |
| 扩展包 | `build/easybom_v0.6.6.eext`（6904 字节，SHA256 `7693275936232812014A91E55A3DDD9EBBF6A2A5BBFA1C36C4E4DE1066EFAB5E`），已在 EDA 扩展管理器导入更新 |
| 页面标识 | 真实扩展顶部显示 `EasyBOM v0.6.7-dev · 服务构建 v0.6.6-dev · 提交 4085e91f820c · 快照 schema 2.0 · 连接 127.0.0.1:8797 · 规则集 v1.3.0` |
| 工程 | 打开仓库内测试副本 `output\v067_final_review\project_mod\浇花_EasyBOM样例\浇花_EasyBOM样例.eprj3`；只读原工程 SHA256 复核仍为 `34F2F5134F750E777B9AB1D43878EEA28BE6CA68DCE2E5657D2079DB5E27A247` |
| 操作方式 | 助手通过桌面控制直接操作真实 EDA 主窗口与扩展浮窗（真实鼠标/AX 控件点击、系统“打开/另存为”对话框） |
| 证据目录 | `output\v067_round5\gui\`（截图 PNG、接口原始 JSON、ZIP 包、包检查 JSON、服务日志） |

> 诚实范围说明：
> 1. **路线 A/B/D** 的主要步骤是在真实嘉立创 EDA 桌面版扩展浮窗中完成的；
> 2. **干净 BOM 为控制变量**：路线 B 的 PASS 通道使用扩展页面“直接粘贴 BOM 文本”输入 `control_clean_bom.csv`（18 行、0 Error/0 Warning/12 Info），**不是**“从当前工程读取 BOM”。真实工程原始 BOM 仍是脏数据，整体保持 `REVIEW`（9 项待确认）并禁止正式导出；报告不把控制变量的 PASS 冒充真实脏 BOM 的 PASS；
> 3. **路线 C** 的历史缺失基准快照通过 `POST /api/project/snapshot` 注入当前 8797 会话，再在真实扩展界面上传新 CPL、查看坐标面板和导出状态；因扩展没有“导入历史快照为会话工程”的按钮，这一步不是纯鼠标完成，但界面结果与后端原始 HTTP 证据一致。
> 4. 旧 CPL 的完整原始预检/拒绝 JSON 是随后在同一 8797 服务、同一代码提交和恢复后的真实 EDA 快照上通过 HTTP 复跑并落盘的；真实 GUI 当时已经显示同样的拦截（见截图 GUI_02/02b/03 与内部 ZIP 证据）。

## 2. 路线 A：真实工程扩展 + 旧/新 CPL

### A1. 连接、读 BOM、同步真实快照

- 在扩展手动端口输入 `8797` 并连接成功；页面显示服务构建与提交信息（见上表）。
- 点击“从当前工程读取 BOM”：得到真实工程 BOM，18 行，0 Error / 9 Warning / 9 Info（后续“审计这段 BOM”展示的计数与此对应）。
- 点击“刷新工程快照”：真实 EDA 页面采集成功；页面显示“实例 26 个（原理图 26 / PCB 26）· 板 2”。接口证据 `api_project_instances_from_gui.json`（97,990 字节，`source=eda_page`，26 个位号，R1=`2374,-1965,180,Top`，板名 `浇花`）。截图：`GUI_01_真实工程快照读取.png`。
- 结论：**RC-02 通过**——真实 GUI 快照包含完整可信坐标基准（后续坐标校验显式显示单位 `mil` 与坐标/旋转约定）。

### A2. 旧 CPL（`base_cpl_smt24_mm.txt`）——检出 R1 偏差

- 在真实扩展生产文件面板选择旧 CPL，活动 CPL 显示 `base_cpl_smt24_mm.txt · d6b312be1b430f6a`（SHA256 前 16 位与文件哈希一致）。
- BOM↔CPL 位号/字段匹配 24；**PCB↔CPL 坐标 = `FAILED`**：已比对 24、匹配 23、不一致 1、容差 **0.05 mm**。
- 具体错误：`位号 R1 位置坐标不一致：工程快照 (2374, -1965) mil ≈ (60.2996, -49.9110) mm，CPL 第 10 行为 (58.293, -49.911) mm ≈ (58.2930, -49.9110) mm，ΔX=2.0066 mm、ΔY=0.0000 mm，超过位置容差 0.05 mm`。
- 页面明确提示“暂不能作为正式生产资料：SMT 贴片交付任务要求坐标一致性验证通过，但当前为 FAILED…cplSnapshotValidation=FAILED”。技术详情显示快照单位 `mil`、CPL 单位 `mm`，容差来源说明真实最大偏差 0.018 mm、0.05 mm 约 2.8 倍余量。
- 截图：`GUI_02_旧CPL坐标错误.png`、`GUI_02b_旧CPL坐标与单位基准详情.png`。原始 CPL 校验响应：`api_routeA_old_cpl_check.json`（`FAILED`, compared=24, matched=23, mismatched=1, `productionEligibility.eligible=false`）。
- 结论：**RC-03 通过**。

### A3. 旧 CPL 正式生产导出被拒绝

- 在真实 GUI 点击重新预检旧 CPL：预检 `BLOCKED`、`productionEligible=false`、`cplSnapshotValidation=FAILED`（24/23/1），“不可导出正式生产包”/导出按钮 disabled；截图 `GUI_03_旧CPL生产导出被拒绝.png`。
- 原始预检响应归档：`api_routeA_old_cpl_preflight_BLOCKED.json`（`status=BLOCKED`, `productionEligible=false`, 阻断原因包含 R1 ΔX=2.0066 mm、cplSnapshotValidation=FAILED、必需检查未通过）。
- 同一服务会话直接 `POST /api/package {"mode":"production","profile":"smt","useLatestVerify":true}`：**HTTP 400**，响应 529 字节，明确“CPL 与工程快照坐标一致性校验失败（cplSnapshotValidation=FAILED），旧坐标不能作为生产资料交付…”，不产生正式 ZIP。原始响应：`api_routeA_old_cpl_package_production_400.json`。
- 对照：`POST /api/package` + `mode=internal` 返回 **HTTP 200**，生成 `internal_oldcpl.zip`（206,753 字节）；`python -m easybom package-check --json` 结果 `package_check_internal_oldcpl.json`：`ok=true`、`packageMode=internal`、`status=BLOCKED`、`productionEligible=false`、`cplSnapshotValidation=FAILED`（24/23/1）。内部审计资料允许导出，但不能作为正式生产资料。
- 结论：**RC-05 通过**。

### A4. 新 CPL（`mod_cpl_smt24_mm.txt`）——24/24 通过

- 在真实扩展“选择坐标文件”上传新 CPL：活动 CPL `mod_cpl_smt24_mm.txt · 004a840e0a79a570`（SHA256 前 16 位一致）；BOM↔CPL 匹配 24/24；**PCB↔CPL 坐标 = `PASSED`**：已比对 24、匹配 24、不一致 0、容差 0.05 mm；上一活动 CPL 的旧结果/旧预检已自动清空。
- 截图：`GUI_04_新CPL坐标匹配24个.png`。
- 在真实原始（脏）BOM + 新 CPL 下重新点击“重新预检”：结果 **`REVIEW`**、`productionEligible=false`、整体待确认 9 项来自真实 BOM 脏数据；但独立坐标校验 `passed`（24/24，0 不一致）。界面不可正式导出；原始响应 `api_preflight_new_cpl_REVIEW.json`；截图 `GUI_05_新CPL坐标通过但整体REVIEW.png`。
- 结论：**RC-04 通过**；同时验证“坐标通过不等于整体放行”，真实脏 BOM 的工程性问题仍被正确阻断。

## 3. 路线 B：完整合法生产通道（控制变量输入）

为验证软件本身具备合法完整生产 PASS 通道，使用控制变量（全部为本地测试夹具，不修改真实原工程）：

| 变量 | 输入 | SHA256 | 说明 |
| --- | --- | --- | --- |
| 工程快照 | 真实 EDA 页面“刷新工程快照”采集 | — | 26 实例、2 板、`source=eda_page`，R1=(2374,-1965)mil |
| BOM | `output\v067_production\manual_gui\test_files\control_clean_bom.csv` | `f1f6c1baec13cbfb0a6b6bfc73c9f772d9948786ae9c3036f6d4ecb614f68a74` | 通过扩展页面“直接粘贴 BOM 文本”输入；18 行、0 Error/0 Warning/12 Info |
| 参数目录 | `control_catalog.json` | `b1b53bc0672a69f70543f4f670f1b0221ffb15af2695d0d32edbae00aacc0c4` | 通过真实扩展“选择参数目录”上传 |
| 要求参数 JSON | `params_c1_c2_100nF.json` | `27e651cb1cab51682e326fd3771d5da10e14c271d399198f7323b6174c3892f9` | `{"C1":{"capacitance":"100nF"},"C2":{"capacitance":"100nF"}}`；因控制 BOM 的 C1/C2 写法为 `100nF(104)0.1uF ±20% 50v`，仅选 catalog 会出现信息不足 Info1，补明确要求后 7/7 全部核对 |
| CPL | `mod_cpl_smt24_mm.txt` | `004a840e0a79a57002f027e9c268407906b4f7efe931d1ad60171a6b0d116de4` | 与真实工程快照 R1=(60.3,-49.911)mm、Rotation=180、Top 一致 |

真实 GUI 操作与结果：

1. 粘贴控制 BOM → “审计这段 BOM”：`POST /api/audit` 200，18 行、0 Error / 0 Warning / 12 Info。
2. 刷新工程快照（真实 EDA 页面）→ 仍为 26 实例/2 板；选择新 CPL → 坐标 `PASSED` 24/24。
3. 上传参数目录 + 要求参数 JSON 后点击“开始参数核对”：`未发现不符`，BOM 18 行、被动 7、已核对 7、一致 7、不符 0、信息不足 0、Error 0 / Warning 0 / Info 0，完成率/符合率 100%（29/29），结果编号 **VF-0002**。
4. 点击“开始多源一致性检查”：**PASS**，Error 0 / Warning 0 / Info 0，当前配置范围内必需检查已完成并满足策略。
5. 点击“开始打样前检查”：`GET /api/preflight/latest` → **status=PASS、productionEligible=true、cplStatus=PASSED、matched=24、mismatched=0、verificationId=VF-0002、task=smt_assembly、profile=smt**；界面“已完成必需检查 4/4”“可导出正式生产包”“正式生产资格：可导出”。原始响应：`api_preflight_control_PASS_VF0002.json` / `api_preflight_after_routeD_PASS.json`；截图 `GUI_06_完整合法输入_预检PASS_可导出.png`。
6. 点击真实扩展“导出生产交付包”：按钮先显示“生成中…”，约 20–30 秒后弹出 Windows 标准“另存为”对话框（ZIP，文件名默认 `EasyBOM_production_v0.6.6`）；助手通过桌面控制在对话框输入仓库证据路径并保存为 `output\v067_round5\gui\gui_production_package.zip`。保存后截图 `GUI_07a_导出后页面_PASS与可导出.png`（导出完成后页面仍为 PASS/可导出，视觉与 GUI_06 一致；未单独截到保存对话框窗口，实际落盘文件与包检查 JSON 为核心证据）。
7. 落盘包核验：`gui_production_package.zip` 大小 **166,644 字节**，SHA256 `DAC6A9A1483A53420EF4B860E6BA258B0D2048961D5D31C62F8A5EF0606FCC66`；包含 25 个条目（含 `00_交付说明`、`01_BOM`、`02_贴片装配/CPL.csv`、`03_采购`、`04_审计报告`、`05_工程变更`、`06_证据/evidence.json`、`verification.json`、`manifest.json`、`SHA256SUMS.txt`）。
8. 独立包检查：`python -m easybom package-check --json output\v067_round5\gui\gui_production_package.zip` 输出 `package_check_gui_production.json`：`ok=true`、`packageMode=production`、`schemaVersion=1.1`、`layout=doc-v0.6.5`、`rootFolder=EasyBOM_浇花_EasyBOM样例_STANDARD`、`status=PASS`、`fileCount=25`、`checkedFiles=23`、`integrityOk=true`、`productionEligible=true`、`productionBlockers=[]`、`errors=[]`、`warnings=[]`、`cplSnapshotValidation=PASSED (checked=true, compared=24, matched=24, mismatched=0, unverifiedCount=0)`。
9. 包内与实际验证数据核对：`manifest.json` 记录 `packageMode=production`、`profile=smt`、`deliveryTask=smt_assembly`、`status=PASS`、`productionEligible=true`、`generatedAt=2026-12-19 14:26:02`、`toolVersion=0.6.6`；`manifest.cplSha256=f373111055bbbbb862cb433cb6ebfbb9d1c60ed8d425736557677ca314922047` 与实际包内 `02_贴片装配/CPL.csv` 文件哈希一致；包内 CPL 的 `R1` 为 `Mid X=60.3 mm, Mid Y=-49.911 mm, Layer=T, Rotation=180`（即新 CPL 数据），包内 `verification.json` 的 `verificationId=VF-0002`，18 行中被动 7 项已核对、7 项一致、29/29 检查通过。
- 结论：**RC-09 通过**（合法完整真实扩展生产通道）、**RC-10 通过**（最终 ZIP 实际 CPL 与已验证数据一致，包检查再次解析 24/24）、**RC-11 通过**（独立包检查 PASS 且生产资格 true）。

## 4. 路线 C：缺失坐标基准历史快照（负向）

夹具构造：在本地 `output\v067_production\manual_gui\test_files\missing_basis_snapshot.json`（60,549 字节）中删除主板的 `pcb.unit` 与 `pcb.coordinate`，保留其余 26 个器件与坐标数值，不补猜单位。将其通过 `POST /api/project/snapshot` 注入当前 8797 会话（`source=eda_page`，`cplInvalidated=true`），再在真实扩展“选择坐标文件”上传新 CPL。

- **界面（真实扩展浮窗）**：PCB↔CPL 坐标显示橙色“**坐标尚未完成验证**”；说明“已执行比较：否（compared=0，matched=0）· 工程快照未声明/未完整声明 PCB 坐标基准，无法确认单位与坐标/旋转语义（浇花（缺 unit/system/frame/origin/yAxis/rotationUnit/rotationDirection/rotationConvention/layerConvention））；不按坐标数值猜测单位，坐标一致性未验证（UNVERIFIED）。”以及“暂不能作为正式生产资料：SMT 贴片交付任务要求坐标一致性验证通过，但当前为 UNVERIFIED（未完成验证）……”。截图：`GUI_11_缺失基准快照_UNVERIFIED.png`。原始 CPL 校验：`api_routeC_cpl_check_missing_basis.json`（`cplSnapshotValidation.status=UNVERIFIED`, `checked=false`, `compared=0`, `matched=0`, `mismatched=0`, `productionEligible.eligible=false`）。
- **真实服务预检**：`POST /api/preflight` 200 返回 `status=BLOCKED`、`productionEligible=false`、`cplSnapshotValidation.status=UNVERIFIED`（checked=false, compared=0, matched=0, mismatched=0）、阻断原因含“必需检查未通过或缺失：CPL ↔ 工程快照坐标校验”和“SMT 贴片交付任务要求坐标一致性验证通过，但当前为 UNVERIFIED…”。原始响应：`api_routeC_preflight_missing_basis.json`。
- **正式生产包**：`POST /api/package {"mode":"production","profile":"smt","useLatestVerify":true}` → **HTTP 400**（响应 665 字节，拒绝原因包含 `BLOCKED` 与 `UNVERIFIED`；未生成包）。原始响应：`api_routeC_package_production_http_error.json`。
- **内部审计包**：`mode=internal` → **HTTP 200**，生成 `routeC_missing_basis_internal.zip`（213,333 字节）；独立检查 `package_check_routeC_internal.json`：`ok=true`（ZIP 完整）、`packageMode=internal`、`status=BLOCKED`、`productionEligible=false`、`productionBlockers=[]`、`cplSnapshotValidation.status=UNVERIFIED`（checked=false, compared=0, matched=0, mismatched=0）、`errors=[]`。内部审计资料可导出，但检查器明确其不具备正式生产资格。
- **过程补充**：若在真实页面“工程快照 JSON”附件框临时选中缺失基准文件但尚未重新绑定会话，预检会额外报“缺少 CPL 坐标/多源一致性 missing”，界面为 `INCOMPLETE` 且 `不可导出正式生产包`（截图 `GUI_11a_缺失基准快照预检阻断_INCOMPLETE.png` 与响应 `api_preflight_missing_basis_before_rebind.json`）。这验证了换快照会使旧 CPL 绑定失效，但不是路线 C 的最终 `UNVERIFIED` 判定；最终 `UNVERIFIED` 证据以上述注入后重新上传/校验为准。
- **恢复正确快照**：点击真实扩展“刷新工程快照”后，`/api/latest` 的 `snapshotDigest=3cfe56e036b766d7`、`snapshotSource=eda_page`、`projectName=/浇花_EasyBOM样例`（`api_latest_after_restore_gui_snapshot.json`）；重新上传新 CPL 并预检恢复 `PASS`、`productionEligible=true`、`cplSnapshotValidation=PASSED` 24/24（`api_preflight_final_restored_PASS.json`）。
- 结论：**RC-06 通过**（必需坐标检查 UNVERIFIED 时正式生产导出被拒绝），以及“重新同步后恢复”成立。

## 5. 路线 D：CPL 切换与通过状态失效

起点：路线 B 的 PASS 状态（控制 BOM、新 CPL、VF-0002、`productionEligible=true`）。均在真实扩展界面操作：

1. 点击“选择坐标文件”→ 选择旧 `base_cpl_smt24_mm.txt`。结果：活动 CPL 变为 `base_cpl_smt24_mm.txt`，坐标面板变为 `FAILED`（已比对24·匹配23·不一致1·容差0.05mm），顶部生产摘要立即变为 `未预检`、`正式生产资格：未判断`，`sumPkgProd` 导出按钮 disabled。截图：`GUI_08_已通过后切回旧CPL_通过失效_FAILED.png`、`GUI_08b_切换CPL后预检失效与导出禁用.png`；服务日志显示 `GET /api/preflight/latest` 返回空（旧 PASS 已被清空）。
2. 点击“选择坐标文件”→ 切回新 `mod_cpl_smt24_mm.txt`。结果：坐标面板恢复 `PASSED`（24/24），但旧预检仍为 `未预检`、导出仍 disabled。截图：`GUI_09_切回新CPL_重新验证PASSED.png`。
3. 点击顶部“重新预检”（或“开始打样前检查”）：约 20–30 秒后结果恢复 `PASS`、必需检查 4/4、`productionEligible=true`、`cplSnapshotValidation=PASSED`（matched=24, mismatched=0）、`verificationId=VF-0002`；导出按钮重新可用。截图：`GUI_10_切回新CPL重新预检_PASS.png`；原始响应：`api_preflight_after_routeD_PASS.json`。
- 结论：**RC-07 通过**（CPL 更换后原通过状态正确失效，必须重新预检后才能恢复导出）。
- 范围说明：本次真实 GUI 路线 D 覆盖“CPL 连续切换”；“修改 PCB 几何后旧 CPL/旧通过状态失效”由自动化测试 T06/T07 覆盖，未在真实 GUI 上直接改动 PCB 几何（避免破坏演示工程副本）。

## 6. RC-01 ~ RC-12 对照表

| 编号 | 验收条件 | 结果 | 证据 |
| --- | --- | --- | --- |
| RC-01 | 全量自动化测试通过 | ✅ | `03_全量及专项测试原始结果.txt`：495 passed |
| RC-02 | 真实 GUI 快照包含完整可信坐标基准 | ✅ | 路线 A1；`api_project_instances_from_gui.json`、`GUI_01`；坐标校验显式显示 `mil` 与坐标约定 |
| RC-03 | 真实 GUI 旧 CPL 检出 R1 偏差 | ✅ | 路线 A2；`GUI_02`、`GUI_02b`、`api_routeA_old_cpl_check.json`（ΔX=2.0066 mm > 0.05 mm） |
| RC-04 | 真实 GUI 新 CPL 匹配 24/24 | ✅ | 路线 A4；`GUI_04`；新 CPL 坐标 `PASSED` 24/24 |
| RC-05 | 旧 CPL 正式生产导出被拒绝 | ✅ | 路线 A3；`GUI_03`；HTTP 400（`api_routeA_old_cpl_package_production_400.json`）；内部包 `package_check_internal_oldcpl.json` 不具备生产资格 |
| RC-06 | 必需坐标检查 UNVERIFIED 时生产导出被拒绝 | ✅ | 路线 C；`GUI_11`、`api_routeC_preflight_missing_basis.json`（BLOCKED/UNVERIFIED）、生产包 HTTP 400、`package_check_routeC_internal.json` |
| RC-07 | CPL 更换后原通过状态正确失效 | ✅ | 路线 D；`GUI_08`、`GUI_08b`、`GUI_09`、`GUI_10`、`api_preflight_after_routeD_PASS.json` |
| RC-08 | 八项真实参数差异原因已经明确 | ✅ | `05_八项原理图与BOM参数差异调查.md`：FIELD_MAPPING_ERROR 6 + INSUFFICIENT_DATA 2，REAL_MISMATCH 0 |
| RC-09 | 存在完整合法的真实扩展生产通过流程 | ✅ | 路线 B；控制变量说明见 §3；`GUI_06`、`api_preflight_control_PASS_VF0002.json` |
| RC-10 | 最终 ZIP 内实际 CPL 与已验证数据一致 | ✅ | §3 第 7–9 步；包内 `CPL.csv` R1=60.3,-49.911,180；`manifest.cplSha256` 与包内 CPL 哈希一致；`package_check_gui_production.json` 24/24 |
| RC-11 | 生产包独立检查通过 | ✅ | `package_check_gui_production.json`：`ok=true`、`status=PASS`、`productionEligible=true`、`errors=[]` |
| RC-12 | 原始工程与用户日常服务未被测试破坏 | ✅（附现状说明） | 原始工程 SHA256 `34F2…A247` 未变；本轮全程使用 8797 隔离服务未修改 8787；检查时 8787 无监听（非本轮启动/停止，详见 06 风险 4），日常 8787 若要演示需另行启动确认 |

## 7. 截图与证据文件索引

| 文件 | 说明 |
| --- | --- |
| `output\v067_round5\gui\GUI_01_真实工程快照读取.png` | 真实工程扩展读取与刷新快照成功 |
| `GUI_02_旧CPL坐标错误.png` | 旧 CPL 导致 PCB↔CPL `FAILED`（R1 ΔX=2.0066 mm） |
| `GUI_02b_旧CPL坐标与单位基准详情.png` | 展开技术详情：mil/mm、0.05 mm 容差与偏差 |
| `GUI_03_旧CPL生产导出被拒绝.png` | 旧 CPL 预检阻断/不可正式导出 |
| `GUI_04_新CPL坐标匹配24个.png` | 新 CPL `PASSED` 24/24 |
| `GUI_05_新CPL坐标通过但整体REVIEW.png` | 真实脏 BOM + 新 CPL 整体 REVIEW，坐标独立 passed |
| `GUI_06_完整合法输入_预检PASS_可导出.png` | 控制变量合法输入预检 PASS、4/4、可导出 |
| `GUI_07a_导出后页面_PASS与可导出.png` | 点击导出生产交付包并保存至磁盘后的页面状态（页面仍为 PASS/可导出） |
| `GUI_08_已通过后切回旧CPL_通过失效_FAILED.png` | 从 PASS 切旧 CPL 后坐标 FAILED |
| `GUI_08b_切换CPL后预检失效与导出禁用.png` | 切换后顶部显示未预检、正式生产资格未判断、导出 disabled |
| `GUI_09_切回新CPL_重新验证PASSED.png` | 切回新 CPL 坐标 PASSED（预检仍需重跑） |
| `GUI_10_切回新CPL重新预检_PASS.png` | 重新预检后恢复 PASS/4/4/可导出 |
| `GUI_11_缺失基准快照_UNVERIFIED.png` | 缺失基准快照界面 `UNVERIFIED` 及原因/阻断提示 |
| `GUI_11a_缺失基准快照预检阻断_INCOMPLETE.png` | 缺失基准快照未重绑 CPL 时的 INCOMPLETE 阻断中间状态 |
| `gui_production_package.zip` | 真实 GUI 导出落盘的正式生产交付包（166,644 bytes） |
| `package_check_gui_production.json` | 上述生产包的独立检查结果（PASS，可投产） |
| `internal_oldcpl.zip`、`package_check_internal_oldcpl.json` | 旧 CPL 内部审计包及检查结果（ZIP 完整但 BLOCKED，不可投产） |
| `routeC_missing_basis_internal.zip`、`package_check_routeC_internal.json` | 缺失基准内部包及检查结果（UNVERIFIED，不可投产） |
| `api_routeA_old_cpl_check.json`、`api_routeA_old_cpl_preflight_BLOCKED.json`、`api_routeA_old_cpl_package_production_400.json` | 旧 CPL 完整接口证据 |
| `api_preflight_control_PASS_VF0002.json`、`api_preflight_after_routeD_PASS.json`、`api_routeA_restore_new_cpl_preflight_PASS.json`、`api_preflight_final_restored_PASS.json` | 合法 PASS 通道与恢复后的原始响应（VF-0002，24/24） |
| `api_routeC_cpl_check_missing_basis.json`、`api_routeC_preflight_missing_basis.json`、`api_routeC_package_production_http_error.json` | 缺失基准 `UNVERIFIED` 全链路接口证据 |
| `health_8797_final.json`、`server_8797.out.log`、`server_8797.err.log` | 隔离服务健康、端口版本、访问日志（err 为空） |

## 8. 未覆盖/边界与结论

- 真实 GUI 路线 A/B/C/D 的坐标阻断、通过、失效、恢复和正式包导出均已复核；**没有改真实原工程**，所有可写证据落在 `output\v067_round5\gui\` 与本目录评审文档中。
- 未在真实 GUI 中直接修改 PCB 几何触发“换 PCB 后旧通过失效”（由自动化 T06/T07 覆盖）；未在真实 GUI 中验证“错误历史生产包”导入，由 `package-check` 自动化测试与两个内部包样本覆盖。
- 已知展示层小缺陷 `PCB：— 块/实例` 仍在截图顶部出现（GUI_06/GUI_10）；它属于 P2-02 展示字段映射问题，不作为本轮坐标/生产阻断验收失败项，详见 06 文档。