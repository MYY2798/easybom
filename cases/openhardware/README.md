# 嘉立创开源平台案例板（分级 BOM）

按器件规模梯度收集的真实开源工程 BOM，用于验证 EasyBOM 在不同物料规模下的解析、审计与汇总稳定性。

- 物料种类数 = BOM 数据行数（不含表头），以平台导出 XLSX 为准。
- 原始工程保持不变；后续如需缺陷演示，在 BOM 副本中按规则注入，并在 `DEV_LOG.md` 记录注入原因，不伪装成原工程缺陷。
- 平台 BOM 表头：`Name / Designator / Footprint / Quantity / Manufacturer Part / Manufacturer / Supplier / Supplier Part`；`Name` 列承载器件名称/型号，工具映射到内部 `comment` 字段。

## 分级清单

| 轮次 | 目标档位 | 文件 | 工程 | 物料种类 | 平台链接 |
|---|---:|---|---|---:|---|
| 1 | ~20 | `board1_16_bluetooth_ai_robot.xlsx` | 立创蓝牙模组插件版小智 AI 机器人 | 16 | https://oshwhub.com/li-chuang-kai-fa-ban/ji-yu-li-chuang-kai-yuan-lan-ya-mo-zu-de-xiao-zhi-ai-dui-hua-ji-qi-ren |
| 2 | ~80 | `board2_76_taishan1f_core.xlsx` | 泰山派 RK3566-1F 金手指核心板 | 76 | https://oshwhub.com/li-chuang-kai-fa-ban/tai-shan-pai-1f-jin-shou-zhi-he-xin-ban |
| 3 | ~150 | `board3_132_lushan_k230.xlsx` | 庐山派 K230-CanMV 开发板 | 132 | https://oshwhub.com/li-chuang-kai-fa-ban/li-chuang-lu-shan-pai-k230-canmv-kai-fa-ban |
| 4 | ~220 | `board4_193_taishan3m_rk3576.xlsx` | 泰山派 3M（RK3576）开发板 | 193 | https://oshwhub.com/li-chuang-kai-fa-ban/project_gzzvrwqn |
| 5 | ~300 | `board5_317_x86_mainboard.xlsx` | X86 架构 PC 电脑主板 | 317 | https://oshwhub.com/oshwhub/dian-nao-zhu-ban |

## 备查（未纳入正式分级）

以下工程已下载但 BOM 行数明显偏少，疑似仅导出子板/连接器部分，暂不纳入正式案例链，留存待复核：

- 黄山派 SF32LB52 开发板：8 行
- HTXStudio 手机床：4 行
- EDA-Pager 寻呼机：32 行
- Moji 2.0 小智 AI 桌面机器人：38 行

## 缺陷副本注入

原始工程 BOM 保持不变；演示用缺陷在副本上由 `tools/inject_defects.py` 注入，清单逐条记录规则、目标位号、改动前后与原因。五块板方案分散覆盖既有离线规则；本轮新增的变体/参数/极性提示规则由真实 BOM 复核并以专项单测覆盖；8 条供应链规则依赖数据源字段，由本地目录样例在离线测试中复现，不在 XLSX 注入方案内。同一份脚本可逐板复现。

```powershell
# 为指定板生成缺陷副本与 manifest（产物在 output/defects/，不入库）
python tools/inject_defects.py cases/openhardware/board1_16_bluetooth_ai_robot.xlsx output/defects

# 审计缺陷副本并导出采购核对表
python -m easybom audit output/defects/board1_16_bluetooth_ai_robot__defects.xlsx -o output/defects/board1_audit.md
python -m easybom checklist output/defects/board1_16_bluetooth_ai_robot__defects.xlsx -o output/defects/board1_checklist.csv
```

## 复现命令

```powershell
# 审计任一案例 BOM
python -m easybom audit cases/openhardware/board1_16_bluetooth_ai_robot.xlsx

# 多板汇总
python -m easybom merge cases/openhardware/board1_16_bluetooth_ai_robot.xlsx cases/openhardware/board2_76_taishan1f_core.xlsx

# 批量导出五板产物：原始板/缺陷副本审计报告与核对表、五板归并 CSV、index.json/index.md 清单
# 产物落在 output/openhardware/（不入库）
python tools/export_openhardware.py
```

批量产物目录结构：

- `raw/`：每块原始板的审计报告 `.md` 与采购核对表 `.csv`；
- `defects/`：缺陷副本 `.xlsx`、注入清单 `.manifest.json`、副本审计报告 `.md` 与核对表 `.csv`；
- `merged_all.csv`：五板原始归并清单；
- `index.json` / `index.md`：逐板来源链接、器件数、审计分级计数、命中规则与产物路径。
