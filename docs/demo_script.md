# 演示视频分镜脚本

> 用途：手动录屏时照此脚本操作，不需要临场构思。全程约 7–8 分钟。
> 录制方式：本机终端 + 文件浏览；`Win+G`（Xbox Game Bar）或 OBS 录屏，后期可用剪映裁剪、加字幕。

## 一、录制前准备（先由助手/环境预热完成，录前核对）

- 虚拟环境已装好依赖，`pytest -q` 可一次跑通 `21 passed`；
- 终端字号调到清晰可读（建议 14–16 号），窗口铺满屏幕；
- 案例文件就位：`cases/` 四个样例 CSV、`cases/openhardware/` 五块 XLSX；
- 模型段可选演示：若录模型解读，提前配好本地 `.env`；**镜头不要拍到密钥文件和密钥字符串**；若不录模型，直接展示离线回退即可；
- 关闭无关弹窗、聊天窗口，避免录入隐私信息。

## 二、镜头表

| 镜号 | 时长 | 操作 | 屏幕预期 | 讲解词（口语参考） |
|---|---:|---|---|---|
| 1 | 0:00–0:30 | 打开仓库 `README.md`，停在标题与功能边界 | 可见项目名、参赛话题、功能边界 | “这是 EasyBOM，一个投板前的物料核对助手。它读取 BOM，自动查漏料、错料、缺封装缺料号这些问题，做汇总和改版对比；不自动选料、不画板、不改电路。” |
| 2 | 0:30–1:15 | 终端激活虚拟环境，运行 `pytest -q` | 末尾显示 `21 passed` | “先跑离线回归测试，21 项用例覆盖解析、重复位号、缺字段、汇总、对比、桥接去重和缺陷注入，全部通过。” |
| 3 | 1:15–2:15 | 运行 `python -m easybom audit cases/problem_board.csv -o output/problem_audit.md`，再打开生成的报告 | 报告含物料明细表、问题清单；Error/Warning/Info 分级，每条指回位号和行号 | “这是问题板审计。工具把问题分成三级：Error 必须处理，Warning 建议确认，Info 是提示；每条问题都标了位号和行号，并给整改建议。” |
| 4 | 2:15–3:10 | 运行 `python -m easybom audit cases/openhardware/board1_16_bluetooth_ai_robot.xlsx` | 16 行物料解析成功；列出原始板自带的少量缺料号、未识别分类 | “这块是嘉立创开源平台的真实工程，16 种物料。我们按 16、76、132、193、317 五种规模收集了五块真实板，验证工具在不同物料量下的稳定性。” |
| 5 | 3:10–4:20 | 先运行注入器生成副本，再审计副本：<br>`python tools/inject_defects.py cases/openhardware/board1_16_bluetooth_ai_robot.xlsx output/defects`<br>`python -m easybom audit output/defects/board1_16_bluetooth_ai_robot__defects.xlsx` | 副本命中重复位号、数量为 0、占位料号、缺封装、参数不一致、跳号、缺参数值等；原始板未被改动 | “真实板不一定自带缺陷，所以我们在副本上注入可控缺陷，原始工程保持不变。清单里记录了每条缺陷的规则、位号和原因；对比副本就能看到规则把这些问题都抓了出来。” |
| 6 | 4:20–5:05 | 运行 `python -m easybom merge cases/clean_minimal_board.csv cases/problem_board.csv -o output/merged.md` | 汇总报告含分类统计、归并清单和合并后的数量 | “多块板可以按料号和参数归并数量，输出分类统计和归并清单，不用手工拼表。” |
| 7 | 5:05–5:45 | 运行 `python -m easybom diff cases/board_v1.csv cases/board_v2.csv -o output/diff.md` | 对比报告列出新增、删除、变更和位号差异 | “两版工程改版后，能看出哪颗料被新增、删除、改值或换封装，位号怎么变的，避免改版漏料。” |
| 8 | 5:45–6:15 | 运行 `python -m easybom checklist cases/problem_board.csv -o output/checklist.csv`，用 Excel 打开 | 采购核对表含位号、分类、型号、封装、制造商/料号、供应商料号、数量 | “最后导出采购核对表，CSV 带 UTF-8 BOM，Excel 直接打开，供下单前人工核对。” |
| 9（可选） | 6:15–6:55 | 回到第 3 镜的审计报告，滚到末尾“模型解读”段 | 已配置模型时显示风险优先级、待确认器件、整改建议；未配置时显示离线规则摘要 | “模型只对规则结果做中文归纳，不选料不改板；没配密钥或调用失败时，自动回退本地规则摘要，主流程不受影响。” |
| 10 | 6:55–7:30 | 切回仓库：`docs/acceptance.md` 验收表、`DEV_LOG.md` 日记、提交记录 | 验收表逐条状态；日记连续；Git 提交历史可见 | “复现步骤都写在 README 的复现说明里，验收标准在验收表，开发过程保留连续提交记录。评审可以按文档克隆仓库跑通整条链路。” |

## 三、命令清单（照敲即可）

```powershell
# 回归测试
pytest -q

# 样例问题板审计
python -m easybom audit cases/problem_board.csv -o output/problem_audit.md

# 真实开源小板原始板审计
python -m easybom audit cases/openhardware/board1_16_bluetooth_ai_robot.xlsx

# 生成缺陷副本并审计
python tools/inject_defects.py cases/openhardware/board1_16_bluetooth_ai_robot.xlsx output/defects
python -m easybom audit output/defects/board1_16_bluetooth_ai_robot__defects.xlsx

# 多板汇总
python -m easybom merge cases/clean_minimal_board.csv cases/problem_board.csv -o output/merged.md

# 改版对比
python -m easybom diff cases/board_v1.csv cases/board_v2.csv -o output/diff.md

# 采购核对表
python -m easybom checklist cases/problem_board.csv -o output/checklist.csv
```

## 四、录制注意事项

- 某条命令报错或输出不对：暂停，重录该镜头即可，不用整条重来；
- 不露出 `.env`、密钥、个人手机号/邮箱；
- 报告里的结论都来自真实运行，不要口头补充未在报告中出现的结果；
- 视频简介和 README 保留统一话题 `#嘉立创EDA AI生态热身赛`，并附仓库链接；
- 发布前确认仓库公开、视频在评审期间可正常访问。
