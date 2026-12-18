# EasyBOM v0.6.7 真实 EDA 最终验收报告

- 提交：`cd8cde401e2f02e2edbc3be4791d0b2fc3a582d6`（分支 `fix/v0.6.7-core-correctness`）
- 验收时间：2026-12-18
- EDA：嘉立创 EDA 专业版 **V4.1.128**（桌面版，Windows）
- 工程：`C:\Users\myy\Desktop\嘉立创\浇花_EasyBOM样例\浇花_EasyBOM样例.eprj3`
- 原始工程 SHA256：`34F2F5134F750E777B9AB1D43878EEA28BE6CA68DCE2E5657D2079DB5E27A247`（验收前后一致，未修改）

## 1. 验收方式与边界

| 通道 | 是否使用 | 说明 |
| --- | --- | --- |
| EDA CLI / JS 脚本（headless） | 是 | 打开副本、导出快照/BOM/CPL、移动 PCB 元件 |
| 本机 HTTP 服务（真实端口 8793） | 是 | 审计、快照同步、CPL 校验、参数核对、预检、打包 |
| 桌面 GUI 鼠标操作 | **否** | 本轮未做，界面范围见第 5 节 |

所有 EDA 写操作只发生在副本：`output/v067_final_review/project_base/`（F1 导出用）与 `output/v067_final_review/project_mod/`（F2 改动用）。原始工程只被复制，从未打开写入。

## 2. F1 导出与坐标核对：通过

导出内容（`f1_export_evidence.json`）：

| 项目 | 数值 |
| --- | --- |
| 会话 | `e9634228-b4b3-402f-87f2-b9adeb6a4c52`，打开耗时 4.6s |
| 图页 | 2 页 |
| 快照 | 2 块 Board / 26 原理图器件 / 26 PCB 器件 |
| BOM | 18 行，SHA256 `20A9CA25428AD036ED801463B1EC07F0F5629CCB582F354ACECB7B725F2E791C` |
| CPL（mm） | 26 行，SHA256 `2F62E1685CF9FC69D67B05109E69277B89FA884110636A6A411EB8F86D82C768` |
| CPL（mil） | 26 行，SHA256 `1588E908DB8A06351F7F7150B16B31E14499572336754E365EAFF320C0B33BA2` |

坐标核对（`f1_coordinate_compare.json` / `.md`）：

- 26 个位号全部匹配，mm 与 mil 两版换算后最大绝对差 **0.001mm**（阈值 0.02mm）；
- 快照坐标、层别、旋转角度与 CPL 逐项一致，`coordinateMismatch` / `snapshotMismatch` / `layerMismatch` 均为 0。

关键事实：**快照里的 PCB 坐标是 EDA 内部单位 mil**（例：BUZZER1 为 2390 / -2435），与 mm 版 CPL 比对必须先 ×0.0254。这一点已写入脚本注释，避免后续误判。

## 3. F2 工程改动后的失效链路：部分通过

### 3.1 真实改动

在副本里通过 `pcb_PrimitiveComponent.modify(primitiveId, {x, y, rotation, layer})` 把 **R1 沿 X 移动 79mil（+2.007mm）** 并 `save()`：

| 项目 | 改动前 | 改动后 |
| --- | --- | --- |
| 快照 R1 坐标（mil） | 2295, -1965 | 2374, -1965 |
| CPL R1 Mid X（mm） | 58.293 | 60.3 |
| 工程文件 SHA256 | `34F2F513…27A247` | `46FB0327…E4D55F` |

重新打开副本回读，R1 仍为 2374 mil，改动已落盘。BOM 导出 18 行 SHA **完全不变**（`20A9CA25…`），CPL 导出 SHA 由 `2F62E168…` 变为 `FEFB7488…`。

### 3.2 服务端链路（真实 HTTP，端口 8793）

| 步骤 | 结果 |
| --- | --- |
| 审计基准 BOM | 18 项、18 条问题，`auditId=A-A17260189C` |
| 同步基准快照 | `changed=false`、`baseline=true`、`stale=false` |
| 参数核对（真实目录） | `verificationId=VF-0001`，`/api/verification/latest` 可取回 |
| 基准预检 | `status=BLOCKED`（procurement 为 review：4 个核对问题、7 项未完成，因验收目录只覆盖 1 个料号） |
| 基准交付包 | 生成成功，`manifest.status=BLOCKED`，`cplValidation.ok=true`，`06_证据/verification.json` 含 `VF-0001` |
| **同步改动后快照** | **`changed=true`、`affectsBom=false`、`affectedDesignators=["R1"]`、`stale=true`** |
| 旧 CPL 再校验 | `ok=true`（**没有发现 R1 坐标已差 2.007mm**） |
| 新 CPL 校验 | `ok=true` |
| 改动后预检（旧 CPL） | `status=BLOCKED`，`projectStale` 未触发（`affectsBom=false`） |
| 改动后打包（旧 CPL） | **仍能生成包**，`manifest.cplValidation.ok=true` |
| 改动后打包（新 CPL） | 同样能生成包，`cplValidation.ok=true` |
| 重新审计后再打包 | `verificationId=VF-0002`，包正常生成 |
| 一致性检查（旧 CPL vs 新快照） | 无 findings（只比位号/层别，不比坐标） |

### 3.3 结论

