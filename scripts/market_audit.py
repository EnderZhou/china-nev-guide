"""Join one complete retail ranking to the reviewed WorkBuddy test ledger."""
import argparse
from collections import defaultdict
from http.client import HTTPException
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from plan_checks import case_targets, digest
from review_batch import LEDGER, deadline_review, inspect_batch, sales_digest
from sales_rank import rankings


def trim_evidence(data, review):
    """Only expose fields this refresh matched, never promote a registration to a sale."""
    result = {}
    if review["mode"] != "live":
        return result

    def matched(key):
        snapshot = review["sources"].get(key, {})
        return (snapshot.get("status") == "ok" and key not in review["changes"]
                and snapshot.get("source") and snapshot.get("sha256")
                and digest([snapshot["source"], snapshot["sha256"]]) == data["inputs"].get(key))

    for key in ("g50.config", "haishi.config"):
        if not matched(key):
            continue
        record = review["sources"][key]
        if key == "haishi.config" and not all(matched("10041." + name) for name in ("model", "price")):
            continue
        for row in record.get("verified_fields", []):
            series, name = row["series"], row["trim"]
            vehicle = data.get("vehicles", {}).get(series, {})
            if (name not in vehicle.get("trims", []) or name in result.get(series, {})
                    or row["power"] not in vehicle.get("power", "")
                    or (vehicle.get("year_model") and row.get("year_model") != vehicle["year_model"])):
                raise ValueError("配置字段与登记车系、版型、年款或动力不一致")
            fields = {k: v for k, v in row.items() if k not in ("series", "trim")}
            result.setdefault(series, {})[name] = dict(fields, checked_at=record["checked_at"], input=key)
    return result


def audit(data, board, refresh=False, today=None):
    review = inspect_batch(data, refresh=refresh, sales=board, today=today, catalog=True)
    return from_review(data, board, review)


