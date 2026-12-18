# EasyBOM v0.6.7 第四轮专项 · 真实 EDA 坐标一致性验收

- 验收代码提交：`274ec7d930d42fdad181574a3c8529cd6405d558`（分支 `fix/v0.6.7-core-correctness`）
- 验收方式：**真实嘉立创 EDA 专业版 V4.1.128 的工程副本 + 真实导出文件 + 本地 HTTP 服务**；通过 `easybom.bridge` 的 CLI/API 无界面会话调用 EDA 导出脚本与受控写入脚本。**不是桌面 GUI 鼠标点击验收**；GUI 界面范围见 `05_剩余风险及版本建议.md` 与人工清单
- 原始工程（只读，未修改）：`C:\Users\myy\Desktop\嘉立创\浇花_EasyBOM样例\浇花_EasyBOM样例.eprj3`
  - 验收前后 SHA256：`34F2F5134F750E777B9AB1D43878EEA28BE6CA68DCE2E5657D2079DB5E27A247`（一致）
- 独立端口：阶段 1 使用 `8794`，阶段 2 使用 `8795`；均用后终止，未触碰用户 `8787` 服务
- 验收原始结果：`output/v067_production/task06_e2e_result.json`；重跑控制台：`output/v067_production/task06_e2e_rerun.txt`；变体导出证据：`output/v067_production/task06_variant_export.json`

## 一、真实样本与副本

| 副本 | 用途 | 工程文件 SHA256 |
| --- | --- | --- |
| `project_base` | 原始基准（R1 2295 mil） | `34F2F5134F750E777B9AB1D43878EEA28BE6CA68DCE2E5657D2079DB5E27A247` |
| `project_mod` | R1 移动 +79 mil 到 2374 mil（2.0066 mm） | `46FB03278BAD9C9BE9442F8CFF867AD20F988CB8FEDA3EF657C69DC06DE4D55F` |
| `project_rot` | 仅 R1 旋转 180°→270°（EDA 重开读回 -90°，mod360 等价 270°） | `812221F7372F02ED91AD499F3575CDF38B5FCF5A82CB412D5DDC70055AE88DB0` |
| `project_layer` | 仅 R1 层别 Top(1)→Bottom(2) | `B9FFF272C1C9CB98AC140B8BE97EC7675C6F586D6AF9F354971028E3FE344E2C` |

本轮用更新后的 `tools/export_project_snapshot.js` 重新从真实 EDA 副本导出快照，快照内已包含：

- `pcb.unit = "mil"` 与统一单位来源 `lceda-pro-v4.1.128-measured`
- `pcb.coordinate = {system:"cartesian-2d", frame:"board-absolute", origin:"board-origin", yAxis:"up", rotationUnit:"deg", rotationDirection:"ccw", rotationConvention:"mod360", layerConvention:"top-bottom", unit:"mil", ...}`
- 每块板 26 个 PCB 器件（浇花板 26 + Board1 0）；R1：(2295,-1965,180,Top) 基准 / (2374,-1965,180,Top) 修改 / (-90,Top) 旋转 / (180,Bottom) 层别

快照与真实 CPL 文件指纹（本次验收使用）：

| 文件 | SHA256 |
| --- | --- |
| `output/v067_final_review/base_snapshot.json` | `A01EEB36346DBBCA9263E3F51CD09CE8CA0571D11E1AC28322D3825AEB9BABB7` |
| `output/v067_final_review/mod_snapshot.json` | `451055E4CEA16380FB2D6EC5E90BFCC9BE81A800192167F92DF1D73720D5AEF7` |
| `output/v067_production/rot_snapshot.json` | `69909E73DE65F5FB1C1F6C45C3B9BEB6919B11659E5C9EC08E84ECEBC9BF25AB` |
| `output/v067_production/layer_snapshot.json` | `B0529A7A0BC0FA407A0283ED91F5B9A62F5FE17021FB1D27AE985DCE3B8FCD79` |
| `base_cpl_mm.txt`（真实 26 行） | `9AE60D2B00B86D930402ED04A093C711AC646862EB92C3B37EA64BFE72579DE0` |
| `base_cpl_mil.txt`（真实 26 行） | `E65AE7D48923921BA21912291D701C539D279E044C0F1C5FA49CB58852C6E7F5` |
| `mod_cpl_mm.txt`（真实 26 行） | `451B6248EF26B407B693FEBF3C272E24878E6EDB90E643790A6B1BD8C918A012` |

