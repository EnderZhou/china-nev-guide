"""Review declared source fields and plan WorkBuddy cases. No installation or publishing."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from functools import partial
from http.client import HTTPException
import json
from pathlib import Path
import re

from arcfox_lease import check_offer
from byd_order import check_order
from n90_review import check_config as check_n90_config
from plan_checks import case_targets, digest, ordered_cases, plan, text
from qq3_config import check_configs
from sales_rank import rankings

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "tests/iteration.json"
QQ3_TRIMS = {"qq3.share": "420分享版", "qq3.modern": "420摩登版"}
WULING = ("miniev", "xingguangs")
PASSENGER_KEY = "family.passenger"
PASSENGER_BUDGET = 999_999  # Upper bound of the reader's six-digit yuan field.
FAMILY_KEYS = {"family.seats", "family.jac", "family.sgmw", PASSENGER_KEY}
MARKET_KEYS = {"huajing.config": "华境S", "l7.plain": "山海L7 PLUS", "l7.new": "全新一代捷途山海L7 PLUS"}
LIVE_KEYS = set(QQ3_TRIMS) | FAMILY_KEYS | set(MARKET_KEYS) | {"g50.config", "haishi.config",
    "arcfox.offer", "xingyuan.config", "modely.offer", "sgmw.launch", "q05.config", "n90.config"} | {
    f"{series}.config" for series in WULING}


def check_store_card(city, store):
    from leapmotor_store import check_store, valid_report
    card = check_store(city, store)
    if not valid_report(card) or (card.get("city"), card.get("store")) != (city, store):
        return {"status": "unverified", "reason": "当轮没有可核对的同城同名门店卡片"}
    return card


def store_requests(cases):
    requests = {}
    for case in cases:
        ctx = case.get("context", {})
        key = ctx.get("store_input")
        if key is None:
            continue
        location = ctx.get("region"), ctx.get("store")
        if (not isinstance(key, str) or not re.fullmatch(r"store\.[a-z0-9-]+", key)
                or key not in case["depends"] or any(not isinstance(x, str) or not x.strip() for x in location)
                or requests.setdefault(key, location) != location):
            raise ValueError("同一门店来源须绑定唯一的城市和门店全称，并列为题目依赖")
    return requests


def check_q05_config():
    from q05_config import check_config, valid_report
    item = check_config()
    if item.get("status") == "ok" and not valid_report(item):
        return {"status": "unverified", "reason": "车型、版型列或配置图例不一致"}
    return item


def check_wuling_config(series):
    from wuling_config import check_config
    return check_config(series)


def check_family_seats():
    from family_seats import check_family
    return check_family()


def check_wuling_passenger():
    from wuling_passenger import check
    return check(PASSENGER_BUDGET, min_seats=1)


def check_market_seats(series):
    from market_seats import check
    return check(PASSENGER_BUDGET, min_seats=1, series=series)


def check_sgmw_launch():
    from wuling_config import check_launch
    return check_launch()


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
        elif name in ("workbuddy-market.json", "expert-config.json"):
            # Invocation and expert card text can change natural triggering.
            content = json.loads(content)
            del content["version"]
        parts.append([name, content])
    return digest(parts)


def sales_digest(board):
    """Include the full source ranking, independent of page or row order."""
    rows = sorted(board["rows"], key=lambda row: (row["rank"], str(row["series_id"])))
    return digest(dict(board, rows=rows))


def source_summary(item):
    """Use the same source + payload hash contract as the BYD field reader."""
    if not isinstance(item, dict):
        return {"status": "unverified", "reason": "本轮缺少对应的车型或方案"}
    meta = {k: item[k] for k in ("source", "checked_at", "status") if k in item}
    # Do not remove effective dates inside notes or quoted offer conditions.
    # Reader guidance has its own revision. It is not manufacturer evidence.
    payload = {k: v for k, v in item.items() if k not in meta and k not in ("reason", "sha256", "interpretation")}
    if "appointment_status" in item or "service_contact_listed" in item:
        from leapmotor_store import valid_report
        if not valid_report(item):
            return dict(meta, status="unverified", reason="门店卡片字段或受理状态待核")
        # Hash only observed fields. A reader's guidance and limits can change independently.
        payload = {key: item[key] for key in ("city", "store", "labels",
                   "sales_contact_listed", "service_contact_listed")}
        meta["card"] = {key: item[key] for key in ("labels", "sales_contact_listed",
                        "service_contact_listed", "service_status", "appointment_status")}
    # A verified trim table is not a verified order. Keep the secondary source's
    # status visible without copying prices or offer text into the report.
    for part in ("order", "promo", "catalog"):
        if isinstance(item.get(part), dict):
            meta[part] = {k: item[part][k] for k in ("source", "status") if k in item[part]}
    if item.get("status") != "ok" or not item.get("source") or not payload:
        return dict(meta, status="unverified", reason=item.get("reason", "本轮字段待核"))
    return dict(meta, sha256=digest(payload))


def _jac_rows(rows, require_options):
    # The manufacturer reader admits four catalogue columns, with one price
    # and a shared mandatory seat fee for the two supported layouts.
    columns = {f"5/6/7座{name}版" for name in ("家享", "家兴", "家和", "家悦")}
    pairs = {(col, seat) for col in columns for seat in (6, 7)}
    grouped, fees = {}, set()
    for row in rows:
        col, seat, fee = row["column"], row["seats"], row["fee"]
        if (type(seat) is not int or (col, seat) not in pairs or row["trim"] != f"{col[6:]} {seat}座"
                or row["power"] != "插混" or row["label"] != "参数表价格"
                or row["seat_field"] != "座位数" or row["seat_cell"] != str(seat)
                or type(fee) is not int or fee <= 0):
            return False
        pairs.remove((col, seat))
        fees.add(fee)
        if require_options:
            marks = row["equipment"]
            options = ("全景天窗", "感应电动尾门", "副驾电动座椅")
            package = marks["选装包"]
            if (package not in ("无", *options)
                    or any(marks[k] not in ("●", "○", "—") for k in options)
                    or {k for k in options if marks[k] == "○"} != (set() if package == "无" else {package})):
                return False
        identity = (row["base"], row.get("equipment"))
        if grouped.setdefault(col, identity) != identity:
            return False
    return not pairs and len(fees) == 1


def _sgmw_row(car_id, row):
    trim, seat, cell = row["trim"], row["seats"], row["seat_cell"]
    if row["column"] != trim or (seat is not None and type(seat) is not int):
        return False
    if car_id == 265:
        # A mixed capacity is meaningful evidence of an unresolved seat price.
        return (row["label"] == "官方指导价（元）" and row["seat_field"] == "乘员数（人）"
                and row["power"] == "纯电" and trim.startswith("纯电版 ")
                and re.fullmatch(r"[1-9](?:，[1-9])*", cell)
                and seat == (int(cell) if cell.isdecimal() else None))
    return (row["label"] == "上市指导价" and row["seat_field"] == "车身结构"
            and type(seat) is int and 1 <= seat <= 9 and cell in (f"5门{seat}座SUV", f"5门{seat}座MPV")
            and (seat == 6 and row["power"] == "插混" if car_id == 328
                 else row["power"] in ("纯电", "插混") and trim.startswith(row["power"] + " ")))


def _passenger_model(car_id, item):
    """Use the original column, never the potentially duplicated trim name, as the join key."""
    from family_seats import declared_seats
    from wuling_passenger import BUCKETS, URLS, valid_brakes, package_info
    reasons = item["reasons"]
    if (item["source"] != URLS[car_id] or item["power"] != ("增程" if car_id == 278 else "纯电")
            or item["seat_field"] != ("乘员数（人）" if car_id == 278 else "乘员数(人)")
            or not isinstance(reasons, list) or any(not isinstance(s, str) or not s.strip() for s in reasons)
            or item["status"] != ("pending" if reasons else "ok")
            or any(not isinstance(item[b], list) or type(item["counts"][b]) is not int
                   or len(item[b]) != item["counts"][b] for b in BUCKETS) or item["excluded"]):
        raise ValueError
    columns = {}
    for bucket in ("eligible", "pending"):
        for row in item[bucket]:
            index, name, seats, yuan = (row[k] for k in ("column", "trim", "seats", "yuan"))
            if (type(index) is not int or index in columns or not isinstance(name, str) or not name.strip()
                    or not valid_brakes(car_id, row["brakes"])
                    or type(seats) is not int or not 1 <= seats <= 9
                    or type(yuan) is not int or not 10_000 <= yuan <= PASSENGER_BUDGET
                    or len(re.findall(r"[0-9]+km", name.lower())) != 1
                    or declared_seats(name) - {str(seats)}
                    or (car_id == 278 and not name.startswith("增程式混动 "))
                    or (bucket == "pending") != bool(reasons or "营运" in name)):
                raise ValueError
            bundle = row["package"]
            if bundle is not None:
                if (car_id != 16 or digest(bundle) != digest(
                        package_info(row, bundle["label"], bundle["note"], PASSENGER_BUDGET))):
                    raise ValueError
                bundle = package_info(row, bundle["label"], bundle["note"])
            columns[index] = dict(column=index, trim=name, seats=seats, yuan=yuan, status=bucket,
                                  brakes=row["brakes"], package=bundle)
    if (not columns or set(columns) != set(range(1, len(columns) + 1))
            or sum(c["package"] is not None for c in columns.values()) > 1):
        raise ValueError
    return dict(source=item["source"], power=item["power"], seat_field=item["seat_field"],
                reasons=sorted(reasons), columns=[columns[i] for i in sorted(columns)])


def passenger_summary(report):
    """An observed sales flag or price conflict is evidence. A failed read is not."""
    from wuling_passenger import BUCKETS, CATALOG, MODELS, PRICE
    checked = report.get("checked_at") if isinstance(report, dict) else None
    failed = dict(status="unverified", source=CATALOG, reason="五菱乘员表、目录或同列依据不完整")
    if isinstance(checked, str):
        failed["checked_at"] = checked
    try:
        if (not datetime.fromisoformat(checked).tzinfo or report["directory"] != CATALOG
                or report["status"] != "ok" or type(report["unverified_models"]) is not int
                or report["unverified_models"] != 0 or set(report["models"]) != set(MODELS.values())
                or report["filters"] != dict(budget=PASSENGER_BUDGET, seats=None, min_seats=1, allowed_seats=None)):
            return failed
        models = {name: _passenger_model(key, report["models"][name]) for key, name in MODELS.items()}
        if any(type(report["counts"][b]) is not int
               or report["counts"][b] != sum(len(m[b]) for m in report["models"].values()) for b in BUCKETS):
            return failed
        result = source_summary(dict(status="ok", source=CATALOG, checked_at=checked, price_field=PRICE,
                                     models=models))
        result["pending_models"] = [name for name, item in models.items() if item["reasons"]]
        result["pending_columns"] = report["counts"]["pending"]
        return result
    except (AttributeError, TypeError, KeyError, ValueError):
        return failed


def family_summary(report, key, vehicles=None):
    """Summarize one manufacturer from the shared fetch, or preserve the legacy seat digest."""
    from family_seats import CATALOG, JAC, JAC_MODELS, SGMW, URLS
    if key not in FAMILY_KEYS:
        raise ValueError("未知多座车型核对项")
    if key == PASSENGER_KEY:
        return passenger_summary(report)
    source = JAC if key == "family.jac" else CATALOG
    checked = report.get("checked_at") if isinstance(report, dict) else None
    pending = dict(status="unverified", source=source, reason="车型、版型、来源或对应配置字段不完整")
    if isinstance(checked, str):
        pending["checked_at"] = checked
    try:
        if not datetime.fromisoformat(checked).tzinfo:
            return pending
        models = {}
        expected = {} if key == "family.jac" else dict(SGMW)
        if key != "family.sgmw":
            expected[None] = "江淮X8 E家"
        for car_id, name in expected.items():
            item = report["models"][name]
            brand, url, directory = ("五菱", URLS[car_id], CATALOG) if car_id else ("江淮", JAC, JAC_MODELS)
            if (item["status"] != "ok" or item["brand"] != brand or item["source"] != url
                    or item["directory"] != directory):
                return pending
            rows = item["trims"]
            if not isinstance(rows, list) or not rows or any(
                    type(r["base"]) is not int or r["base"] <= 0 or not isinstance(r["trim"], str)
                    or not r["trim"].strip() for r in rows):
                return pending
            names = {r["trim"] for r in rows}
            if len(names) != len(rows) or any(not names.issuperset(v.get("trims", []))
                    for v in (vehicles or {}).values() if v.get("brand") == brand and v.get("model") == name):
                return pending
            if car_id:
                if not all(_sgmw_row(car_id, row) for row in rows):
                    return pending
            elif not _jac_rows(rows, require_options=key == "family.jac"):
                return pending
            models[name] = item
        if key == "family.seats":
            return source_summary(report) if report["source"] == CATALOG else pending
        return source_summary(dict(status="ok", checked_at=checked, source=source, models=models))
    except (AttributeError, TypeError, KeyError, ValueError):
        return pending


def check_haishi_config():
    from review_byd_config import check_config
    return check_config()


def haishi_summary(config, order):
    """Bind the rendered factory option to both named order rows, independent of viewport."""
    from review_byd_config import SOURCE, TARGETS, FEATURE, compare
    fail = dict(status="unverified", source=SOURCE, reason="未核全具名列、选装标记、脚注和原厂订购行")
    try:
        fail["checked_at"] = config["checked_at"]
        report = compare(config, order)
        names = config["trims"]
        amount = config["surcharge_yuan"]
        if (report["status"] != "ok" or not datetime.fromisoformat(config["checked_at"]).tzinfo
                or set(names) != set(TARGETS) or type(amount) is not int or amount <= 0
                or config["feature"] != FEATURE or config["legend"] != {"○": "可选装"}
                or config["includes"] != "智能座舱高阶版 DiLink 150"
                or config["notes"] != {"legend": 1, "option": 7, "applicable_from": 12}
                or not re.fullmatch(r"20[0-9]{2}-(?:0[1-9]|1[0-2])", config["applicable_from"])
                or config["columns"] not in (2, 4) or config["section"] != "DiPilot辅助驾驶"):
            return fail
        stamps = {}
        for key in ("model", "price"):
            item = order[key]
            if item["sha256"] != digest(item["value"]) or not datetime.fromisoformat(item["checked_at"]).tzinfo:
                return fail
            stamps[key] = item["sha256"]
        positions = set()
        for row in names.values():
            n = row["column"]
            if (type(n) is not int or n in positions or not 1 <= n <= config["columns"]
                    or row["symbol"] != "○" or row["option"] != "可选装"
                    or type(row["retail_yuan"]) is not int or row["retail_yuan"] <= amount
                    or type(row["suggested_with_option_yuan"]) is not int
                    or row["retail_yuan"] + amount != row["suggested_with_option_yuan"]):
                return fail
            positions.add(n)
        content = {k: config[k] for k in ("source", "title", "section", "feature", "legend", "notes",
                                           "includes", "surcharge_yuan", "applicable_from")}
        content["trims"] = {name: {k: v for k, v in row.items() if k != "column"} for name, row in names.items()}
        field_rows = []
        for name, spec in names.items():
            for kind, price_field in (("base", "retail_yuan"), ("option", "suggested_with_option_yuan")):
                selected = kind == "option"
                field_rows.append(dict(
                    series="76", trim="EV " + name + ("（天神之眼B）" if selected else ""),
                    power="纯电", year_model=2026, region="中国大陆",
                    source=SOURCE, position=f"第{spec['column']}列、辅助驾驶行、脚注7",
                    price_source=order["price"]["source"],
                    attrId=report["comparison"][name][kind]["attrId"],
                    price_yuan=spec[price_field], price_label="整车订购列价",
                    option=config["feature"], option_selected=selected, order_status="unverified"))
        return dict(status="ok", source=SOURCE, checked_at=config["checked_at"], trims=names,
                    verified_fields=field_rows,
                    comparison=report["comparison"], surcharge_yuan=amount, notes=config["notes"],
                    includes=config["includes"], applicable_from=config["applicable_from"],
                    sha256=digest([content, stamps, report["comparison"]]))
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        return fail


def check_g50():
    from g50_config import check
    return check(PASSENGER_BUDGET)


def g50_summary(report, *, requested=()):
    """Recompute the complete source digest and verify exactly the named rows shown."""
    from g50_config import SOURCE, SOURCES, SHEETS, UNPRICED, ORDER_NOTE, DETAIL
    failed = dict(status="unverified", source=SOURCE, reason="本轮大通官网目录、版型范围或配置附件待核")
    try:
        failed["checked_at"] = report["checked_at"]
        if (not datetime.fromisoformat(report["checked_at"]).tzinfo or report["status"] != "ok"
                or report["source"] != SOURCE or report["sources"] != SOURCES
                or report["order_status"] != "unverified" or report["order_note"] != ORDER_NOTE
                or report["pending"] != {} or report["only"] != list(requested)
                or len(set(requested)) != len(requested)
                or type(report["budget_yuan"]) is not int or report["budget_yuan"] <= 0):
            return failed
        expected, unpriced = {}, {}

        def describe(layout):
            return "+".join(map(str, layout)) + f"（{sum(layout)}座）"

        for url, _, cols in SHEETS.values():
            for name, price, optional, position, code in cols:
                if name in expected or name in unpriced:
                    return failed
                layouts = [[2, 3, 2]] if optional else []
                if code is not None or price is None:
                    layouts.append([2, 3])
                choices = [dict(layout=layout, seats=sum(layout)) for layout in layouts]
                seat_text = "标配 " + describe([2, 2, 3]) + "，"
                seat_text += ("可选 " + "、".join(map(describe, layouts))) if layouts else "其他布局待核"
                item = dict(trim=name, power="插混", seats=7, layout=[2, 2, 3], options=choices,
                            seat_text=seat_text, optional_layout=layouts[0] if layouts else None,
                            optional_seats=sum(layouts[0]) if layouts else None, option_net_yuan=None,
                            price_yuan=price, source=url, position=position)
                if price is None:
                    label, raw, reason = UNPRICED[name]
                    unpriced[name] = dict(item, price_label=label, price_text=raw, reason=reason, balance_yuan=None)
                else:
                    label = "官方指导价" if code else "厂商指导价" if name == "臻享版" else "售价"
                    expected[name] = dict(item, price_label=label, balance_yuan=report["budget_yuan"]-price)
        selected = set(requested) or (expected.keys() | unpriced.keys())
        if selected - expected.keys() - unpriced.keys():
            return failed
        for key, reference in (("rows", expected), ("unpriced", unpriced)):
            rows = report[key]
            visible = {k: v for k, v in reference.items() if k in selected}
            if (not isinstance(rows, list) or len(rows) != len(visible)
                    or digest({row["trim"]: row for row in rows}) != digest(visible)):
                return failed
        for item in expected.values():
            del item["balance_yuan"]
        files = {url: sha for url, sha, _ in SHEETS.values()}
        signature = digest([SOURCES, files, expected, unpriced])
        if signature != report["verified_sha256"]:
            return failed
        field_rows = []
        for name in sorted(selected):
            column = (expected | unpriced)[name]
            item = dict(series="479", trim=name, power="插混", year_model=None, region="中国大陆",
                        source=column["source"], position=column["position"], seats=column["seats"],
                        layout=column["layout"], optional_layouts=column["options"], order_status="unverified")
            if name in expected:
                item.update(price_yuan=column["price_yuan"], price_label=column["price_label"])
            else:
                item.update(price_yuan=None, price_pending=column["reason"])
            if name in ("领航版", "旗舰版"):
                item.update(option_source=DETAIL)
            field_rows.append(item)
        return dict(status="ok", checked_at=report["checked_at"], source=SOURCE, sources=SOURCES,
                    verified_fields=field_rows, attachments=files, trim_count=len(selected), priced_count=len(selected & expected.keys()),
                    unpriced_trims=sorted(selected & unpriced.keys()), order_status="unverified",
                    only=list(requested), sha256=signature)
    except (KeyError, TypeError, AttributeError, ValueError):
        return failed


def market_summary(report, key):
    """Digest one entry's full ordered manufacturer table, never the user's shortlist."""
    from family_seats import declared_seats
    from market_seats import CONFIG, DETAIL, DIRECTORY, HOME, HUA, L7, ROUTES
    if key not in MARKET_KEYS:
        raise ValueError("未知华境或捷途配置入口")
    title = MARKET_KEYS[key]
    if title == HUA:
        urls = [DIRECTORY, DETAIL]
    else:
        code = L7[title][0]
        urls = [HOME, HOME + "vehicles/" + code + "/", ROUTES, CONFIG + code]
    checked = report.get("checked_at") if isinstance(report, dict) else None
    failed = dict(status="unverified", source=urls[1], reason="该入口的目录、版型列或同列配置待核")
    if isinstance(checked, str):
        failed["checked_at"] = checked
    try:
        item = report["verified"][title]
        rows = item["rows"]
        if (not datetime.fromisoformat(checked).tzinfo or report["status"] not in ("ok", "partial")
                or not isinstance(report["pending"], dict) or title in report["pending"]
                or item["sources"] != urls or item["power"] != "插混"
                or not isinstance(item["position"], str) or not item["position"].strip()
                or report["columns"][:3] != ["版型（官网原序）", "座位数", "指导价元"]
                or not isinstance(rows, list) or len(rows) != 10):
            return failed
        names, columns = set(), []
        for row in rows:
            name, seats, price, _, _ = row
            if (not isinstance(row, list) or not isinstance(name, str) or name in names
                    or type(seats) is not int or seats not in ((5, 6) if title == HUA else (5, 7))
                    or declared_seats(name) != {str(seats)}
                    or type(price) is not int or not 10_000 <= price <= 999_999):
                return failed
            names.add(name)
            columns.append([name, seats, price])
        evidence = dict(sources=urls, position=item["position"], power=item["power"])
        return dict(status="ok", source=urls[1], checked_at=checked, **evidence, trim_count=len(columns),
                    sha256=digest(dict(evidence, title=title, rows=columns)))
    except (KeyError, TypeError, ValueError):
        return failed


def refresh_sources(data, *, current_orders=None):
    products = data.get("products", {})
    inputs = data["inputs"]
    live = data.get("live_inputs", [])
    stores = store_requests(data.get("cases", []))
    allowed = LIVE_KEYS | set(stores)
    if (not isinstance(live, list) or any(not isinstance(k, str) or k not in allowed or k not in inputs
                                          for k in live) or len(set(live)) != len(live)):
        raise ValueError("live_inputs 只接受已登记且不重复的官网核对项")
    needed = {dep for case in data.get("cases", []) for dep in case.get("depends", [])
              if isinstance(dep, str) and dep.startswith("store.")}
    if not needed == set(stores) == {key for key in live if key.startswith("store.")}:
        raise ValueError("门店依赖、城市分店和每轮回访项必须一一对应")
    if not isinstance(products, dict) or any(
            not isinstance(code, str) or not re.fullmatch("[1-9][0-9]*", code)
            or not isinstance(name, str) or not name.strip() for code, name in products.items()):
        raise ValueError("商品需要正整数编号和官网全称")
    for key in inputs:
        product, _, field = key.partition(".")
        if product.isdecimal() and (product not in products or field not in ("model", "price", "terms", "stock")):
            raise ValueError(f"未登记商品或字段 {key}")

    if "haishi.config" in live and products.get("10041") != "2026款海狮06EV":
        raise ValueError("参数表须与同一商品的当轮订购行交叉核对")
    result = {}
    by_product = {}
    readers = {"haishi": check_haishi_config, "g50": check_g50, "n90": check_n90_config, "q05": check_q05_config, "qq3": check_configs, "arcfox": check_offer,
               "xingyuan": check_xingyuan_config, "modely": check_modely_offer,
               "sgmw": check_sgmw_launch, "family": check_family_seats, PASSENGER_KEY: check_wuling_passenger}
    readers.update({key: partial(check_wuling_config, key) for key in WULING})
    readers.update({key: partial(check_store_card, *store) for key, store in stores.items()})
    requested = {key: key if key in readers else key.partition(".")[0] for key in live}
    market = set(live).intersection(MARKET_KEYS)
    if market:
        series = {key.partition(".")[0] for key in market}
        readers["market"] = partial(check_market_seats, series.pop() if len(series) == 1 else "all")
        requested.update(dict.fromkeys(market, "market"))
    with ThreadPoolExecutor(max_workers=len(readers)) as pool:
        # One fetch per reader, even when two QQ3 trims or both entries need it.
        jobs = {name: pool.submit(readers[name]) for name in set(requested.values())}
        # Each product already fetches two pages. Bound simultaneous product checks.
        with ThreadPoolExecutor(max_workers=2) as orders:
            pending = {pid: orders.submit(check_order, pid, name) for pid, name in products.items()}
            for product, task in pending.items():
                try:
                    fields = task.result()
                except (OSError, HTTPException, ValueError, KeyError, TypeError):
                    fields = {}
                by_product[product] = fields
                if current_orders is not None:
                    current_orders[product] = fields
                for field in ("model", "price", "terms", "stock"):
                    evidence = fields.get(field, {"status": "unverified", "reason": "该商品字段未返回"})
                    result[f"{product}.{field}"] = {k: v for k, v in evidence.items() if k != "value"}
        for key in live:
            try:
                item = jobs[requested[key]].result()
                if key in QQ3_TRIMS:
                    item = item.get(QQ3_TRIMS[key]) if isinstance(item, dict) else None
                if key == "haishi.config":
                    result[key] = haishi_summary(item, by_product["10041"])
                elif key == "g50.config":
                    result[key] = g50_summary(item)
                elif key in MARKET_KEYS:
                    result[key] = market_summary(item, key)
                elif key in FAMILY_KEYS:
                    result[key] = family_summary(item, key, data.get("vehicles"))
                else:
                    result[key] = source_summary(item)
            except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
                result[key] = {"status": "unverified", "reason": f"读取失败（{type(exc).__name__}）"}
    return result


def deadline_review(data, report):
    """Flag lapsed and next-week dependencies without refreshing sources or changing the plan."""
    today = date.fromisoformat(report["date"])
    through = today + timedelta(days=7)
    sources = report["sources"]
    automatic = set(data.get("live_inputs", []))
    automatic.update(f"{code}.{field}" for code in data.get("products", {})
                     for field in ("model", "price", "terms", "stock"))

    def refresh_status(key):
        if key not in automatic:
            return "manual"
        if report["mode"] == "offline":
            return "offline"
        item = sources.get(key, {})
        if item.get("status") != "ok" or not text(item.get("source")) or not text(item.get("sha256")):
            return "unverified"
        observed = digest([item["source"], item["sha256"]])
        return "matched" if observed == data["inputs"][key] else "changed"

    fields = {}
    dates = sorted((date.fromisoformat(value), key) for key, value in data.get("valid_through", {}).items())
    for expiry, key in dates:
        if expiry <= through:
            fields[key] = dict(valid_through=expiry.isoformat(), days_left=(expiry - today).days,
                               expired=expiry < today, refresh=refresh_status(key), cases=[])
    affected = {}
    for case in ordered_cases(data["cases"]):
        keys = fields.keys() & set(case["depends"])
        if "parent_case" in case:
            keys.update(affected[case["parent_case"]])
        affected[case["id"]] = keys
        for key in keys:
            fields[key]["cases"].append(case["id"])
    count = sum(bool(keys) for keys in affected.values())
    return dict(date=report["date"], through=through.isoformat(), mode=report["mode"],
                ledger_sha256=report["ledger_sha256"], sources_sha256=digest(sources),
                scope="含已过期及未来七天内到期的登记字段和依赖追问。回访匹配不延长有效期。",
                fields=fields, case_count=count, cell_count=count * len(data["entries"]))


def inspect_batch(data, refresh=False, sales=None, top=20, today=None, *, catalog=False):
    if data.get("catalogs", []) not in ([], ["byd.cn"]):
        raise ValueError("未知的车企目录，不能静默跳过")
    ledger = deepcopy(data)
    ledger_sha256 = digest(ledger)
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
              "ledger_sha256": ledger_sha256,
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
        tracked = set()
        for case in ledger["cases"]:
            ids = [str(t["series"]) for t in case_targets(case)]
            tracked.update(ids)
            # Open questions have no rank. Preserve their explicit queue priority.
            if ids:
                case["priority"] = min(index.get(key, unranked) for key in ids)
        report["sales"] = {k: sales[k] for k in ("source", "year", "month", "sale_type")}
        report["sales"]["sha256"] = sales_digest(sales)
        report["sales"]["not_in_ledger"] = [row for row in rows[:top] if str(row["series_id"]) not in tracked]
    if refresh:
        current_orders = {}
        report["sources"] = (refresh_sources(data, current_orders=current_orders) if catalog
                             else refresh_sources(data))
        # A partial refresh may deliberately exclude a page. Its old hash cannot
        # certify a dependent answer in the current run, including follow-ups.
        required = {k for case in ledger["cases"] for k in case["depends"] if k in LIVE_KEYS}
        for key in required - report["sources"].keys():
            if key not in before:
                raise ValueError(f"未登记的官网依赖 {key}")
            current[key] = None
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
    report["deadline_review"] = deadline_review(data, report)
    if refresh and catalog and "byd.cn" in data.get("catalogs", []):
        from byd_catalog import audit_catalog
        passed = {(cell["case"], cell["entry"]) for cell in report["plan"]["passed"]}
        report["byd_catalog"] = audit_catalog(data.get("products", {}), current_orders, data["cases"], passed)
        report["byd_catalog"]["ledger_sha256"] = ledger_sha256
        report["byd_catalog"]["sources_sha256"] = digest(report["sources"])
        report["byd_catalog"]["plan_sha256"] = digest(report["plan"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="回访已登记的车企配置、订单与权益")
    parser.add_argument("--sales", nargs=2, type=int, metavar=("YEAR", "MONTH"))
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--audit-output", type=Path, help="用本次月榜、官网回访和计划同时写出市场清单")
    args = parser.parse_args()
    if args.top < 1 or (args.sales and not 1 <= args.sales[1] <= 12):
        parser.error("核实月份和查询范围")
    if args.audit_output and not args.sales:
        parser.error("--audit-output 须同时指定 --sales 年 月")
    if args.audit_output and args.audit_output.resolve() == LEDGER.resolve():
        parser.error("市场清单不能覆盖回归登记表")
    try:
        board = rankings(*args.sales) if args.sales else None
        if args.sales and (board["year"], board["month"]) != tuple(args.sales):
            raise ValueError("榜单年月与请求不一致")
        data = json.loads(LEDGER.read_text(encoding="utf-8"))
        result = inspect_batch(data, args.refresh, board, args.top, catalog=bool(args.audit_output))
        if args.audit_output:
            from market_audit import from_review, write_audit
            write_audit(args.audit_output, from_review(data, board, result))
    except (ValueError, TypeError, KeyError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["changes"] or result["changed_entries"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
