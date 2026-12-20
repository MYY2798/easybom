# 真实页面 / GUI 最终发布验收报告（v0.6.7 RC1）

## 已完成：真实浏览器页面冒烟（Edge headless + 8798 新版服务）

- 脚本：`output/v067_release_prepare/09_review/ui_smoke_round6.py`，可复跑。
- 原始结果：`ui_smoke_result.json`：`ok=true, consoleErrors=[]`。
- 截图：`ui_01_initial.png`、`ui_02_pass.png`、`ui_03_failed_invalidated.png`、`ui_04_after_failed_preflight_blocked.png`。

逐项结果：

1. 页头显示 `EasyBOM v0.6.7 ● 本地服务已连接`；技术信息折叠存在。
2. 新手“第一次使用（5 步）”卡片可见。
3. 顶部摘要为真实字段：工程“UI冒烟板”、板卡 `1 块（主板）`、PCB 器件 2、原理图 2、实例 2；不再出现“— 块/实例”。
4. 合法 CPL 校验 `PASSED` 后预检 `PASS`，可导出正式生产包（截图显示预检 PASS）。
5. 上传非法 CPL：失败后 `S.cpl/S.preflight/S.consistency` 全为空，旧 PASS 失效，导出按钮禁用（`ui_03`），随后重新预检因缺 CPL 被阻断（`ui_04`）。
6. `node --check` 页面脚本语法通过。

## 已完成：嘉立创 EDA 桌面版 V4.1.128 真机验收（v0.6.7）

### 1. 新版 `.eext` 导入成功

- 通过 嘉立创 EDA V4.1.128 `高级 → 扩展管理器` 导入 `release/EasyBOM-v0.6.7-rc1/EasyBOM-v0.6.7.eext`。
- 扩展详情显示版本 `V0.6.7`、状态 `已启用`，UUID `8f3c1d6a72b94e0fa5d2c84b91e07a35`。

### 2. 新版服务与真机面板联动

- 本机启动新版服务 `127.0.0.1:8787`，`/api/health` 返回 `version=0.6.7, targetVersion=0.6.7, displayVersion=v0.6.7, buildType=rc1, gitCommit=7289c70d5451`。
- 关闭旧 8797 服务，扩展面板“恢复自动发现”后连接 8787。
- `高级 → EasyBOM → BOM 审计…` 打开面板，页头显示 `EasyBOM v0.6.7 ● 本地服务已连接`，出现新手 5 步卡片与“关于 / 技术信息”。

### 3. 真实工程读取 BOM 成功

- 在真实样例工程 `浇花_EasyBOM样例` 中先切到有器件的主原理图 `浇花.浇花`，点击「从当前工程读取 BOM」。
- 结果：**物料行 18 / Error 0 / Warning 9 / Info 9**；步骤条更新为 `✅ ① 导入 BOM → ✅ ② 同步当前工程`。
- 顶部摘要显示真实字段：工程 `/浇花_EasyBOM样例`、板卡 `2 块（浇花、Board1）`、实例 `26`、当前 CPL `未上传 CPL`、预检 `未预检`，不再出现“— 块/实例”。
- 说明：该样例工程另有一张空板 `Schematic1 / P1 / PCB15`；在空原理图页读取会得到 0 行，属该空页无器件，不代表扩展读取失败。

### 4. 真机验收中发现并修复的问题

- 现象：点击「从当前工程读取 BOM」后，EDA 弹出原生模态 `错误 元件不存在，上传失败！`，审计结果无法显示。
- 根因：`readFromEda` 在 `/api/audit` 请求发出后自动调用 `api.getComponentsOrderUrl()`；该方法会把元件上传到立创商城生成配单链接，工程中有找不到的器件时 EDA 内部直接弹窗并阻塞后续 `handle(resp)`。
- 修复（`easybom/server_page.py`，仅本地服务页面代码，`.eext` 无需重打包）：移除读取 BOM 后的自动 `getComponentsOrderUrl()` 调用；配单按钮本身已有通用立创商城回退地址。
- 验证：重启 8787 服务后重新打开面板再点「从当前工程读取 BOM」，无错误弹窗，18 行结果正常显示。
- 回归：`tests/test_v067_round6_release.py` 11 passed；全量 `pytest` **506 passed in 180.03s**。

> 结论：**v0.6.7 扩展导入、服务连接、真实 EDA 主原理图读取 BOM、页头/5 步/摘要均已在真机确认通过**。发布前需把 `server_page.py` 修复提交并重新打入 `EasyBOM-Python.whl` 及更新发行校验值。

## 已完成：最终合并与重新打包（2026-12-19）