## 二、A–G 坐标一致性验收（真实快照 + 真实 CPL）

服务端流程：`POST /api/audit-file` 载入控制变量 BOM → `POST /api/project/snapshot` 同步对应真实快照 → `POST /api/cpl-check` 上传真实 CPL 文本 → `POST /api/consistency` 显式传入同一快照与 CPL 复核。每个场景均同时检查 `cplSnapshotValidation` 与一致性结果。

| 场景 | 期望 | `/api/cpl-check` / 一致性实际结果 | 关键证据 |
| --- | --- | --- | --- |
| A 原始快照 + 原始 CPL（mm） | 通过 | `PASSED`，checked=true，matched 24，mismatched 0；一致性 `REVIEW`（1 项，来自真实 26 行 CPL 含插件手焊 U1/U6 的 `assembly_qty_mismatch` Warning，非坐标问题） | 位置容差 0.05 mm；F1 实测最大偏差 0.018 mm |
| B 修改后快照 + 旧原始 CPL（mm） | 指出 R1 约 2.007 mm 并阻断 | `FAILED`，matched 23，mismatched 1，`code=position_mismatch`：工程快照 `(2374,-1965) mil ≈ (60.2996,-49.9110) mm`，CPL 第 21 行 `(58.293,-49.911) mm`，**ΔX=2.0066 mm、ΔY=0.0000 mm**，超过 0.05 mm；一致性 `BLOCKED`（存在 1 个阻塞问题） | 独立坐标阻断原因；旧 CPL 生产打包 HTTP 400 拒绝：`CPL 与工程快照坐标一致性校验失败（cplSnapshotValidation=FAILED），旧坐标不能作为生产资料交付…` |
| C 修改后快照 + 新修改 CPL（mm） | 坐标错误解除 | `PASSED`，matched 24，mismatched 0；一致性 `REVIEW`（同上插件手焊 Warning）；控制变量 SMT 24 行 CPL 下预检 `PASS` 并成功打包 | 见第三节生产闸门 |
| D 单独旋转元件 | 检出旋转差异 | `FAILED`，matched 23，mismatched 1，`code=rotation_mismatch`：工程快照为 `-90°`（≡270°），CPL 第 21 行为 `180°`，按 mod 360 相差 90.0000°，超过 0.01°；一致性 `BLOCKED`（1 项） | 副本经安全写入工具仅修改 R1 旋转并验证落盘后导出 |
| E 单独改变 Top/Bottom | 检出层别差异 | `FAILED`，matched 23，mismatched 1，`code=layer_mismatch`：工程快照 Bottom，CPL 第 21 行 Top；一致性 `BLOCKED`（1 项） | 副本经安全写入工具仅修改 R1 层别并验证落盘后导出 |
| F 不同单位同物理位置 | 通过 | `base_snapshot(mil)` vs `base_cpl_mm(mm)`（A）与 `base_cpl_mil(mil)`（F）均 `PASSED`，matched 24/mismatched 0；mm/mil 两种真实导出最大互差约 0.001 mm（沿用 F1 实测） | 单位换算 mm/mil/in 正确，未按数值大小猜单位 |
| G 缺失坐标基准 | 不得通过 | `UNVERIFIED`，checked=false，matched 0/mismatched 0；issues 含 `code=snapshot_basis_unverified`，指明浇花板缺 `unit/system/frame/origin/yAxis/rotationUnit/rotationDirection/rotationConvention/layerConvention`；一致性 `REVIEW`，不按数值猜单位 | 仅移除测试夹具中 `unit`/`coordinate` 字段，未伪造单位 |

> 说明：A/C/F 的 `cplSnapshotValidation=PASSED` 与一致性结论 `REVIEW` 区分记录。真实 26 行 CPL 包含插件手焊位号 U1/U6，`consistency` 的 BOM↔CPL 通用检查会产生 `through_hole_in_cpl` Info 与应贴数量 Warning；这与坐标一致性校验是两套独立判断。坐标核心验收按 `cplSnapshotValidation` 判定，生产闸门用按 SMT 工艺剔除 U1/U6 的 24 行派生 CPL 消除该非坐标干扰。

## 三、生产阻断 → 换新坐标解除 → 打包（独立服务进程 8795）

为满足“其他主要条件正常；旧坐标触发生产阻断；换新坐标解除”，在全新服务进程中使用控制变量输入：

