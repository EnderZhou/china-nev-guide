"""Review declared source fields and plan WorkBuddy cases. No installation or publishing."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
import json
from pathlib import Path
import re

from arcfox_lease import check_offer
from byd_order import check_order
from plan_checks import digest, plan
from qq3_config import check_configs
from sales_rank import rankings

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "tests/iteration.json"
QQ3_TRIMS = {"qq3.share": "420分享版", "qq3.modern": "420摩登版"}
LIVE_KEYS = set(QQ3_TRIMS) | {"arcfox.offer", "xingyuan.config", "modely.offer"}


def check_xingyuan_config():
    from xingyuan_config import check_config
    return check_config()


def check_modely_offer():
    from modely_offer import check_offer
    return check_offer()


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


def source_summary(item):
    """Use the same source + payload hash contract as the BYD field reader."""
    if not isinstance(item, dict):
        return {"status": "unverified", "reason": "本轮缺少对应的车型或方案"}
    meta = {k: item[k] for k in ("source", "checked_at", "status") if k in item}
    # Do not remove effective dates inside notes or quoted offer conditions.
    # Reader guidance has its own revision. It is not manufacturer evidence.
    payload = {k: v for k, v in item.items() if k not in meta and k not in ("reason", "sha256", "interpretation")}
    # A verified trim table is not a verified order. Keep the secondary source's
    # status visible without copying prices or offer text into the report.
    for part in ("order", "promo"):
        if isinstance(item.get(part), dict):
            meta[part] = {k: item[part][k] for k in ("source", "status") if k in item[part]}
    if item.get("status") != "ok" or not item.get("source") or not payload:
        return dict(meta, status="unverified", reason=item.get("reason", "本轮字段待核"))
    return dict(meta, sha256=digest(payload))


def refresh_sources(data):
    products = data.get("products", {})
    inputs = data["inputs"]
    live = data.get("live_inputs", [])
    if (not isinstance(live, list) or any(not isinstance(k, str) or k not in LIVE_KEYS or k not in inputs
                                          for k in live) or len(set(live)) != len(live)):
        raise ValueError("live_inputs 只接受已登记且不重复的官网核对项")
    if not isinstance(products, dict) or any(
            not isinstance(code, str) or not re.fullmatch("[1-9][0-9]*", code)
            or not isinstance(name, str) or not name.strip() for code, name in products.items()):
        raise ValueError("商品需要正整数编号和官网全称")
    for key in inputs:
        product, _, field = key.partition(".")
        if product.isdecimal() and (product not in products or field not in ("model", "price", "terms", "stock")):
            raise ValueError(f"未登记商品或字段 {key}")

    result = {}
    readers = {"qq3": check_configs, "arcfox": check_offer,
               "xingyuan": check_xingyuan_config, "modely": check_modely_offer}
    requested = {key.partition(".")[0] for key in live}
    with ThreadPoolExecutor(max_workers=len(readers)) as pool:
        # One fetch per reader, even when two QQ3 trims or both entries need it.
        jobs = {name: pool.submit(read) for name, read in readers.items() if name in requested}
        for product, model in products.items():
            for field, evidence in check_order(product, model).items():
                result[f"{product}.{field}"] = {k: v for k, v in evidence.items() if k != "value"}
        for key in live:
            try:
                item = jobs[key.partition(".")[0]].result()
                if key in QQ3_TRIMS:
                    item = item.get(QQ3_TRIMS[key]) if isinstance(item, dict) else None
                result[key] = source_summary(item)
            except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
                result[key] = {"status": "unverified", "reason": f"读取失败（{type(exc).__name__}）"}
    return result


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
        unranked = max(row["rank"] for row in sales["rows"]) + 1
        tracked = {case["series"] for case in ledger["cases"]}
        for case in ledger["cases"]:
            case["priority"] = index.get(case["series"], unranked)
        report["sales"] = {k: sales[k] for k in ("source", "year", "month", "sale_type")}
        report["sales"]["not_in_ledger"] = [row for row in rows[:top] if str(row["series_id"]) not in tracked]
    if refresh:
        report["sources"] = refresh_sources(data)
        for key, evidence in report["sources"].items():
            if key in before:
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
    parser.add_argument("--refresh", action="store_true", help="回访已登记的车企配置、订单与权益")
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