- 已将 `fix/v0.6.7-core-correctness` 快进合并到 `master` 并推送 GitHub；合并后 master 提交 `00339db`（反馈渠道），最终打包提交 `afb5760`。
- 基于 master 源码重新构建 `easybom-0.6.7-py3-none-any.whl`（425,781 bytes，SHA256 `2b32488a54b2ffc8e04668862076b92373233ff3a2ab0cf4dc3a27a4b03866a0`），内含 `server_page.py` 反馈入口与读取 BOM 弹窗修复。
- 发现并修正旧发行文件名 `EasyBOM-Python.whl` 不是合法 wheel 文件名、`pip install` 会拒绝的问题；发行目录改为标准文件名 `easybom-0.6.7-py3-none-any.whl`，同步更新 README、快速安装指南、发布草稿与已知问题。
- 仓库外全新 venv 实测安装新 wheel 成功：`version=0.6.7`、`eda_snapshot_basis.json` 存在、`doctor` 全 PASS；仓库外启动 8799 服务后 `/api/health` 与页面反馈入口验证通过（页面含 `a124739760@foxmail.com` 与 GitHub Issues 链接）。
- 全量测试：`508 passed in 188.79s`；`release/EasyBOM-v0.6.7-rc1/SHA256SUMS.txt` 全部文件校验通过。

## 已完成：Windows 一键安装包 / 便携版构建与验收（2026-12-19）

- 新增 `tools/build_windows_package.py` 产物：`release/EasyBOM-Setup-v0.6.7-x64.exe`（95,545,246 bytes，SHA256 `969dad92f40b4d3584a03a6ded20ba43fdfd2dc2dec698ece2a8393547679a1b`）、`release/EasyBOM-Portable-v0.6.7-x64.zip`（85,586,523 bytes，SHA256 `082ffcc372c91673b996c3799d003eb5e66c99902cff0309baf14be9e6132c1a`）。
- 修复冻结包缺失 JSON 数据文件：`tools/easybom.spec` 将 `easybom/*.json` 加入 `DATAS`；新增 `tests/test_windows_package_manifest.py` 回归测试。
- 便携版验收：解压后 `_internal/easybom/eda_snapshot_basis.json` 存在；在独立端口 8793 启动 `EasyBOM-Server.exe` 成功；`/api/health` 返回 `version=0.6.7, display=v0.6.7, buildType=rc1`，页面含反馈邮箱 / GitHub Issues / `extOpen`。
- 安装包验收：静默安装到临时目录成功（`--silent --install-dir ... --no-launch`，exit 0）；内置 `EasyBOM-Server.exe` 在独立端口 8794 启动成功，health 0.6.7/rc1，页面反馈入口可见；`EasyBOM-Uninstall.exe --silent --keep-data` 卸载成功，临时目录删除清理。
- 安装器行为确认：默认安装到 `%LOCALAPPDATA%\Programs\EasyBOM`，无需管理员；不写系统级服务；包含开始菜单/桌面快捷方式、HKCU 卸载登记与随包 `easybom_v0.6.7.eext`。
- 全量自动化测试：`509 passed in 190.90s`（结果保存在 `output/v067_release_prepare/09_review/03_全量自动化测试原始结果.txt`）；`release/SHA256SUMS.txt` 4 项与 `release/EasyBOM-v0.6.7-rc1/SHA256SUMS.txt` 7 项全部校验 OK。
- 发行文档同步：README、QUICKSTART、CHANGELOG、`docs/快速安装.md`、发行指南与 Release 草稿均改为一键安装包优先，并说明无需配置 Python。
- 提交 `280c94c`（`release: add one-click Windows installer and portable bundle`）已提交到本地 master；GitHub 推送因本机网络连接被重置/超时暂未完成，后续需重试推送并上传 Release 资产。

## 已完成：正式 v0.6.7 首发录屏拍前环境准备（2026-12-19）

