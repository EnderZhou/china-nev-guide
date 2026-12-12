"""Review declared source fields and plan WorkBuddy cases. No installation or publishing."""
import argparse
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re

from byd_order import check_order
from plan_checks import digest, plan
from sales_rank import rankings

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "tests/iteration.json"


def revision(paths):
    """Ignore packaging-only version edits. Changes to shared instructions affect both clients."""
    parts = []
    for name in paths:
        path = (ROOT / name).resolve()
        if not path.is_relative_to(ROOT):
            raise ValueError("依赖文件应在项目内")
        content = path.read_text(encoding="utf-8")
        if name.endswith("/SKILL.md"):
            content = re.sub(r'(?m)^  version: "[0-9.]+"$', '', content, count=1)
        parts.append([name, content])
    return digest(parts)


def inspect_batch(data, refresh=False, sales=None, top=20, today=None):
    ledger = deepcopy(data)
    before = data["inputs"]
    current = ledger["inputs"]
    today = today or datetime.now(timezone(timedelta(hours=8))).date()
    for entry, paths in data.get("behavior_files", {}).items():
        if entry not in ledger["entries"]:
            raise ValueError(f"未知入口 {entry}")
        ledger["entries"][entry] = revision(paths)
    for key, paths in data.get("logic_files", {}).items():
        if key not in before:
            raise ValueError(f"未登记的脚本依赖 {key}")
        current[key] = revision(paths)
    report = {"mode": "live" if refresh else "offline", "date": today.isoformat(),
              "sources": {}, "changes": {}, "scope": "仅统计已登记题目。离线计划不证明官网现状。"}
    report["entries"] = ledger["entries"]
    report["changed_entries"] = [k for k, v in ledger["entries"].items() if v != data["entries"][k]]
    if sales is not None:
        rows = [row for row in sales["rows"] if row["energy_type"] == 1]
        if not rows:
            raise ValueError("本月没有可用新能源榜单，另核月份，不自动沿用旧排名")
        rows.sort(key=lambda row: row["rank"])
        index = {str(row["series_id"]): row["rank"] for row in rows}
        tracked = {case["series"] for case in ledger["cases"]}
        for case in ledger["cases"]:
            case["priority"] = index.get(case["series"], len(sales["rows"]) + 1)
        report["sales"] = {k: sales[k] for k in ("source", "year", "month", "sale_type")}
        report["sales"]["not_in_ledger"] = [row for row in rows[:top] if str(row["series_id"]) not in tracked]
    if refresh:
        for key in before:
            product, _, field = key.partition(".")
            if product.isdecimal() and (product not in data["products"] or field not in ("model", "price", "terms", "stock")):
                raise ValueError(f"未登记商品或字段 {key}")
        for product, model in data["products"].items():
            result = check_order(product, model)
            for field, evidence in result.items():
                key = f"{product}.{field}"
                report["sources"][key] = {k: v for k, v in evidence.items() if k != "value"}
                if key not in before:
                    continue
                current[key] = (digest([evidence["source"], evidence["sha256"]])
                                if evidence["status"] == "ok" else None)
    for key, expiry in data.get("valid_through", {}).items():
        if key not in current:
            raise ValueError(f"未知条件 {key}")
        if today > date.fromisoformat(expiry):
            current[key] = None
    for key, value in current.items():
        if not value or value != before[key]:
            report["changes"][key] = {"previous": before[key], "observed": value,
                                      "review": "待核" if not value else "内容或来源变化，复核原文"}
    report["plan"] = plan(ledger)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="回访已登记的比亚迪商品，逐字段比较")
    parser.add_argument("--sales", nargs=2, type=int, metavar=("YEAR", "MONTH"))
    parser.add_argument("--top", type=int, default=20)
    args = parser.parse_args()
    if args.top < 1 or (args.sales and not 1 <= args.sales[1] <= 12):
        parser.error("核实月份和查询范围")
    try:
        board = rankings(*args.sales) if args.sales else None
        result = inspect_batch(json.loads(LEDGER.read_text(encoding="utf-8")), args.refresh, board, args.top)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(1 if result["changes"] or result["changed_entries"] else 0)
