# EasyBOM v0.6.7 / 嘉立创 EDA 打样前检查与生产资料交付

这是 EasyBOM v0.6.7 正式版，把重点从“堆功能”转到“让用户看得懂、装得上、能体验”。

> 2026-12-20 修订重打包：补入人工豁免弹窗、快照 digest 幂等修复与 PDF 缺字回退；版本号仍为 v0.6.7。

## 本版重点

- **人工复核闭环**：页面内填写批准人与豁免说明并留痕，保存后旧预检失效，重新预检通过才可导出正式生产包。
- **拦住旧 CPL**：PCB 改版后忘记重导 CPL，直接报出位号、ΔX/ΔY 和容差，阻断正式生产包。
- **更保守的生产资格**：只有预检 `PASS` 才能导出正式生产资料；`REVIEW` 仅内部审计包；严格布尔审批与任务/装配范围冲突检测。
- **更真实的 SMT/插件分类**：优先用户显式装配方式，按封装特征识别 TO-92、HC-49、Res_1/4W、`*-TH_*` 等通孔器件；无法确认提示人工确认，不再按位号猜。
- **换 CPL 旧结果立即失效**：空文件/非法文件/解析失败清空旧活动 CPL 与旧 PASS，必须重新验证与预检。
- **界面更清楚**：顶部摘要显示工程/板卡/PCB 器件/原理图器件/实例/当前 CPL/坐标/预检/生产资格；新手 5 步指引；页头简洁版本状态。
- **支持格式扩展**：CPL 支持 CSV / XLSX / XLS / TXT / TSV。
- **全新环境安装验证**：wheel 内含坐标基准 JSON；在仓库外全新 venv 安装并跑通审计→快照→CPL→预检→正式包→package-check。
- **Windows 一键安装包**：内置 Python 运行时与本地服务；用户双击安装后从启动器打开审计台，无需自行配置 Python 环境。便携版解压即用。
- **扩展广场上架资料**：扩展包补齐 `README.md` / `CHANGELOG.md` / `LICENSE` 与 512×512 自定义图标，许可证统一为 MIT；v0.6.7 已提交嘉立创扩展广场审核，审核通过后可在 EDA 扩展管理器直接搜索安装与更新。
- **公开反馈渠道**：GitHub Issues 模板（推荐）与备用邮箱 `a124739760@foxmail.com`，同步写入 README、安装/常见问题文档与扩展“关于 / 技术信息”。

## 下载资产

- `EasyBOM-Setup-v0.6.7-x64.exe` — Windows 一键安装包（推荐；无需安装 Python）
- `EasyBOM-Portable-v0.6.7-x64.zip` — Windows 便携版（解压后运行 `EasyBOM.exe`）
- `EasyBOM-v0.6.7.eext` / `easybom_v0.6.7.eext` — 嘉立创 EDA 扩展（版本 0.6.7）
- `easybom-0.6.7-py3-none-any.whl` — Python 包（面向开发者/命令行用户，标准 wheel 文件名，可直接 `pip install`）
- `EasyBOM-Demo.zip` — 合成演示数据（明确标注，不是真实工程）
- `快速安装指南.md`、`QUICKSTART.md`、`CHANGELOG.md`、`已知问题.md`、`SHA256SUMS.txt`

> 主要验证环境：Windows 10/11 + 嘉立创 EDA 专业版 V4.1.128；wheel 方式另在 Python 3.12.10 验证。安装包当前未做付费代码签名，首次运行可能触发 Windows SmartScreen 提示。

## 验证摘要

- 自动化测试：517 passed（详见随附验收资料）
- Windows 一键安装包：静默安装、卸载、内置 `EasyBOM-Server.exe` 启动与 `doctor` 通过（安装包内置运行时，无需用户配置 Python）
- Windows 便携版：解压后启动 `EasyBOM-Server.exe`，`/api/health` 返回 0.6.7，审计台页面与反馈入口正常
- 真实嘉立创 EDA V4.1.128 扩展导入与读取 BOM：通过（工程读取无原生弹窗阻塞）
- 真实浏览器页面冒烟：通过（摘要字段、5 步指引、CPL PASS、非法 CPL 失效、缺 CPL 阻断）
- 全新 venv 仓库外安装：通过（生产包 `package-check`：ok=true、PASS、productionEligible=true、CPL 2/2）
- 真实工程 26 器件调查：全部为插件/通孔（不进入 SMT 生产 CPL）

## 已知限制

- 嘉立创 EDA 扩展广场的 v0.6.7 提交目前处于“审核中”；审核通过前请先用随安装包附带的 `easybom_v0.6.7.eext` 或发行资产里的 `EasyBOM-v0.6.7.eext` 在 EDA 扩展管理器导入。
- 其余限制详见 `已知问题.md`。EasyBOM 是工程资料辅助检查工具，不替代 DRC/LVS、工艺审核和工程师最终确认。

## 升级与反馈

- 普通用户升级：运行新版 `EasyBOM-Setup-v新版本-x64.exe` 覆盖安装，并更新 `.eext`；wheel 用户：`pip install -U` 新 wheel 后重启本地服务。
- 反馈：推荐到 GitHub Issues 按模板提交（<https://github.com/MYY2798/easybom/issues/new/choose>）；没有 GitHub 账号可发邮件到 `a124739760@foxmail.com`（主题建议 `【EasyBOM 反馈】+ 问题简述`）。请附脱敏输入；勿上传客户机密、采购价格、API Key 或完整个人信息。EasyBOM 不会自动上传工程文件或审计结果。