- 安装正式 Release 一键包 `release/EasyBOM-Setup-v0.6.7-x64.exe` 到默认用户目录 `%LOCALAPPDATA%\Programs\EasyBOM`（exit 0），内置 `extensions/easybom_v0.6.7.eext` 的 SHA256 为 `3f9d1cb5f5bf394f3fc70a6a18390354c8806ebbbe20cb70f6a8a2b1a0b397c6`，与 GitHub Release / 扩展广场上传包一致。
- 启动 `EasyBOM-Server.exe serve --no-open --port 8787`，`http://127.0.0.1:8787/api/health` 返回 `ok=true, version=0.6.7, targetVersion=0.6.7, displayVersion=v0.6.7, port=8787`（内部 `buildType=rc1`，不在视频画面中展示）。
- 在嘉立创 EDA 专业版 V4.1.128 的 `高级 → 扩展管理器 → 导入` 选择正式包 `release/easybom_v0.6.7.eext`，提示“扩展 EasyBOM · BOM 审计与下单前体检 v0.6.7 更新成功！”。
- 打开本地样例工程 `浇花_EasyBOM样例`（只读查看，未修改/保存工程），`高级 → EasyBOM → BOM 审计…` 弹出审计台，页头实测显示 `EasyBOM v0.6.7 ● 本地服务已连接`。
- 实测结论补充：不修改系统 2560×1600 显示模式；OBS 显示器采集源按 `0.75` 等比缩放至 1920×1200，顶部对齐（X=0、Y=0），使用 1920×1080 画布裁去底部约 10%（等比折算到原屏幕底部 160 px）。这样完整保留 EDA 顶部标题与 `文件/编辑/视图/.../高级(A)` 菜单栏，底部任务栏、底部状态行不入镜。早期 Y=-60 居中裁切方案会切掉 EDA 顶部菜单栏，已淘汰并留下弃用试录作为证据。
- OBS 配置：1920×1080 画布与输出、30 fps、x264 veryfast、CBR 16 Mbps、AAC 48 kHz 立体声、hybrid_mp4；文件前缀 `EasyBOM_%MM-%DD_%hh-%mm-%ss`，输出到 `output/v067_release_prepare/首发视频素材/原始录屏`。桌面音频与麦克风/辅助音频均已在 OBS 中静音。
- 试录验证：使用 OBS 自带 WebSocket（仅 127.0.0.1:4455）在 OBS 最小化时启动/停止录制，避免录到 OBS 本身；首次启动时出现的 Windows 防火墙外网提示已通过取消关闭。最终保留两份有效参考：`首发视频素材/设备测试/04_EDA最终取景_1920x1080_有效参考.mp4`（4.60 s，1920×1080，30 fps，H.264 High，AAC，音轨 mean/max −91.0 dB）与 `05_EasyBOM审计台最终取景_1920x1080_有效参考.mp4`（3.60 s，同规格，音轨 −91.0 dB）；另有 3 份练习/弃用试录一并归档在该目录，`原始录屏` 已清空等待正式拍摄。
- 演示数据已核对：`EasyBOM-Demo` 含合成 BOM（2 个 0603 贴片器件）、合成工程快照、旧 CPL（R1 ΔX=2.0066 mm）、新 CPL（2/2 匹配）、参数目录与错误示例 BOM；打开隔离 Chrome 配置 `%TEMP%\easybom_rec_chrome` 的 `http://127.0.0.1:8787/`，初始帧实测页头 `EasyBOM v0.6.7 ● 本地服务已连接`，16:9 成片取景可见且无桌面文件/通知；嘉立创 EDA 真实样例工程已打开到 PCB `浇花` 全板视图，准备按路线 B 拍“真实 EDA 入口 + 浏览器公开合成 Demo（画面标注合成演示数据）”。
- 桌面现状：桌面上仍保留用户个人文件，本轮未移动；正式录屏全程使用全屏/最大化应用窗口，且 OBS 最小化后用本机 WebSocket 控制起停，桌面图标不入镜。待用户确认后按推荐路线 B 开录；口播默认由后期 AI 按口播稿配音，因此 OBS 音轨保持静音、不需要麦克风。

## 已完成：路线 A 演示副本 DRC 修复与真机复验（2026-12-19）

