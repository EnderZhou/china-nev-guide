"""Recheck SGMW passenger columns, keeping identical trim names separate."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import re

from family_seats import require, tables
from screen_verified_trims import seat_predicate
from wuling_config import BASE, CATALOG, ERRORS, fetch, lookup, state_and_page, unique


MODELS = {16: "五菱扬光", 334: "五菱扬光L", 331: "五菱扬光Pro", 278: "五菱宏光增程版"}
URLS = {key: f"{BASE}/carDetail?id={key}" for key in MODELS}
PRICE = "官方指导价（元）"
BUCKETS = ("eligible", "pending", "excluded")


def read_model(key, page, state):
    """Compare every used row, in order, with this vehicle's directory matrix."""
    name = MODELS[key]
    detail_state, body = state_and_page(page, URLS[key], name)
    car, = [c for c in state if isinstance(c, dict) and "marketNaming" in c
            and lookup(state, c.get("id")) == key]
    meta = {k: lookup(state, car[k]) for k in ("marketNaming", "enableStatus", "isDelete",
            "isOnSale", "dynamicType", "minPrice", "maxPrice", "vehicleConfigDetails")}
    require(meta["marketNaming"] == name and meta["enableStatus"] == 1 and meta["isDelete"] == 0
            and type(meta["isOnSale"]) is int and meta["isOnSale"] in (0, 1))
    config = meta["vehicleConfigDetails"]
    require(lookup(state, config["vehicleId"]) == key)
    groups = json.loads(lookup(state, config["configDetails"]), object_pairs_hook=unique)
    fields = [(r["name"], r["value"]) for group in groups for r in group["value"]]
    header, = [c for c in detail_state if isinstance(c, dict)
               and {"marketNaming", "minPrice", "maxPrice"} <= c.keys()]
    require(lookup(detail_state, header["marketNaming"]) == name)
    html, = re.findall(r'<table class="config-table"[^>]*>(.*?)</table>', body, re.S)
    require(not re.search(r"<td\b[^>]*\b(?:colspan|rowspan)\b", html, re.I))
    grid, = tables("<table>" + html + "</table>")

    def row(label):
        visible, = [r[1:] for r in grid if r[0] == label]
        expected, = [values for field, values in fields if field == label]
        require(visible and isinstance(expected, list) and visible == [v.strip() for v in expected])
        return visible

    names, prices = row("车型"), row(PRICE)
    seat_field = "乘员数（人）" if key == 278 else "乘员数(人)"
    seats = row(seat_field)
    # The range extender has one empty trailing placeholder in BOTH header rows.
    # Do not delete blanks inside a row or pad a shorter passenger row.
    if key == 278 and names[-1] == prices[-1] == "" and len(names) == len(seats) + 1:
        names, prices = names[:-1], prices[:-1]
    require(meta["dynamicType"] == ("混合动力" if key == 278 else "纯电动力"))
    if key == 278:
        require(row("动力形式") == ["增程式插电混动动力"] * len(names)
                and all(n.startswith("增程式混动 ") for n in names))
    if key == 331:
        require(row("燃料形式") == ["纯电动"] * len(names))
    ranges = row("CLTC纯电续航里程（km）" if key in (278, 331) else "续航里程（km）")
    columns = []
    for index, (trim, price, capacity, km) in enumerate(zip(names, prices, seats, ranges, strict=True), 1):
        require(re.fullmatch(r"[1-9][0-9]{4,5}", price) and re.fullmatch(r"[1-9]", capacity))
        require(re.findall(r"([0-9]+)km", trim.lower()) == [km] and km.isdecimal())
        require(all(n == capacity for n in re.findall(r"([0-9]+)座", trim)))
        columns.append(dict(column=index, trim=trim, seats=int(capacity), yuan=int(price)))
    require(columns)
    limits = ("minPrice", "maxPrice")
    directory = [meta[k] for k in limits]
    detail = [lookup(detail_state, header[k]) for k in limits]
    amounts = [c["yuan"] for c in columns]
    reasons = []
    if meta["isOnSale"] != 1:
        reasons.append("目录在售标志非1，接单待核")
    if directory != detail or directory != [min(amounts), max(amounts)]:
        reasons.append(f"目录{directory}、详情{detail}、参数表{[min(amounts), max(amounts)]}价格范围不一致")
    return dict(power="增程" if key == 278 else "纯电", seat_field=seat_field,
                reasons=reasons, columns=columns)


def check(budget, seats=None, *, min_seats=None, allowed_seats=None):
    if type(budget) is not int or budget < 1:
        raise ValueError("预算须为正整数元")
    accepts = seat_predicate(seats, min_seats, allowed_seats)
    urls = [CATALOG, *URLS.values()]
    with ThreadPoolExecutor(max_workers=5) as pool:
        pages = dict(zip(urls, pool.map(fetch, urls)))
    checked = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    listing, error = pages[CATALOG]
    if not error:
        try:
            state, _ = state_and_page(listing, CATALOG, "五菱银标")
        except ERRORS:
            error = "目录待核"
    models = {}
    counts = dict.fromkeys(BUCKETS, 0)
    for key, name in MODELS.items():
        page, failure = pages[URLS[key]]
        item = models[name] = dict(source=URLS[key], status="unverified")
        if error or failure:
            item["reason"] = error or failure
            continue
        try:
            data = read_model(key, page, state)
        except ERRORS:
            item["reason"] = "车型、能源、价格或乘员列待核"
            continue
        columns = data.pop("columns")
        item.update(data, status="pending" if data["reasons"] else "ok")
        for bucket in BUCKETS:
            item[bucket] = []
        for col in columns:
            if not accepts(col["seats"]) or col["yuan"] > budget:
                bucket = "excluded"
                col["reasons"] = (["座位不符"] if not accepts(col["seats"]) else []) + (
                    ["超预算"] if col["yuan"] > budget else [])
            elif item["reasons"] or "营运" in col["trim"]:
                bucket = "pending"
                if "营运" in col["trim"]:
                    col["reasons"] = ["营运版用途及购买条件待核"]
            else:
                bucket = "eligible"
                col["balance"] = budget - col["yuan"]
            item[bucket].append(col)
            counts[bucket] += 1
        item["counts"] = {b: len(item[b]) for b in BUCKETS}
    failed = sum(item["status"] == "unverified" for item in models.values())
    return dict(status="unverified" if failed else "ok", checked_at=checked, directory=CATALOG,
                filters=dict(budget=budget, seats=seats, min_seats=min_seats, allowed_seats=allowed_seats),
                scope=f"仅所列车系。status=ok表示表格读取成功。按{PRICE}初筛，列号从首个版型算1，"
                      "同名必须带车系、列号和人数。pending不计入符合，非停售判断。"
                      "车辆用途、当地接单、选装及成交另核。",
                unverified_models=failed, counts=counts, models=models)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget", type=int, required=True)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--min-seats", type=int)
    choice.add_argument("--seats", type=int)
    choice.add_argument("--allowed-seats", nargs="+", type=int)
    try:
        report = check(**vars(parser.parse_args()))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    return int(report["status"] != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
