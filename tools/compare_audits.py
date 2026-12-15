"""对比两份 audit_samples 输出，生成“改规则前后”差异表（写文档用）。"""
import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
old = json.loads((root / "output/audit20/baseline_old.json").read_text(encoding="utf-8"))
new = json.loads((root / "output/audit20/after.json").read_text(encoding="utf-8"))

ro = {r["rule"]: r for r in old["rules"]}
rn = {r["rule"]: r for r in new["rules"]}
keys = sorted(set(ro) | set(rn), key=lambda k: -(rn.get(k, {}).get("rows", 0) + ro.get(k, {}).get("rows", 0)))

lines = [
    "| 规则 | 中文名 | 级别 | 改前 | 改后 | 变化 |",
    "| --- | --- | --- | ---: | ---: | ---: |",
]
for k in keys:
    o = ro.get(k, {}).get("rows", 0)
    n = rn.get(k, {}).get("rows", 0)
    title = (rn.get(k) or ro.get(k))["title"]
    level = (rn.get(k) or ro.get(k))["level"]
    lines.append(f"| `{k}` | {title} | {level} | {o} | {n} | {n - o:+d} |")

print("\n".join(lines))
print()
print("OLD totals:", old["totals"])
print("NEW totals:", new["totals"])

# 按工程汇总（新口径），用于文档里的 20 工程表
projects = {}
for b in new["boards"]:
    p = projects.setdefault(b["id"], {"boards": 0, "items": 0, "E": 0, "W": 0, "I": 0})
    p["boards"] += 1
    p["items"] += b["items"]
    p["E"] += b["error"]
    p["W"] += b["warning"]
    p["I"] += b["info"]

print()
print("| 工程 | 板数 | 物料行 | Error | Warning | Info |")
print("| --- | ---: | ---: | ---: | ---: | ---: |")
for sid in sorted(projects):
    p = projects[sid]
    print(f"| {sid} | {p['boards']} | {p['items']} | {p['E']} | {p['W']} | {p['I']} |")