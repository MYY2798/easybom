# EasyBOM Benchmark 评测体系

从 v0.5.1 起，EasyBOM 用一套可复现的 Benchmark 回答：规则调整后原问题是否仍能发现、新规则是否误报、CPL/自动修复是否可靠。

## 快速开始

```bash
# 校验数据集路径/字段（不跑审计）
python -m easybom benchmark validate --dataset benchmark/datasets

# 运行全部案例，输出 JSON + Markdown 摘要
python -m easybom benchmark run --dataset benchmark/datasets -o benchmark/reports/summary.json
python -m easybom benchmark run --dataset benchmark/datasets -o benchmark/reports/summary.md

# 生成 HTML 报告
python -m easybom benchmark report --input benchmark/reports/summary.json -o benchmark/reports/summary.html

# 与基线对比（--fail-on-regression 可在 CI 中拦截回退）
python -m easybom benchmark compare \
  --baseline benchmark/baselines/v0.5.0.json \
  --current benchmark/reports/summary.json \
  --fail-on-regression
```

也可以使用 `benchmark/tools/` 下的等价脚本：`evaluate.py`、`validate_dataset.py`、`compare_baseline.py`、`generate_report.py`。

## 数据集类型

| 目录 | dataset_type | 说明 |
|---|---|---|
| `datasets/injected` | `injected` | 复用 `tools/inject_defects.py` 在运行时生成缺陷副本；只评估注入规则的召回，其他自然命中记为「未审核」 |
| `datasets/regression` | `regression` | 历史 Bug / CPL 规则回归，带完整预期标注 |
| `datasets/real_annotated` | `real_annotated` | 人工独立复核过的真实工程，**不预填、不造假**；当前仅提供格式说明 |
| `datasets/public` | `public` | 许可证允许使用的公开工程 |
| `datasets/holdout` | `holdout` | 未参与规则调整的独立验证工程 |

## 标注与指标口径

- `confirmed_defect`：人工确认的真实问题，命中记 TP，漏掉记 FN；
- `false_positive` / `confirmed_clean`：已知误报/确认正常，命中记 FP；
- `accepted_exception` / `not_applicable`：规则客观命中但按工程/采购策略放行，单独统计，不计 FP；
- `unknown`：暂不判断，不计分；
- `annotation_complete`：
  - `true` 表示 reviewed_rules 范围内已完成全量标注，未标注命中记 FP；
  - `false` 时未标注命中记 `unreviewedPredictions`，不计 FP，此时**精确率/N/A**，避免把未知当成无误报；
- 注入清单按 `(rule, target)` 去重（同一对象多字段改动只算一个缺陷），允许行号/规则级兜底匹配；多板同名位号由独立案例隔离；
- 指标包含 TP / FP / FN / TN、Precision、Recall、F1、FPR、FNR、覆盖率与耗时；没有有效分母输出 `N/A`；
- 真实工程未完成人工全量标注前，不发布整体准确率/误报率数字。

## 案例目录格式

```text
benchmark/datasets/annotated/EB-0001/
├── bom.csv 或 bom.xlsx
├── cpl.csv（可选）
├── catalog.json（可选，离线供应链目录）
├── case.json
└── annotations.json
```

`case.json` 示例：

```json
{
  "case_id": "EB-0001",
  "dataset_type": "real_annotated",
  "project_type": "controller",
  "board": "main",
  "variant": "standard",
  "bom": "bom.csv",
  "cpl": "cpl.csv",
  "annotations": "annotations.json",
  "reviewed_rules": ["duplicate_designator", "bom_missing_in_cpl"],
  "annotation_complete": false
}
```

Schema 见 `benchmark/schemas/`：`case.schema.json`、`annotation.schema.json`、`result.schema.json`。

## 当前基线说明

- `benchmark/baselines/v0.5.0.json`：v0.5.0 规则集在仓库现有注入/CPL 回归案例上的基线；
- 注入案例的召回率用于防回退，不代表真实工程准确率；
- 真实工程准确率、误报率、漏报率必须在完成 `real_annotated` 人工标注后另行发布。