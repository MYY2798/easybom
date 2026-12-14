# EasyBOM · 硬件工程物料与改版审计助手

面向嘉立创 EDA 专业版工程的本地 CLI 工具。读取工程 BOM 数据，完成物料审计、多板汇总、改版对比与采购核对报告生成。

> 赛道：工具生态赛道。模型接入为可选增强；主流程离线可跑。

## 功能边界

### 本项目做
- BOM 字段完整性与一致性审计：位号重复/跳号、缺参数、缺封装、缺料号、数量异常；
- 多工程物料汇总归并；
- 两版 BOM 改版对比；
- 分类数量/金额统计与缺料预警；
- 采购核对表 CSV、Markdown/HTML 中文报告；
- 可复现 CLI 命令与测试案例。

### 本项目不做
- 自动选料、替代料推荐、自研取价引擎；
- 自动画原理图、自动布线；
- 自动修改电路或 PCB。

## 快速开始

```powershell
# 在项目目录中创建虚拟环境并安装依赖
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 审计单个 BOM
python -m easybom audit cases/problem_board.csv -o output/problem_audit.md

# 多板汇总
python -m easybom merge cases/clean_minimal_board.csv cases/problem_board.csv -o output/merged.md

# 两版对比
python -m easybom diff cases/board_v1.csv cases/board_v2.csv -o output/diff.md

# 导出采购核对表
python -m easybom checklist cases/problem_board.csv -o output/checklist.csv
```

## 真实工程接入

桥接层通过本机 Node 调用 EDA 安装目录内的 CLI Node 入口，读取 `.eprj3` 工程并导出 BOM CSV；JS 脚本只读工程，不回写原理图或 PCB。

```python
from easybom.bridge import load_project_bom

items, evidence = load_project_bom("工程.eprj3", "output/工程_bom.csv")
```

桥接会遍历工程内全部图页逐页导出，再按位号集合去重、跨页同料号归并；同路径已有会话会被复用，本次新建的 CLI 会话在导出后自动关闭回收。极端多开场景仍建议先清理残留 render 会话。BOM 接口仍为 beta，网络与封装一致性核对、多工程串行汇总继续补充。

## 样例案例

| 案例 | 文件 | 用途 |
|---|---|---|
| 干净最小系统板 | `cases/clean_minimal_board.csv` | 展示无明显问题时的审计报告 |
| 问题板 | `cases/problem_board.csv` | 命中重复位号、缺封装、数量异常、缺参数值 |
| 改版对比 | `cases/board_v1.csv` / `cases/board_v2.csv` | 展示新增、删除、改值和位号变化 |

## 目录

```
easybom/        主程序：模型、读取、规则、汇总、对比、报告、CLI、EDA 桥接层
tools/          EDA CLI 只读探活/导出 JS 脚本；`inject_defects.py` 在副本上注入可控缺陷用于演示
tests/          pytest 测试案例
cases/          样例 BOM；`cases/openhardware/` 为五块开源平台分级案例（16/76/132/193/317 种）
docs/           设计方案、验收表
output/         生成的报告与清单（默认不纳入版本库）
```

## 可选大模型解读

主流程不依赖大模型；未配置环境变量时，报告使用本地规则摘要。需要启用模型解读时，配置 OpenAI 兼容接口：可在项目根放本地 `.env`（样例见 `.env.example`，已被忽略），或直接设环境变量：

```powershell
$env:EASYBOM_AI_BASE_URL = "https://api.deepseek.com"
$env:EASYBOM_AI_API_KEY = "你的接口密钥"
$env:EASYBOM_AI_MODEL = "deepseek-flash"
```

- 模型名填平台提供的模型标识（如 `deepseek-flash`），不要填成项目名称。
- 本工具只对规则结果做中文归纳，请求已关闭深度思考，避免推理令牌挤占正文额度。
- 模型只归纳审计结果，不自动选料、不推荐替代料、不修改电路或 PCB。密钥只放环境变量或本地 `.env`，不写入仓库。

## 测试

```powershell
pytest -q
```

## 推进路线

见 [docs/roadmap.md](docs/roadmap.md)：按 20、80、150、220、300 器件五块开源板案例分批推进，每轮进度写入 `DEV_LOG.md` 并推送 GitHub。

## 开发记录

见 [DEV_LOG.md](DEV_LOG.md)。