- 控制 BOM：`output/v067_production/control_clean_bom.csv`（基于真实 `base_bom.csv` 修正对照字段，使 BOM 审计无 Error/Warning、被动料号可覆盖、原理图值一致）
- 参数目录：`output/v067_production/control_catalog.json`（覆盖全部 7 个被动料号：C3/C4/C1-C2/R1-R5/R2/R4/R6；C1/C2 因 BOM 原文同时含 `100nF` 与 `0.1uF` 等价写法，显式 `params` 给出容值要求 `100nF`）
- CPL：`base_cpl_smt24_mm.txt`（旧）与 `mod_cpl_smt24_mm.txt`（新），由真实 26 行导出件剔除插件手焊 U1/U6 派生，其他 24 行坐标/旋转/层别保持真实原件
- 快照：`mod_snapshot.json` 作为当前基线；先审计控制 BOM，再同步快照并完成参数核对

| 步骤 | 结果 |
| --- | --- |
| 初始审计/同步/参数核对 | 18 行 BOM；审计仅 Info 级问题；快照同步 `changed=false`；参数核对 `VF-0001`，7/7 被动行 matched，`errorCount=0, warningCount=0, infoCount=0`，`/api/verification/latest` 返回 `VF-0001` |
| 旧 SMT CPL（`base_cpl_smt24_mm.txt`）预检 | `status=BLOCKED`，summary 存在 1 个阻塞问题；`bom_audit=passed`、`quantity=passed`、`procurement=passed`、`consistency=failed`（仅坐标问题）；`cplSnapshotValidation=FAILED`（R1 ΔX=2.0066 mm） |
| 旧 SMT CPL 生产打包 | HTTP **400**，返回 0 字节；错误信息明确 `cplSnapshotValidation=FAILED`、旧坐标不能作为生产资料交付；提示重新导出当前工程 CPL |
| 新 SMT CPL（`mod_cpl_smt24_mm.txt`）预检 | `status=PASS`；`bom_audit/quantity/procurement/consistency` 全部 `passed`；`cplSnapshotValidation=PASSED`（24/24）；`verificationId=VF-0001` |
| 新 SMT CPL 生产打包 | HTTP **200**，`161273` 字节、25 个条目；`output/v067_production/task06_package_mod_new.zip` |
| 包内 `manifest.json` | `cplSnapshotValidation.status=PASSED`（matched 24/mismatched 0）；`cplValidation={ok:true, errors:[], originalRows:24, exportedRows:24}`；`status=PASS` |
| `check_delivery_package()` 复核 | `ok=true`，`errors=[]`；`cplSnapshotValidation.status=PASSED`；`06_证据/verification.json` 的 `verificationId=VF-0001` |

另外，B 场景下直接用**真实 26 行旧 CPL** `base_cpl_mm.txt` 请求生产打包同样被 HTTP 400 拒绝，说明不仅控制变量输入，真实原件旧坐标也无法进入生产包。

## 四、复现命令

```powershell
cd C:\Users\myy\Doubao\easybom
# 1) 重新从真实 EDA 副本导出基准/修改后快照、BOM、CPL（只读工程、写副本）
.\.venv\Scripts\python.exe output\v067_final_review\_f1_export_base.py
.\.venv\Scripts\python.exe output\v067_final_review\_f2_export_mod.py
# 2) 旋转/层别副本由 tools/move_pcb_no_group.js 安全写入生成后，导出变体快照
.\.venv\Scripts\python.exe output\v067_production\_task06_export_variants.py
# 3) 真实 HTTP 服务 A–G + 生产闸门（独立端口 8794/8795，用后自动关闭）
.\.venv\Scripts\python.exe output\v067_production\_task06_e2e.py
```

## 五、未验收范围

- 桌面 GUI 鼠标点击流程（打开扩展、读取当前工程、页面点击上传/预检/打包按钮）未由自动化工具有效执行；历史 `omni_device_use` 多次绑定超时。本轮已准备人工清单与测试服务，见 `output/v067_production/manual_gui/01_人工GUI验收清单_一页.md`
- 上述 CLI/API 真实 EDA 验收覆盖 EDA 数据导出与坐标一致性、生产阻断/解除/打包；不替代人工对页面视觉与按钮交互的确认
- 未验证 Windows 安装包/便携包发布流程、未升版本/未合并/未推送