- **做对的部分**：工程几何改动能被快照识别（`changed=true`，精确定位到 R1）；BOM 内容未变时 `affectsBom=false`，不误判 BOM 过期，这是正确行为。
- **暴露的缺口**：系统没有任何“CPL 坐标 ↔ 工程快照坐标”的一致性校验，旧 CPL 可以带着 2.007mm 的偏差通过 `cpl-check`、预检和打包，且 `cplValidation.ok=true`。这是本轮验收发现的真实问题，已列入《05_仍未解决问题》第 1 条，本轮未修（原因见该文档）。

### 3.4 EDA 桥接 API 记录（供后续复用）

- `pcb_PrimitiveComponent.modify(primitiveId, {x, y, rotation, layer})` 可直接改元件并 `pcb_Document.save()` 落盘，**不需要**命令组。
- `pcb_Document.beginCommandGroup(groupId)` 传自定义字符串可以创建，但 `commitCommandGroup(groupId)` 报 `[GROUP_NOT_FOUND] 命令组 … 不存在或属于其他文档`；`beginCommandGroup()` 无参报 `[INVALID_PARAM] groupId 必须是非空字符串`。命令组的正确用法尚未探明。
- `Object.keys(eda.<module>)` 恒为空，方法在原型上，须 `Object.getOwnPropertyNames(Object.getPrototypeOf(mod))`；原生方法 `toString()` 不可读。

## 4. F3 生产包脱敏：通过

构造唯一标记 `EASYF3-7Q9Z` 写入备注、虚构单价 `12.3456`，生成 production 与 internal 两个包：

| 包 | 命中标记 | 结论 |
| --- | --- | --- |
| production（24 个文件，含 1 个 PDF） | 0 命中（PDF 正文 6131 字符 + 元数据均无） | 通过 |
| internal | 有命中 | 探针有效 |

首次运行时 production 包的 `00_交付说明/检查状态.json` 与 `04_审计报告/BOM审计报告.html` 曾泄漏备注原文，已在本轮修复（`delivery.py` 增加备注类自由文本脱敏），修复后复测通过。

## 5. F4 GUI 全链路：未验收（明确范围）

本轮**没有**做桌面 GUI 的鼠标级操作，因此以下界面行为未取得自动化证据：

- EDA 内 EasyBOM 审计台四个区块的实际渲染与交互；
- 前端在“同步工程/重新核对/生成交付包”时携带的真实请求参数；
- 界面上的阻断提示文案与状态颜色是否与后端 `BLOCKED/REVIEW` 一致。

已由接口级验收覆盖的等价链路：审计 → 快照同步 → CPL 校验 → 参数核对 → 预检 → 打包，均使用真实导出物与真实 HTTP 服务。

历史情况：`omni_device_use` 操作桌面版 EDA 多次出现窗口绑定超时，本轮未再尝试。若评审要求 GUI 证据，建议按 `10_真实EDA人工验收清单.md` 手工执行，并同时抓取服务端日志（`easybom serve` 控制台输出）比对请求参数。

## 6. 复现步骤

```powershell
cd C:\Users\myy\Doubao\easybom

# F1：复制工程并导出（原始工程只读）
.\.venv\Scripts\python.exe output\v067_final_review\_f1_export_base.py

# F2：在副本中移动 R1 79mil（约 2.007mm）并保存
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, r'C:\Users\myy\Doubao\easybom'); from easybom import bridge; s=bridge.open_project(r'C:\Users\myy\Doubao\easybom\output\v067_final_review\project_mod\浇花_EasyBOM样例\浇花_EasyBOM样例.eprj3', headless=True); print(bridge.invoke_script(s['sessionId'], 'move_pcb_no_group.js', {'designator':'R1','dxMil':79,'dyMil':0})); bridge.close_session(s['sessionId'], destroy=True)"

# F2：导出改动后的快照/BOM/CPL，并比对
.\.venv\Scripts\python.exe output\v067_final_review\_f2_export_mod.py
.\.venv\Scripts\python.exe output\v067_final_review\_f2_compare.py

# F2：起真实服务跑端到端（8793 端口，不与用户 8787 冲突）
.\.venv\Scripts\python.exe output\v067_final_review\_f2_service_e2e.py

# F3：脱敏核查
.\.venv\Scripts\python.exe output\v067_final_review\_f3_redaction.py
```

## 7. 证据文件

| 文件 | 说明 |
| --- | --- |
| `f1_export_evidence.json` / `f1_export_stdout.txt` | F1 会话、SHA、行数 |
| `f1_coordinate_compare.json` / `.md` | 26 位号逐行对照 |
| `base_snapshot.json`、`base_bom.csv`、`base_cpl_mm.txt`、`base_cpl_mil.txt` | 基准导出物 |
| `mod_snapshot.json`、`mod_bom.csv`、`mod_cpl_mm.txt` | 改动后导出物 |
| `f2_change_compare.json` / `.md` | R1 +2.007mm 差异与 BOM 不变结论 |
| `f2_service_e2e.json` / `f2_server.log` | 端到端各步骤返回 |
| `f2_package_base.zip`、`f2_package_old_cpl.zip`、`f2_package_new_cpl.zip`、`f2_package_reaudit.zip` | 四个交付包 |
| `f3_redaction_result.json`、`f3_production_package.zip`、`f3_internal_package.zip` | 脱敏证据 |