def from_review(data, board, review):
    """Render the plan and source statuses already computed in this process."""
    ledger_sha256 = digest(data)
    if review.get("ledger_sha256") != ledger_sha256:
        raise ValueError("登记表与本轮计划不一致，请重新生成计划")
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
    board_sha256 = sales_digest(board)
    if review.get("sales", {}).get("sha256") != board_sha256:
        raise ValueError("月榜与本轮计划不一致，请重新生成计划")
    if not {"skill", "expert"} <= data["entries"].keys():
        raise ValueError("登记表缺少独立技能或专家入口")
    if review["mode"] == "live":
        expected = {key for key in data["inputs"] if key.partition(".")[0].isdecimal()}
        expected.update(data.get("live_inputs", []))
        if not expected <= review["sources"].keys():
            raise ValueError("商品回访缺少已登记字段，无法确认当前状态")
        if "byd.cn" in data.get("catalogs", []):
            catalog = review.get("byd_catalog", {})
            if (catalog.get("ledger_sha256") != ledger_sha256
                    or catalog.get("sources_sha256") != digest(review["sources"])
                    or catalog.get("plan_sha256") != digest(review["plan"])):
                raise ValueError("比亚迪目录与本轮登记表、回访或复测计划不一致")
    elif "byd_catalog" in review:
        raise ValueError("离线计划不能沿用旧的车企目录回访")
    if digest(review.get("deadline_review")) != digest(deadline_review(data, review)):
        raise ValueError("临期清单与核对日期、登记表或来源回访不一致")

    # Follow the planner's latest decision, including expired and invalidated runs.
    plan = review["plan"]
    entries = defaultdict(dict)
    for cell in plan["queue"] + plan["passed"]:
        last = cell.get("last", {})
        entries[cell["case"]][cell["entry"]] = {
            "status": cell["status"], "last_build": last.get("build"), "last_run": last.get("id"),
            "missing": cell["missing"], "fingerprint": cell["fingerprint"],
            **{k: cell[k] for k in ("prior_outcome", "attempts", "first_outcome", "same_build_conflict") if k in cell},
        }
    cases = defaultdict(list)
    cross_series = []
    quote_cases = []
    vehicles = data.get("vehicles", {})
    for case in data["cases"]:
        details = {"id": case["id"], "question": case["question"], "entries": entries[case["id"]]}
        details.update({k: case[k] for k in ("parent_case", "context") if k in case})
        if case.get("context", {}).get("scenario") == "quote" and case.get("targets") == []:
            # A quote-only exercise tests a cash-flow rule, not vehicle coverage.
            quote_cases.append(details)
        elif "targets" in case:
            # Open queries stay here. A named comparison also appears under each
            # relevant series with only that series' explicitly tested trims.
            cross_series.append(dict(details, targets=case["targets"]))
        for target in case_targets(case):
            series_id = str(target["series"])
            local = dict(details)
            if "target_trims" in target:
                trims = target["target_trims"]
                known = vehicles.get(series_id, {}).get("trims", [])
                if not all(t in known for t in trims):
                    raise ValueError(f"问题 {case['id']} 的目标版型与车系不符")
                local["target_trims"] = trims
            cases[series_id].append(local)

    evidence = trim_evidence(data, review)

    def detail(key):
        questions = cases.get(key, [])
        status = "unregistered"
        if questions:
            passed = all(e["status"] == "passed" for q in questions for e in q["entries"].values())
            status = "registered_cases_passed" if passed else "pending"
        item = {"coverage": status, "cases": questions}
        if key in vehicles:
            item["vehicle"] = vehicles[key]
            if key in evidence:
                item["verified_trim_fields"] = evidence[key]
            trims = vehicles[key].get("trims", [])
            if (not isinstance(trims, list) or any(not isinstance(t, str) or not t.strip() for t in trims)
                    or len(trims) != len(set(trims))):
                raise ValueError(f"车系 {key} 的版型列表无效或重复")
            # A trim may have multiple questions or share one comparison with another trim.
            # Count it once and retain which question and entry still need evidence.
            targeted = {}
            for trim in trims:
                related = [q for q in questions if trim in q.get("target_trims", [])]
                if related:
                    pending = {q["id"]: [name for name, cell in q["entries"].items()
                                         if cell["status"] != "passed"] for q in related}
                    targeted[trim] = {"cases": list(pending),
                                      "pending_entries": {q: names for q, names in pending.items() if names}}
            item["targeted_trims"] = targeted
            item["trims_without_targeted_case"] = [t for t in trims if t not in targeted]
        return item

    series = [dict(row, **detail(str(row["series_id"]))) for row in rows if row["energy_type"] == 1]
    outside = []
    for key in sorted((cases.keys() | vehicles.keys()) - {str(r["series_id"]) for r in series}):
        reason = "not_nev_marked" if key in index else "not_ranked"
        outside.append({"series_id": key, "reason": reason, **detail(key)})

    sales = {k: board[k] for k in ("source", "year", "month", "sale_type", "total")}
    sales.update(sha256=board_sha256, energy_type=1, nev_total=len(series))
    counts = {s: sum(r["coverage"] == s for r in series)
              for s in ("unregistered", "pending", "registered_cases_passed")}
    known = [r for r in series + outside if "vehicle" in r]
    targets = [row for r in known for row in r["targeted_trims"].values()]
    missing = sum(len(r["trims_without_targeted_case"]) for r in known)
    pending = sum(bool(row["pending_entries"]) for row in targets)
    trims = {"listed": len(targets) + missing, "without_targeted_case": missing,
             "pending": pending, "targeted_cases_passed": len(targets) - pending}
    fields = [v for by_trim in evidence.values() for v in by_trim.values()]
    field_counts = dict(series_with_vehicle_data=len(known), series_with_live_trim_fields=len(evidence),
                        trims_with_live_fields=len(fields),
                        seats=sum("seats" in x for x in fields),
                        price_yuan=sum(type(x.get("price_yuan")) is int for x in fields),
                        price_pending=sum("price_pending" in x for x in fields),
                        scope="逐版自动取证目前只统计大通 G50 和海狮 06 纯电两种具名配置及其选装行。核价不证明接单、净加价或双端验收。")
    return {
        "scope": "按月榜新能源标记车系及登记题统计，车企目录单列。销量不证明在售，登记题通过不代表全系验收。未指定版型的提问不算逐版覆盖。",
        "date": review["date"], "sales": sales, "ledger_sha256": ledger_sha256,
        "summary": {"trim_field_review": field_counts, "ranked_series": counts, "outside": len(outside), "ledger_trims": trims,
                    "cross_series_cases": len(cross_series), "quote_cases": len(quote_cases),
                    "prior_outcomes": plan["prior_outcomes"], "same_build_conflicts": plan["same_build_conflicts"],
                    "all_ledger_cells": plan["counts"]},
        "review": {k: review[k] for k in ("mode", "changed_entries", "changes", "sources", "deadline_review")},
        **({"byd_catalog": review["byd_catalog"]} if "byd_catalog" in review else {}),
        "series": series, "outside": outside, "cross_series": cross_series, "quote_cases": quote_cases,
    }


def write_audit(output, result):
    with TemporaryDirectory(dir=output.parent) as temp:
        path = Path(temp) / "audit.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        path.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sales", nargs=2, type=int, required=True, metavar=("YEAR", "MONTH"))
    parser.add_argument("--refresh", action="store_true", help="回访登记表中的车企商品、配置与租电条款")
    parser.add_argument("--output", type=Path, help="写入 JSON 文件，省略时仅打印")
    args = parser.parse_args()
    year, month = args.sales
    if year < 1 or not 1 <= month <= 12:
        parser.error("请核实年月")
    if args.output and args.output.resolve() == LEDGER.resolve():
        parser.error("市场清单不能覆盖回归登记表")
    try:
        data = json.loads(LEDGER.read_text(encoding="utf-8"))
        board = rankings(year, month)
        if (board["year"], board["month"]) != (year, month):
            raise ValueError("榜单年月与请求不一致")
        result = audit(data, board, args.refresh)
        if args.output:
            write_audit(args.output, result)
            print(json.dumps(result["summary"], ensure_ascii=False))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    return 1 if result["review"]["changes"] or result["review"]["changed_entries"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