- 用户选择路线 A 并以自己的第一块板 `51单片机核心板` 做演示；为保留原件，只在 `路线A_真实演示工程/51单片机核心板_演示副本` 上修复，桌面原工程未改（原 PCB SHA256 仍为 `0CC3EB4CB37C5AD3883054EF992DBACDCF42A5DB5B6D7B9935D6EC8318BE033F`）。修复前副本完整备份在 `路线A_真实演示工程/备份_修复前_51核心板演示副本/`，中间态（DRC 2 条）备份在 `路线A_真实演示工程/备份_修复中_DRC2_51核心板演示副本/pcb4.epcb2`。
- 首轮只读体检：EasyBOM `audit-project` 为 Error 0 / Warning 7 / Info 10，跨源一致性 PASS（40 器件：SMT 35 / THT 5）；但嘉立创 EDA 内置 DRC 为 `全部 (9)`（4 条泪滴连接性错误、4 条器件与禁止区域 e2454 重叠、1 条顶层铺铜到泪滴间距 8.4 mil < 10 mil）。
- 修复动作（均在演示副本 `pcb/pcb4.epcb2`）：① 备份原件后移除旧板遗留的 5 个问题泪滴（P2.5 的 e12566/e13194、RST 的 e11139/e11521/e5035）与 1 个覆盖 U2/C6/C7/U3 的禁止区域 e2454，并在 EDA 执行 `Shift+B` 重建铺铜、保存；② 复检剩余 2 条 P2.5 连接性错误，用 EDA 扩展 API `pcb_Net.getAllPrimitivesByNet('P2.5')` 与 `pcb_Document.getRatlines({net:'P2.5'})` 定位到悬空孤立泪滴 `e12567`（`refs:[]`、无走线相连，飞线 `rate12567e10e34` 指向 H1_11 焊盘），随后移除此孤立对象。注：`pcb_Drc.checkDetailed/check` 的返回值未反映该连接性错误（曾返回 0），最终以 **EDA 图形界面点击「检查DRC」** 的结果为准，避免误判。
- 最终真机复验：关闭会话后从磁盘重新打开副本；在 EDA 图形界面打开 `PCB4`，点击底部 DRC「检查DRC」等待完成，界面显示绿色提示 **“DRC检查完成，未发现问题”**，**检查项 126 项、检查用时 00:01、左侧 `全部 (0)`**，无泪滴/连接性/禁止区/间距错误。修复后副本 PCB SHA256 为 `97C743AA0A087C1AB22B92629CC6F93CA705F77117FC1EF0E9C19EEC5558B837`（1,665,166 bytes）；EDA `format validate --lenient true` 结果 `ok=true`、error=0（仅 5 条旧格式必填字段缺失警告 + 1 条跨文档引用 info）。

## 已完成：2026-12-19 真机人工复核留痕、重新预检 PASS 与正式生产包导出

- 在真实嘉立创 EDA 桌面版 V4.1.128 内使用 `51单片机核心板_演示副本` 完成最终流程：读取 BOM（16 行，Error 0 / Warning 7 / Info 10）→ 刷新工程快照（40 实例，基线未变化）→ 上传 `51核心板_CPL_v3_仅SMT.csv`（35 个唯一位号，35/35 匹配，0 不一致）。
- 第一次预检真实结果：`REVIEW`，7 个待人工确认事项（均 `purchase_key_missing`），必需检查 3/4，正式生产资格不可导出；界面明确提示必须修复/确认达到 PASS 才能导出正式生产包。
- 通过 GUI 逐条对 7 条 Warning 填豁免：批准人统一 `张三`，统一说明为“个人学习打样，器件按参数人工选型采购；当前暂无制造商料号/立创编号，采购前逐项核对封装、阻容值与极性，确认接受按参数选型并自行承担核对责任。”；每条均有独立 finding/时间/auditId 留痕。
- 重新预检真实结果：`PASS`，必需检查 4/4，`当前生产交付状态 PASS`、`预检 PASS`、`正式生产资格：可导出`；BOM 结构审计显示 `BOM 离线规则未发现问题（已豁免 7 项）`。
- 通过真实 GUI 点击导出生成本地文件 `C:\Users\myy\Downloads\51_production_v0.6.7.zip`：161,446 bytes，SHA256 `2515a4f447a91e3f1446db8118c8d3e11d4517cd047d19999321e4e92ada56c3`，ZIP 完整性检查通过。
- 导出包核验：`manifest.json` 为 `packageMode=production`、`status=PASS`、`toolVersion=0.6.7`、`counts={files:25,payloadFiles:23,bomRows:16,bomLines:16,checks:11,failedChecks:0,missingChecks:0}`；`检查状态.json` 为 `productionEligible=true`、`blockers=[]`、`checklistCounts={passed:5,failed:0,review:0,missing:0,skipped:6}`；`evidence.json` 含 7 条豁免，`approvedBy` 全为 `张三`、`waiverValid` 全为 true；2 页 `综合审计报告.pdf` 显示 `交付状态：通过（PASS）`、必需检查 4/4、阻塞 0、待确认 0。文本扫描未命中真实姓名。
- 已知外观小项：PDF 正文中 `↔` 字符在当前嵌入字体缺字形，渲染为方框；文本提取与所有状态/数字正常，不影响导出包 PASS、豁免有效性与 ZIP 完整性，后续版本可替换该渲染符号。
- 首发成片：`首发视频素材/最终重录_正式PASS/EasyBOM_v0.6.7_路线A_真实演示_成片.mp4`，87.65 秒，1920×1080 30 fps，含 AI 中文解说、字幕与真实数据片尾卡；SHA256 `99a46e249c0bd5cf0a8d4128c9ca6efa64fca3fca2f6e1079e463bd8f6bd6a99`。原始 OBS 文件含系统账户显示名与无关窗口，已裁剪重编码，不直接交付。