"""Join one complete retail ranking to the reviewed WorkBuddy test ledger."""
import argparse
from collections import defaultdict
from http.client import HTTPException
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from plan_checks import digest
from review_batch import LEDGER, inspect_batch
from sales_rank import rankings


def audit(data, board, refresh=False, today=None):
    rows = board["rows"]
    if board["sale_type"] != "retail" or len(rows) != board["total"]:
        raise ValueError("须使用完整全国车系零售榜")
    index = {}
    for row in rows:
        key = str(row["series_id"])
        if not key.isdecimal() or key in index or type(row["rank"]) is not int or row["rank"] < 1:
            raise ValueError("车系编号重复或名次、编号无效")
        index[key] = row
    rows = sorted(rows, key=lambda row: (row["rank"], str(row["series_id"])))
    if not {"skill", "expert"} <= data["entries"].keys():
        raise ValueError("登记表缺少独立技能或专家入口")
    review = inspect_batch(data, refresh=refresh, sales=board, today=today)
    if refresh:
        expected = {key for key in data["inputs"] if key.partition(".")[0].isdecimal()}
        expected.update(data.get("live_inputs", []))
        if not expected <= review["sources"].keys():
            raise ValueError("商品回访缺少已登记字段，无法确认当前状态")

    # Follow the planner's latest decision, including expired and invalidated runs.
    plan = review["plan"]
    entries = defaultdict(dict)
    for cell in plan["queue"] + plan["passed"]:
        last = cell.get("last", {})
        entries[cell["case"]][cell["entry"]] = {
            "status": cell["status"], "last_build": last.get("build"), "last_run": last.get("id"),
            "missing": cell["missing"], "fingerprint": cell["fingerprint"],
        }
    cases = defaultdict(list)
    vehicles = data.get("vehicles", {})
    for case in data["cases"]:
        series_id = str(case["series"])
        details = {"id": case["id"], "question": case["question"], "entries": entries[case["id"]]}
        if "target_trims" in case:
            targets = case["target_trims"]
            known = vehicles.get(series_id, {}).get("trims", [])
            if (not isinstance(targets, list) or not targets or
                    not all(isinstance(t, str) and t in known for t in targets)
                    or len(set(targets)) != len(targets)):
                raise ValueError(f"问题 {case['id']} 的目标版型缺失、重复或与车系不符")
            details["target_trims"] = targets
        cases[series_id].append(details)

    def detail(key):
        questions = cases.get(key, [])
        status = "unregistered"
        if questions:
            passed = all(e["status"] == "passed" for q in questions for e in q["entries"].values())
            status = "registered_cases_passed" if passed else "pending"
        item = {"coverage": status, "cases": questions}
        if key in vehicles:
            item["vehicle"] = vehicles[key]
            targets = {t for q in questions for t in q.get("target_trims", [])}
            item["trims_without_targeted_case"] = [
                t for t in vehicles[key].get("trims", []) if t not in targets]
        return item

    series = [dict(row, **detail(str(row["series_id"]))) for row in rows if row["energy_type"] == 1]
    outside = []
    for key in sorted((cases.keys() | vehicles.keys()) - {str(r["series_id"]) for r in series}):
        reason = "not_nev_marked" if key in index else "not_ranked"
        outside.append({"series_id": key, "reason": reason, **detail(key)})

    sales = {k: board[k] for k in ("source", "year", "month", "sale_type", "total")}
    sales.update(sha256=digest(dict(board, rows=rows)), energy_type=1, nev_total=len(series))
    counts = {s: sum(r["coverage"] == s for r in series)
              for s in ("unregistered", "pending", "registered_cases_passed")}
    return {
        "scope": "仅统计月榜新能源标记车系及登记题。销量不证明在售，登记题通过不代表全系验收。未指定版型的提问不算逐版覆盖。",
        "date": review["date"], "sales": sales, "ledger_sha256": digest(data),
        "summary": {"ranked_series": counts, "outside": len(outside), "all_ledger_cells": plan["counts"]},
        "review": {k: review[k] for k in ("mode", "changed_entries", "changes", "sources")},
        "series": series, "outside": outside,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sales", nargs=2, type=int, required=True, metavar=("YEAR", "MONTH"))
    parser.add_argument("--refresh", action="store_true", help="回访登记表中的车企商品、配置与租电条款")
    parser.add_argument("--output", type=Path, help="写入 JSON 文件，省略时仅打印")
    args = parser.parse_args()
    year, month = args.sales
    if year < 1 or not 1 <= month <= 12:
        parser.error("请核实年月")
    try:
        data = json.loads(LEDGER.read_text(encoding="utf-8"))
        board = rankings(year, month)
        if (board["year"], board["month"]) != (year, month):
            raise ValueError("榜单年月与请求不一致")
        result = audit(data, board, args.refresh)
        content = json.dumps(result, ensure_ascii=False, indent=2)
        if args.output:
            with TemporaryDirectory(dir=args.output.parent) as temp:
                path = Path(temp) / "audit.json"
                path.write_text(content + "\n", encoding="utf-8", newline="\n")
                path.replace(args.output)
            print(json.dumps(result["summary"], ensure_ascii=False))
        else:
            print(content)
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    return 1 if result["review"]["changes"] or result["review"]["changed_entries"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
