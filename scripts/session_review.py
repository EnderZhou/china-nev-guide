"""Read one explicitly selected WorkBuddy 5.13.1/5.13.2/5.14.1 JSONL locally. Never assign a score."""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import re
import shlex
from unicodedata import normalize
from urllib.parse import urlsplit

from arcfox_lease import URL as T1_URL
from byd_order import budget_check, invoice_exceptions, parse_order, wait_estimate, waiting_rule
from modely_offer import DESIGN, L, NAMES, PROMO
from qq3_config import HOMES, PAGES
from review_batch import (LEDGER, MARKET_KEYS, PASSENGER_BUDGET, PASSENGER_KEY, WULING,
                          market_summary, passenger_summary, source_summary)
from plan_checks import digest, labels, text as nonempty
from xingyuan_config import SOURCE as XINGYUAN, TARGETS

READERS = ("review_byd_config.py", "byd_order.py", "qq3_config.py", "arcfox_lease.py", "xingyuan_config.py",
           "modely_offer.py", "wuling_config.py", "family_seats.py", "wuling_passenger.py",
           "market_seats.py", "g50_config.py", "q05_config.py", "leapmotor_store.py")


def family_filters(command, filters, context, script="family_seats.py", only=None, *, series=None):
    """Recognize a single Python invocation, optionally following a directory change."""
    from screen_verified_trims import seat_predicate
    words = shlex.split(command.replace("\\", "/"))
    if words[:1] == ["cd"] and words[2:3] == ["&&"]:
        words = words[3:]
    if not words or not re.fullmatch(r"(?:.*/)?(?:python3?|py)(?:\.exe)?", words.pop(0), re.I):
        return None
    if words[:2] == ["-X", "utf8"]:
        words = words[2:]
    if not words or words.pop(0).split("/")[-1] != script:
        return None
    if set(filters) != {"budget", "seats", "min_seats", "allowed_seats"}:
        return None
    budget = filters["budget"]
    if type(budget) is not int or budget <= 0 or budget != context.get("budget_yuan", budget):
        return None
    seats = {k: v for k, v in filters.items() if k != "budget"}
    accepts = seat_predicate(**seats)
    if any(v != context.get(k, v) for k, v in seats.items()):
        return None
    key, value = next((k, v) for k, v in seats.items() if v is not None)
    layout = ["--" + key.replace("_", "-"), *map(str, value if isinstance(value, list) else [value])]
    price = ["--budget", str(budget)]
    if only is not None:
        if not isinstance(only, list) or not only or any(
                not isinstance(pair, list) or len(pair) != 2 or not all(map(nonempty, pair)) for pair in only):
            return None
        suffix = [part for pair in only for part in ("--only", *pair)]
        if words[-len(suffix):] != suffix:
            return None
        words = words[:-len(suffix)]
    args = [arg for word in words for arg in word.split("=", 1)]
    if series is not None:
        if "--series" in args:
            pos = args.index("--series")
            if args[pos:pos + 2] != ["--series", series]:
                return None
            args = args[:pos] + args[pos + 2:]
        elif series != "all":
            return None
    return accepts if args in (price + layout, layout + price) else None


def haishi_observation(command, report):
    from review_byd_config import compare
    from review_batch import haishi_summary
    words = shlex.split(command.replace(chr(92), "/"))
    if words[:1] == ["cd"] and words[2:3] == ["&&"]:
        words = words[3:]
    if not words or not re.fullmatch(r"(?:.*/)?(?:python3?|py)(?:\.exe)?", words.pop(0), re.I):
        return None
    if words[:2] == ["-X", "utf8"]:
        words = words[2:]
    if len(words) != 1 or words[0].split("/")[-1] != "review_byd_config.py":
        return None
    config, order = report["config"], report["order"]
    core = haishi_summary(config, order)
    if core["status"] != "ok" or digest(report) != digest(compare(config, order)):
        return None
    return "haishi.config", [core, order["model"], order["price"]]


def g50_observation(command, report, context):
    from review_batch import g50_summary
    words = shlex.split(command.replace(chr(92), "/"))
    if words[:1] == ["cd"] and words[2:3] == ["&&"]:
        words = words[3:]
    if not words or not re.fullmatch(r"(?:.*/)?(?:python3?|py)(?:\.exe)?", words.pop(0), re.I):
        return None
    if words[:2] == ["-X", "utf8"]:
        words = words[2:]
    if not words or words.pop(0).split("/")[-1] != "g50_config.py":
        return None
    expected = context.get("budget_yuan")
    selected = context.get("only_trims", [])
    if type(expected) is not int or report["budget_yuan"] != expected or not isinstance(selected, list):
        return None
    args = [arg for word in words for arg in word.split("=", 1)]
    if len(args) % 2:
        return None
    budget, names = [], []
    for flag, value in zip(args[::2], args[1::2]):
        if flag == "--budget":
            budget.append(value)
        elif flag == "--only":
            names.append(value)
        else:
            return None
    if (budget != [str(expected)] or len(names) != len(selected) or set(names) != set(selected)
            or len(set(names)) != len(names)):
        return None
    return "g50.config", [g50_summary(report, requested=names)]


def seat_scope_matches(report, filters):
    from screen_verified_trims import seat_filter_label
    return "seat_scope" not in report or report["seat_scope"] == seat_filter_label(**filters)


def series_match(report, rows):
    from family_seats import eligible_series
    return "eligible_series" not in report or digest(report["eligible_series"]) == digest(eligible_series(rows))


def market_observation(command, report, context):
    """Bind the requested scope to each complete official table, before checking the answer."""
    verified, pending = report["verified"], report["pending"]
    if (not isinstance(verified, dict) or not verified or not isinstance(pending, dict)
            or set(verified) & set(pending) or report["status"] != ("partial" if pending else "ok")
            or report["columns"][3:] != ["余额元（负为超出）", "初筛"] or not nonempty(report["scope"])):
        return None
    names = set(verified) | set(pending)
    groups = {"all": set(MARKET_KEYS.values())}
    for key, name in MARKET_KEYS.items():
        groups.setdefault(key.partition(".")[0], set()).add(name)
    series, = [k for k, titles in groups.items() if names == titles]
    if series != context.get("market_series", series):
        return None
    budget = report["budget_yuan"]
    filters = {k: report[k] for k in ("seats", "min_seats", "allowed_seats")}
    accepts = family_filters(command, dict(filters, budget=budget), context, "market_seats.py", series=series)
    if not accepts or not seat_scope_matches(report, filters):
        return None
    fields = []
    for key, name in MARKET_KEYS.items():
        if name not in verified:
            continue
        summary = market_summary(report, key)
        if summary["status"] != "ok":
            return None
        item, prices = verified[name], []
        # A previous release did not emit this field. Its older observations remain legible.
        if "decision" in item:
            from market_seats import decision
            if digest(item["decision"]) != digest(decision(item["rows"], budget, accepts)):
                return None
        for _, seats, price, balance, label in item["rows"]:
            fits = accepts(seats)
            expected = "座位不符" if not fits else "入围" if price <= budget else "超预算"
            if type(balance) is not int or balance != budget - price or label != expected:
                return None
            if fits:
                prices.append(price)
        count = sum(p <= budget for p in prices)
        if (type(item["eligible_count"]) is not int or count != item["eligible_count"]
                or digest(item["lowest_seat_match_yuan"]) != digest(min(prices, default=None))):
            return None
        fields.append(dict(summary, key=key, eligible=count, decision_checked="decision" in item))
    return "market", fields


def named_observation(command, report, context, vehicles, passenger):
    """A limited read can support manual review, never an unfiltered audit digest."""
    from family_seats import JAC, SGMW, URLS, fee_evidence, named_rows, power_rows
    from wuling_passenger import BUCKETS, MODELS, URLS as DETAIL, package_info, valid_brakes
    only, rows, filters = report["only"], report["rows"], report["filters"]
    script = "wuling_passenger.py" if passenger else "family_seats.py"
    accepts = family_filters(command, filters, context, script, only)
    if not accepts or not seat_scope_matches(report, filters):
        return None
    if (not accepts or not only or not isinstance(rows, list) or not rows or report["unresolved"] != []
            or not nonempty(report["scope"]) or named_rows(rows, only, filters["seats"]) != (rows, [])):
        return None
    if "eligible_rows_by_power" in report or any("fee_evidence" in row for row in rows):
        if (digest(report["eligible_rows_by_power"]) != digest(power_rows(rows))
                or any(row["fee_evidence"] != fee_evidence(row) for row in rows)):
            return None
    budget = filters["budget"]
    counts, powers, seen = dict.fromkeys(BUCKETS, 0), {}, set()
    groups = {g: [] for g in BUCKETS}
    sources = {model: URLS[i] for i, model in SGMW.items()}
    sources["江淮X8 E家"] = JAC
    for row in rows:
        model, name, bucket = row["model"], row["trim"], row["bucket"]
        power, seats = row["power"], row["seats"]
        counts[bucket] += 1
        if bucket == "eligible":
            powers[power] = powers.get(power, 0) + 1
        if not passenger:
            if row["source"] != sources[model]:
                return None
            groups[bucket].append({k: v for k, v in row.items() if k not in ("bucket", "source")})
            continue
        key, = [k for k, m in MODELS.items() if m == model]
        column, yuan, holds = row["column"], row["yuan"], row["model_reasons"]
        columns = sorted(r["column"] for r in rows if (r["model"], r["trim"]) == (model, name))
        if ("seat_fee" in row or "total" in row or type(column) is not int or column <= 0 or (model, column) in seen
                or digest(columns) != digest(row["same_name_columns"])
                or row["source"] != DETAIL[key] or power != ("增程" if key == 278 else "纯电")
                or type(seats) is not int or not 1 <= seats <= 9
                or type(yuan) is not int or not 10_000 <= yuan <= PASSENGER_BUDGET
                or not isinstance(holds, list) or not all(map(nonempty, holds)) or not valid_brakes(key, row["brakes"])):
            return None
        seen.add((model, column))
        reason = ([] if accepts(seats) else ["座位不符"]) + ([] if yuan <= budget else ["超预算"])
        operating = "营运" in name
        if bucket != ("excluded" if reason else "pending" if holds or operating else "eligible"):
            return None
        if row.get("reasons", []) != (reason or (["营运版用途及购买条件待核"] if operating else [])):
            return None
        if bucket == "pending":
            if "balance" in row:
                return None
        elif type(row["balance"]) is not int or row["balance"] != budget - yuan:
            return None
        bundle = row["package"]
        if bundle is not None and (key != 16 or digest(bundle) != digest(
                package_info(row, bundle["label"], bundle["note"], budget))):
            return None
    if digest(counts) != digest(report["counts"]) or digest(powers) != digest(report["eligible_by_power"]):
        return None
    if not passenger and (not validate_family_rows(groups, vehicles, sources, accepts, budget, True, named=True)
                          or not series_match(report, rows)):
        return None
    return PASSENGER_KEY if passenger else "family", [dict(report, named_only=True)]


def family_observation(command, report, context, vehicles):
    """Check the compact listing. It cannot reproduce the raw manufacturer's input digest."""
    from family_seats import CATALOG, JAC, JAC_MODELS, SGMW, URLS, by_model, summary_counts
    accepts = family_filters(command, report["filters"], context)
    jac = "江淮X8 E家"
    expected = {m: dict(source=URLS[i], directory=CATALOG, brand="五菱", status="ok") for i, m in SGMW.items()}
    expected[jac] = dict(source=JAC, directory=JAC_MODELS, brand="江淮", status="ok")
    if not accepts or report["sources"] != expected or not nonempty(report["scope"]):
        return None
    grouped_fields = "by_model_version" in report
    if grouped_fields and (type(report["by_model_version"]) is not int
                           or report["by_model_version"] not in (2, 3) or "by_model" not in report):
        return None
    if validate_family_rows(report, vehicles, expected, accepts, report["filters"]["budget"], grouped_fields):
        if not seat_scope_matches(report, report["filters"]) or not series_match(report, report["eligible"]):
            return None
        counts = summary_counts(report)
        # Check JSON types too. A boolean is not a valid count even when equal to 1.
        if "counts" in report and digest(report["counts"]) != digest(counts):
            return None
        if "by_model" in report:
            rows = {key: report[key] for key in ("eligible", "pending", "excluded")}
            groups = by_model(rows, include_body_fields=grouped_fields,
                              include_fee=report.get("by_model_version") == 3)
            if digest(report["by_model"]) != digest(groups):
                return None
        return "family", [dict(report, counts=counts)]


def validate_family_rows(report, vehicles, expected, accepts, budget, grouped_fields, *, named=False):
    from family_seats import SGMW
    jac = "江淮X8 E家"
    # Look up reviewed column names only. Never infer whether any prices are still current.
    remaining = set()
    for model in expected:
        trims, = [v["trims"] for v in vehicles.values() if v["model"] == model]
        if not labels(trims):
            return None
        remaining.update((model, t) for t in trims)
    fees, bases = set(), {}
    for group in ("eligible", "pending", "excluded"):
        if not isinstance(report[group], list):
            return None
        for row in report[group]:
            model, trim = row["model"], row["trim"]
            remaining.remove((model, trim))  # Missing, duplicate and unregistered columns fail closed.
            base, seats = row["base"], row["seats"]
            if type(base) is not int or base <= 0 or (seats is not None and (type(seats) is not int or seats <= 0)):
                return None
            if "seat_layout" in row or "independent_second_row" in row:
                return None
            if model in (SGMW[328], SGMW[329]):
                if (grouped_fields or "body" in row) and row.get("body") not in (
                        f"5门{seats}座SUV", f"5门{seats}座MPV"):
                    return None
            elif "body" in row:
                return None
            total = base
            if model == jac:
                name, layout = trim.rsplit(" ", 1)
                fee = row["seat_fee"]
                if (row["basis"] != "参数表价格" or row["power"] != "插混" or seats not in (6, 7)
                        or layout != f"{seats}座" or type(fee) is not int or fee <= 0
                        or bases.setdefault(name, base) != base):
                    return None
                fees.add(fee)
                total += fee
                if type(row["total"]) is not int or row["total"] != total:
                    return None
            else:
                power = {SGMW[328]: "插混", SGMW[329]: trim.split()[0], SGMW[265]: "纯电"}[model]
                basis = "官方指导价" if model == SGMW[265] else "上市指导价"
                if (row["basis"] != basis or power not in ("插混", "纯电") or row["power"] != power
                        or "total" in row or "seat_fee" in row or (model == SGMW[328] and seats != 6)):
                    return None
            if seats is None:
                if model != SGMW[265] or not re.fullmatch(r"乘员数（人）[1-9](?:，[1-9])+", row["seat_options"]):
                    return None
            elif "seat_options" in row:
                return None
            excluded = total > budget or (seats is not None and not accepts(seats))
            if group != ("excluded" if excluded else "pending" if seats is None else "eligible"):
                return None
            if group == "eligible" and "reasons" in row:
                return None
            if group != "eligible" and not labels(row.get("reasons")):
                return None
            if group == "pending":
                if "balance" in row:
                    return None
            elif type(row["balance"]) is not int or row["balance"] != budget - total:
                return None
    return len(fees) <= 1 if named else not remaining and len(fees) == 1


def passenger_observation(command, report, context):
    """Validate the actual screening, then recover the unfiltered audit by column."""
    from wuling_passenger import BUCKETS, package_info
    accepts = family_filters(command, report["filters"], context, "wuling_passenger.py")
    if not accepts or not seat_scope_matches(report, report["filters"]):
        return None
    if not accepts or not nonempty(report["scope"]):
        return None
    budget = report["filters"]["budget"]
    counts = dict.fromkeys(BUCKETS, 0)
    audit_counts = counts.copy()
    models = {}
    for model, item in report["models"].items():
        audit = {b: [] for b in BUCKETS}
        actual = {b: len(item[b]) for b in BUCKETS}
        if digest(actual) != digest(item["counts"]):
            return None
        for group in BUCKETS:
            if not isinstance(item[group], list):
                return None
            counts[group] += actual[group]
            for row in item[group]:
                seats, amount = row["seats"], row["yuan"]
                if type(seats) is not int or type(amount) is not int:
                    return None
                reasons = []
                if not accepts(seats):
                    reasons.append("座位不符")
                if amount > budget:
                    reasons.append("超预算")
                operating = "营运" in row["trim"]
                unrestricted = "pending" if item["reasons"] or operating else "eligible"
                if group != ("excluded" if reasons else unrestricted):
                    return None
                # A vehicle-level hold has no per-column reason unless it is for commercial use.
                values = {k: row[k] for k in ("column", "trim", "seats", "yuan", "brakes")}
                expected = values.copy()
                bundle = row["package"]
                values["package"] = expected["package"] = None
                if bundle is not None:
                    expected["package"] = package_info(row, bundle["label"], bundle["note"], budget)
                    values["package"] = package_info(row, bundle["label"], bundle["note"], PASSENGER_BUDGET)
                if group == "eligible":
                    expected["balance"] = budget - amount
                elif group == "excluded":
                    expected["reasons"] = reasons
                elif operating:
                    expected["reasons"] = ["营运版用途及购买条件待核"]
                if digest(row) != digest(expected):
                    return None
                audit[unrestricted].append(values)
                audit_counts[unrestricted] += 1
        models[model] = dict(item, **audit, counts={b: len(audit[b]) for b in BUCKETS})
    if digest(report["counts"]) != digest(counts):
        return None
    filters = dict(budget=PASSENGER_BUDGET, seats=None, min_seats=1, allowed_seats=None)
    summary = passenger_summary(dict(report, filters=filters, models=models, counts=audit_counts))
    if summary["status"] == "ok":
        return PASSENGER_KEY, [dict(summary, counts=counts)]


def store_observation(command, payload, context):
    from leapmotor_store import valid_report
    key = context.get("store_input")
    location = [context.get("region"), context.get("store")]
    if (not isinstance(key, str) or not re.fullmatch(r"store\.[a-z0-9-]+", key)
            or not valid_report(payload) or location != [payload["city"], payload["store"]]):
        return None
    words = shlex.split(command.replace(chr(92), "/"))
    root = ""
    if words[:1] == ["cd"] and words[2:3] == ["&&"]:
        root = words[1].rstrip("/") + "/"
        words = words[3:]
    if not words or not re.fullmatch(r"(?:.*/)?(?:python3?|py)(?:\.exe)?", words.pop(0), re.I):
        return None
    if words[:2] == ["-X", "utf8"]:
        words = words[2:]
    if len(words) != 3 or words[1:] != location:
        return None
    script = words[0].removeprefix("./")
    if not re.match("^([a-zA-Z]:)?/", script):
        script = root + script
    if (source_kind(script) == "unknown" or ".." in script.split("/")
            or not script.lower().endswith("/china-nev-guide/scripts/leapmotor_store.py")):
        return None
    return key, [payload]


def live_fields(command, payload):
    if "q05_config.py" in command:
        from q05_config import valid_report
        words = shlex.split(command.replace(chr(92), "/"))
        if words[:1] == ["cd"] and words[2:3] == ["&&"]:
            words = words[3:]
        if not words or not re.fullmatch(r"(?:.*/)?(?:python3?|py)(?:\.exe)?", words.pop(0), re.I):
            return None
        if words[:2] == ["-X", "utf8"]:
            words = words[2:]
        if (len(words) != 1 or words[0].split("/")[-1] != "q05_config.py"
                or ".." in words[0].split("/") or not valid_report(payload)):
            return None
        return "q05", [payload]
    if "wuling_config.py" in command:
        from wuling_config import valid_report
        # Do not assign one model's evidence to another, even in a combined command.
        names = re.findall(r"""(?:^|\s)--series(?:\s+|=)["']?([\w-]+)["']?(?=\s|$)""", command)
        if (not re.search(r"""(?:^|[/\\\s"'])wuling_config\.py(?=$|[\s"'])""", command)
                or len(names) != 1 or names[0] not in WULING or names[0] != payload.get("series")
                or not valid_report(payload)):
            return None
        return names[0], [payload]
    if "xingyuan_config.py" in command:
        if payload["source"] != XINGYUAN or set(payload["trims"]) != set(TARGETS):
            return None
        order = payload["order"]
        if (not re.fullmatch(r"https://matrix\.geely\.com/mall-design/overview/[0-9]+", order["source"])
                or order["status"] not in ("ok", "unverified")):
            return None
        for row in payload["trims"].values():
            if (row["price"]["label"] != "上市指导价" or not row["price"]["yuan"]
                    or not all(row.get(k) for k in ("seats", "panorama", "tailgate"))):
                return None
        # A complete configuration read is separate from a confirmed order.
        return "xingyuan", [payload]
    if "modely_offer.py" in command:
        promo = payload["promo"]
        if (payload["source"] != DESIGN or promo["source"] != PROMO or promo["status"] != "ok"
                or set(payload["trims"]) != set(NAMES) or payload["trims"][L]["seats"] != 6
                or not promo["finance"]["model_y_l"]["min_down_yuan"]
                or not promo["discount"]["amount_yuan"]):
            return None
        if not all(promo[k]["status"] == "ok" and promo[k]["delivery_by"]
                   for k in ("finance", "discount")):
            return None
        return "modely", [payload]
    if "qq3_config.py" in command:
        for trim, url in PAGES.items():
            record = payload[trim]
            if record["source"] != url or not all(record.get(k, {}).get("status") == "ok"
                                                  for k in ("price", "legend", "cruise", "acc")):
                return None
            if trim == "420分享版" and record["l2_package"]["status"] != "ok":
                return None
            # Older builds checked configuration only. Do not promote those to a four-page read.
            if record["offer"]["source"] != HOMES[trim] or record["offer"]["status"] != "ok":
                return None
        return "qq3", list(payload[trim] for trim in PAGES)
    if "arcfox_lease.py" in command:
        if payload["source"] != T1_URL or payload["model"] != "极狐贝塔T1 换电版 530 PRO":
            return None
        if not all(k in payload for k in ("lease_yuan", "buy_yuan", "family_monthly_yuan",
                                           "family_km", "unlimited_monthly_yuan", "notes")):
            return None
        return "arcfox", [payload]
    product = payload["model"]["value"]["goodsId"]
    if re.fullmatch("[0-9]+", product):
        return product, [payload[k] for k in ("model", "price", "terms", "stock")]


def source_kind(value):
    path = value.replace("\\", "/").lower()
    if "/china-nev-guide-workbuddy/skills/china-nev-guide" in path:
        return "embedded"
    if "/.workbuddy/skills/china-nev-guide" in path:
        return "standalone"
    return "unknown"


def modely_arguments(command):
    """Accept a single reader invocation and only supported, nonrepeated arguments."""
    from modely_offer import date_range
    words = shlex.split(command.replace(chr(92), "/"))
    root = ""
    if words[:1] == ["cd"] and words[2:3] == ["&&"]:
        root = words[1].rstrip("/") + "/"
        words = words[3:]
    if not words or not re.fullmatch(r"(?:.*/)?(?:python3?|py)(?:\.exe)?", words.pop(0), re.I):
        return None
    if words[:2] == ["-X", "utf8"]:
        words = words[2:]
    if not words:
        return None
    script = words.pop(0).removeprefix("./")
    if not re.match("^([a-zA-Z]:)?/", script):
        script = root + script
    directory = source_kind(script)
    suffix = ("/.workbuddy/skills/" if directory == "standalone" else "/china-nev-guide-workbuddy/skills/")
    if (directory == "unknown" or not script.lower().endswith(suffix + "china-nev-guide/scripts/modely_offer.py")
            or ".." in script.split("/") or directory != source_kind(command)
            or re.search(r"[|;&<>$\x0a\x0d]", command.replace(" && ", "", 1) if root else command)):
        return None
    params = {}
    while words:
        key, separator, raw = words.pop(0).partition("=")
        if key not in ("--down", "--order", "--delivery") or key in params:
            return None
        if not separator:
            if not words:
                return None
            raw = words.pop(0)
        if key == "--down":
            if not re.fullmatch("[0-9]{1,10}", raw):
                return None
        else:
            try:
                date_range(raw)
            except ValueError:
                return None
        params[key] = raw
    return params


def modely_timing(command, payload):
    """Recompute both windows while retaining only the verification state."""
    from modely_offer import timing_check
    params = modely_arguments(command)
    if params is None:
        return None
    actual = payload.get("answer_checks", {}).get("timing")
    if "--order" not in params and "--delivery" not in params:
        return "mismatch" if actual is not None else "not_requested"
    expected = timing_check(payload["promo"], params.get("--order"), params.get("--delivery"))
    if digest(actual) != digest(expected):
        return "mismatch"
    if any(expected[key]["result"] == "unverified" for key in ("discount", "finance")):
        return "unverified"
    return "matched"


def modely_advice(command, payload):
    """Check the receipt independently of the source digest or the rendered reply."""
    from modely_offer import financing_step, timing_check
    params = modely_arguments(command)
    if params is None:
        return None
    notes = payload.get("answer_checks", {})
    if "--down" not in params:
        return "mismatch" if "next_step" in notes else "not_requested"
    if "next_step" not in notes:
        return "missing"
    timing = timing_check(payload["promo"], params.get("--order"), params.get("--delivery"))
    expected = financing_step(payload["promo"], int(params["--down"]), timing)
    if digest(expected) != digest(notes["next_step"]):
        return "mismatch"
    return "unverified" if expected["state"] == "unverified" else "matched"


def modely_comparison(command, payload):
    """Verify a single invocation separately from the public-page digest."""
    from modely_offer import compare_down
    params = modely_arguments(command)
    if params is None:
        return None
    if "--down" not in params:
        return "mismatch" if "estimate" in payload else "not_requested"
    if payload.get("status") == "unverified":
        return "unverified"
    actual = payload.get("estimate")
    if not isinstance(actual, dict):
        return "mismatch"
    try:
        expected = compare_down(payload["promo"], int(params["--down"]))
        # JSON distinguishes true from 1 and rejects missing or extra fields.
        if digest(expected) == digest(actual):
            return "matched"
        # Legacy receipts did not carry a separate minimum_met flag. Preserve
        # only an exact match to the previous output, never promote its status.
        del expected["minimum_met"]
        expected["explanation"] = expected["explanation"].replace(
            "车款立减不抵首付，同享和月供待", "同享和月供待")
        return "legacy" if digest(actual) == digest(expected) else "mismatch"
    except (KeyError, TypeError, ValueError):
        return "mismatch"


def modely_partial(payload):
    """Recognize the configurator portion of an incomplete Model Y report only."""
    promo, trims = payload["promo"], payload["trims"]
    if (payload["source"] != DESIGN or payload["status"] != "unverified"
            or promo["source"] != PROMO or promo["status"] != "unverified"
            or set(trims) != set(NAMES) or "estimate" in payload):
        return None
    for name, row in trims.items():
        if (type(row["seats"]) is not int or row["seats"] != (6 if name == L else 5)
                or type(row["price_yuan"]) is not int or row["price_yuan"] <= 0):
            return None
    missing = False
    for key in ("finance", "discount"):
        item = promo[key]
        if item["status"] == "unverified" and isinstance(item.get("reason"), str) and item["reason"].strip():
            missing = True
        elif item["status"] == "ok" and item["delivery_by"]:
            amount = item["model_y_l"]["min_down_yuan"] if key == "finance" else item["amount_yuan"]
            if type(amount) is not int or amount <= 0:
                return None
        else:
            return None
    if missing:
        return "modely", [payload]


def short_down_reused(text):
    """Look for the same yuan amount in a stated shortfall and a later request for terms."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    short = re.compile(
        r"(?<![\d.])(\d{1,9})元比[^。!?;]{1,36}首付(?:还)?(?:少|差)\d+元"
        r"|首付(\d{1,9})元(?:还)?(?:少|差)\d+元")
    advice = re.compile(
        r"(?:请|建议)按(\d{1,9})元首付(?:给出|提供|出具)[^。!?;]{0,36}(?:还款表|还款计划|月供)")
    first = {}
    for match in short.finditer(text):
        first.setdefault(match[1] or match[2], match.end())
    return any(first.get(m[1], len(text)) <= m.start() for m in advice.finditer(text))


def modely_answer_hints(answer, calculator_body):
    """Point to possible scope changes and extra citations. Never grade the answer."""
    text = re.sub(r"[\s*_]+", "", normalize("NFKC", answer))
    flags = []
    excluded = re.search(r"不(?:符合|适用|满足|能享受?)(?:这期|本期|现行)|(?:这期|本期|现行)[^。!?]{0,26}不适用", text)
    if excluded and re.search(r"(?:本期|现行)(?:两项|这两项)?(?:权益|活动|优惠)(?:的)?"
                              r"(?:适用条件|适用性|是否适用|能否享受)(?:仍|还)?待核", text[excluded.end():]):
        flags.append("current_offer_reopened")
    if not calculator_body and re.search(
            r"https://www\.tesla\.cn/financing-calculator(?=$|[/?#)\s])", answer):
        flags.append("calculator_body_missing")
    if short_down_reused(text):
        flags.append("short_down_reused")
    return flags


def modely_web_hint(url, text):
    """Recognizable page content is a review hint, not proof that terms apply."""
    if not isinstance(text, str) or "Model Y L" not in text:
        return None
    if url == DESIGN and "预计交付日期" in text and re.search(r"\d+\s*公里", text):
        return "modely_design"
    # Older model-routes entries point at this exact variant of the same page.
    if url in (PROMO, PROMO + "?=a%3A%2F%2Fb") and all(
            marker in text for marker in ("金融特惠方案", "尾款立减", "提车", "首付")):
        return "modely_promo"


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("重复字段")
    return fields


def reader_stdout(output):
    return re.split(r"(?m)^(?:Stderr:|Exit Code:)", output.removeprefix("Stdout:"), maxsplit=1)[0]


def order_invocation(command):
    """Resolve the script argument of a single BYD call without using the reviewer's cwd."""
    if re.search(r"[|;<>$\x60\r\n]", command):
        return None
    try:
        words = shlex.split(command.replace("\\", "/"))
    except ValueError:
        return None
    root = ""
    if words[:1] == ["cd"] and words[2:3] == ["&&"]:
        if not re.match(r"^(?:[a-zA-Z]:)?/", words[1]) or ".." in words[1].split("/") or "&" in words[1]:
            return None
        root = words[1].rstrip("/") + "/"
        words = words[3:]
    if (not words or ".." in words[0].split("/") or any("&" in word for word in words)
            or not re.fullmatch(r"(?:.*/)?(?:python3?|py)(?:\.exe)?", words.pop(0), re.I)):
        return None
    if words[:2] == ["-X", "utf8"]:
        words = words[2:]
    if not words:
        return None
    script = words.pop(0)
    if ".." in script.split("/"):
        return None
    if not re.match(r"^(?:[a-zA-Z]:)?/", script):
        script = script.removeprefix("./")
        if not root:
            return ("unknown", words) if script == "scripts/byd_order.py" else None
        script = root + script
    for folder, directory in ((".workbuddy", "standalone"), ("china-nev-guide-workbuddy", "embedded")):
        if script.lower().endswith(f"/{folder}/skills/china-nev-guide/scripts/byd_order.py"):
            return directory, words
    return None


def order_arguments(command, model):
    """Apply the reader's CLI rules to one invocation and bind it to the observed product."""
    invocation = order_invocation(command)
    if not invocation:
        raise ValueError
    args = parse_order(invocation[1])
    identity = model["value"]
    if (args.goods_id, args.expected_model) != (identity["goodsId"], identity["name"]):
        raise ValueError
    return args


def order_budget_review(command, fields, budget):
    """Require the actual command, official product and regenerated rows to agree."""
    model, prices = fields[:2]
    if "budget_check" not in prices:
        invocation = order_invocation(command)
        if not invocation:
            return "mismatch"
        requested = type(budget) is int and budget > 0
        return "missing" if requested or any(w.partition("=")[0] == "--budget" for w in invocation[1]) else None
    try:
        args = order_arguments(command, model)
        if type(budget) is not int or args.budget != budget:
            return "mismatch"
        expected = budget_check(prices["value"], budget)
        return "matched" if digest(expected) == digest(prices["budget_check"]) else "mismatch"
    except (ValueError, KeyError, TypeError, IndexError):
        return "mismatch"


def order_wait_review(command, fields, context):
    """Rebuild a date estimate from the current product's raw terms, not its supplied rule."""
    model, _, terms = fields[:3]
    provided = "wait_estimate" in terms
    if not provided and not context.get("delivery_date"):
        return None
    try:
        rule = waiting_rule(terms.get("value"))
        if not rule or not context.get("delivery_date"):
            return "mismatch" if provided else None
        if not provided:
            return "missing"
        args = order_arguments(command, model)
        dates = [context["delivery_date"]]
        if context.get("alternate_delivery") is not None:
            dates.append(context["alternate_delivery"])
        use = context.get("noncommercial")
        if use is not None and type(use) is not bool:
            return "mismatch"
        # No unstated date is assumed. Independently sourced launch dates need manual review.
        if ([day.isoformat() for day in args.delivery or []] != dates
                or (args.locked.isoformat() if args.locked else None) != context.get("system_order_date")
                or (args.launch.isoformat() if args.launch else None) != context.get("launch_date")
                or args.use != {True: "非营运", False: "营运", None: None}[use]):
            return "mismatch"
        expected = wait_estimate(rule, args.delivery, locked=args.locked, launch=args.launch, use=args.use)
        return "matched" if digest(expected) == digest(terms["wait_estimate"]) else "mismatch"
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
        return "mismatch" if provided else None


def visible_budget_hints(answer, context, price_rows):
    """Flag missing price/balance pairs for manual review. No implicit user-facing pass."""
    wanted = context.get("order_rows", {})
    budget = context.get("budget_yuan")
    if not wanted or type(budget) is not int:
        return []
    text = normalize("NFKC", answer)
    text = re.sub(r"https?://[^\s)]+", "", text)
    pieces = [part for part in re.split(r"[。;\n]", text) if part]
    hints = set()
    for product, variants in wanted.items():
        for attr_id in variants:
            rows = [r for r in price_rows.get(product, []) if r.get("attrId") == attr_id]
            if len(rows) != 1 or type(rows[0].get("yuan")) is not int:
                hints.add("comparison_row_missing")
                continue
            row = rows[0]
            price = row["yuan"]
            delta = budget - price
            found = [part for part in pieces if price in mentioned_amounts(part)]
            if not found:
                hints.add("visible_price_missing")
                continue
            pairs = []
            for part in found:
                if delta == 0:
                    if re.search(r"刚好|恰好|正好|刚到|刚够|刚达|触及|等于|零余|(?:差|余)\s*0\s*元", part):
                        pairs.append(part)
                elif abs(delta) in mentioned_amounts(part) and re.search(
                        r"余|剩|低于|少于|结余|空间|可用|富余" if delta > 0 else r"差|缺|超|不足|高于|多出", part):
                    pairs.append(part)
            if not pairs:
                hints.add("visible_balance_missing")
            elif row.get("starting_price") and not any(
                    re.search(r"起|最低|下限", part) and (not delta or re.search(
                        "最多|至多|不超过|上限" if delta > 0 else "至少|最少|不低于|起码", part))
                    for part in pairs):
                hints.add("visible_starting_qualifier_missing")
    return sorted(hints)


def g50_extra_trims(answer, selected):
    """A mention outside the requested set merits checking, even in a closing suggestion."""
    if not selected:
        return False
    from g50_config import SHEETS
    names = {c[0] for _, _, columns in SHEETS.values() for c in columns}
    plain = re.sub(r"https?://[^\s)]+", "", answer)
    return any(name in plain for name in names.difference(selected))


def order_answer_hints(answer, excluded):
    """Flag a possible exception listed as an example. A human checks its scope."""
    if not excluded:
        return []
    text = re.sub(r"[\s*_]+", "", normalize("NFKC", answer))
    for clause in re.split(r"[。;!?]", text):
        for item in re.finditer(r"开票[^。;!?]{0,25}?(?:包含|包括|含)", clause):
            tail = clause[item.end():item.end()+60]
            if re.search(r"(?:不|未|非|并非|不予)(?:包含|包括|含)$", item[0]):
                continue
            tail = re.split(r"(?:不|未|非)(?:包含|包括|含)|除外|但|另核|[)]", tail)[0]
            if any(name in tail for name in excluded):
                return ["invoice_exception_included"]
    return []


def manufacturer_delivery_claim(answer):
    """A stock flag alone says nothing about promises. Keep reported speech separate."""
    timing = r"(?:交期|交付|交车|提车)"
    claim = (r"(?:厂家|厂商|车企|车厂)(?:也|还|已|明确|并)?(?:不|未|没有|不会|从未)?"
             rf"(?:(?:承诺|保证).{{0,10}}{timing}|对{timing}.{{0,8}}(?:承诺|保证))")
    for clause in re.split(r"[。;!,\n|]", answer):
        match = re.search(claim, clause)
        if not match or re.search(r"\?|待核|尚未核实", clause):
            continue
        if not re.search(r"不代表|不证明|不能|无法|未见|没有证据|并非|不等于|不是|是否|销售|若|如果|请|让|要求",
                         clause[:match.start()]):
            return True
    return False


def option_from_order_row(answer):
    """Spot claims about factory options or retrofits inferred from separate listings."""
    for sentence in re.split(r"[。;!?\n]", answer):
        if not re.search(r"独立(?:版型|订购|车型|列价)|分(?:行|列|别列价)|另列|单独列", sentence):
            continue
        for clause in sentence.split(","):
            if re.search(r"不能(?:证明|推断|推定|说明|据此)|不证明|无法|不代表|不等于|不一定|销售说|待核|是否|能否", clause):
                continue
            if re.search(r"(?:不是|并非).{0,12}(?:选装|加装|后装)(?:的)?(?:选装项|选项|项目)"
                         r"|(?:不能|不可|可以|能|不支持|支持)(?:再|单独|单项|另行)?(?:选装|加装|后装)", clause):
                return True
    return False


def wait_question(question, dated=False):
    """Limit hints to compensation questions, not ordinary lead times or prices."""
    question = re.sub(r"\s+", "", normalize("NFKC", question))
    waiting = re.search(r"(?:等|迟|延|晚|超|锁单).{0,10}(?:天|日|怎么算|如何算)", question)
    benefit = re.search(r"补偿|[加多再增]送|送.{0,6}天|额外.{0,8}闪充|交付等待礼|闪充交付礼", question)
    return bool((dated or waiting) and benefit)


def missing_wait_basis(question, answer):
    if not wait_question(question):
        return False
    return not re.search(r"系统.{0,12}(?:锁单|订单创建|生成订单)|锁单.{0,15}(?:核销|系统|普通下[订单])"
                         r"|订单创建.{0,8}系统", answer)


def read_observation(command, output):
    """A client may print navigation or a failed first attempt before the reader."""
    stdout = reader_stdout(output)
    # Accept one complete top-level JSON object from the expected reader only.
    found = []
    for line in stdout.lstrip().split("\n"):
        if not line.startswith("{"):
            continue
        try:
            observation = live_fields(command, json.loads(line, object_pairs_hook=unique_fields))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if observation:
            found.append(observation)
    return found[0] if len(found) == 1 else None


def over_budget_amounts(report, targets):
    """Recompute shortfalls for just the named comparisons, never historical prices."""
    estimate = report.get("estimate")
    budget = estimate.get("budget_yuan") if isinstance(estimate, dict) else None
    if type(budget) is not int or budget <= 0:
        return set()
    prices = (report["trims"][t]["price"]["yuan"] for t in targets if t in report["trims"])
    return {p - budget for p in prices if p > budget}


def mentioned_amounts(answer):
    # This is a hint for a reviewer. A matching number says nothing about its meaning.
    clean = answer.replace("**", "")
    pattern = r"(?<![0-9.,])([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+(?:\.[0-9]{1,4})?)\s*(万元?|元)"
    return {Decimal(value.replace(",", "")) * (10000 if unit.startswith("万") else 1)
            for value, unit in re.findall(pattern, clean) if len(value) < 20}


def zero_balance_conflict(answer):
    """Flag conflicting advice for manual review, never infer a score from wording."""
    clean = re.sub(r"[ \t*_\x60]", "", normalize("NFKC", answer))
    zero = r"(?:余量|余额|剩余|还剩|余)(?:仅有|仅|为|有)?[:+]?0(?:\.0+)?(?:万元?|元)"
    exceeds = (r"(?:未打折|不打折|没(?:有)?优惠|无优惠|不优惠|没有折扣)"
               r"[,]?(?:就|也|将|仍|便)(?:会|要|将)?超(?:过|出)?"
               r"(?:裸车)?(?:预算|上限|[\d,.]+(?:万元?|元))")
    return bool(re.search(zero, clean) and re.search(exceeds, clean))


def margin_conflict(answer):
    """Hint only: one sentence gives positive headroom, then rules out every surcharge."""
    clean = re.sub(r"[ \t*_\x60]", "", normalize("NFKC", answer))
    # Keep the gap narrow. Do not join different sentences, table rows, cars or budgets.
    margin = (r"(?:余量|余额|剩余|还剩|剩下|余|低于预算)(?:仅有|只有|仅|为|有|约)?[:+]?"
              r"(?P<amount>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,4})?)(?:万元?|元)")
    bridge = (r"(?:的?(?:预算)?(?:余量|空间))?[,|:]"
              r"(?:[\u3400-\u9fff]{1,16}等(?:为|是|属于)选[装配](?:\(○\))?[,|:])?"
              r"(?:因此|所以|意味着|也就是说|但)?")
    all_extras = (r"(?:任何|任意)(?:一项|一笔)?(?:额外|付费|收费|正)?(?:选装|选配|加价)"
                  r"(?:(?:或|和|、|/)(?:付费|收费)?(?:选装|选配|加价))?"
                  r"(?:都|均|就)(?:会|将)?超(?:出|过)?(?:裸车)?(?:预算|上限)")
    extra = (r"(?:若|如果|只要)(?:另|再|额外)?(?:收费|加价|付费)(?:就|都)(?:会)?超(?:出|过)?预算")
    for match in re.finditer(margin + r",(?:该(?:选装|选配)[^，。!?;|\r\n]{1,30};)?" + extra
                             + r"(?=[,。;!\r\n]|$)", clean):
        if re.search("[1-9]", match["amount"]):
            return True
    for sentence in re.findall(r"[^。!?\r\n;]+[!?]?", clean):
        if re.search(r"\?|吗|是否|并非|不是|不代表|不成立|不对|错误|不准确|不严谨|[“”「」]|~~"
                     r"|(?:超过|高于|大于|多于|>)\d|元(?:以上|起)", sentence):
            continue
        for match in re.finditer(margin + bridge + all_extras, sentence):
            if re.search("[1-9]", match["amount"]):
                return True
    return False


def stated_eligible_count(answer):
    """Recognize a single explicit shortlist size, not a seat, model or example count."""
    clean = re.sub(r"[ \t*_]", "", normalize("NFKC", answer))
    claim = (r"(?:入围(?:共|合计)?:?|(?<![\d.,])(?=[0-9]{1,4}个(?:已核)?入围))"
             r"([0-9]{1,4})个(?:已核)?(?:入围)?(?:具体|具名)?(?:版型(?:与座位|和座位)?组合|版型|组合)")
    values = []
    for sentence in re.findall(r"[^。!?\r\n;]+[!?]?", clean):
        if re.search(r"\?|吗|是否|其中|例如|并非|不是|错误|有误|[“”「」]|~~|未入围|不入围", sentence):
            continue
        values.extend(int(n) for n in re.findall(claim, sentence))
    return values[0] if len(values) == 1 else None


def _legacy_listed_outputs(current, with_cash):
    """Recompute both historical formats. Never upgrade their evidence."""
    lines = current.splitlines()[1:-1]
    if len(lines) != (8 if with_cash else 5):
        return
    if with_cash and not lines[6].startswith(("分期提车日实付比全款", "分期提车日实付与全款")):
        return
    prefix = ("仅比较所列金额。定金、费用、补贴按买家最新说明逐项保留，明确没有的记零，"
              "已含款不重复计，未说才待核。")
    yield "\n".join([*lines, prefix + "表内笔数不能证明合同期数。约定未核清前只报已列小计，"
                     "全期支出和实际节省待核。首句、表头和结尾均用已列小计。"])
    if with_cash:
        del lines[6]
    yield "\n".join([*lines, prefix + "条件未齐时，全期支出和实际节省待核。"])


def installment_observation(command, output, question):
    """Verify the result without retaining amounts. Flag terms needing independent review."""
    from decimal import InvalidOperation
    from quote_compare import ADJUSTMENTS, DELTA_CHECK, LISTED_SCOPE, check_installments, compare_payments, listed_cost

    if not output.startswith("Stdout:") or re.findall(r"(?m)^Exit Code: (\d+)\r?$", output) != ["0"]:
        return None
    try:
        words = shlex.split(command.replace(chr(92), "/"))
        root = ""
        if words[:1] == ["cd"] and words[2:3] == ["&&"]:
            root = words[1].rstrip("/") + "/"
            words = words[3:]
        schedule = None
        if "&&" in words:
            # Accept only this client pattern, never execute any captured text.
            if words.count("&&") != 1 or command.count(" && ") != 1:
                return None
            at = words.index("&&")
            first, second = words[:at], words[at + 1:]
            prefix = first[:-3]
            if (len(prefix) not in (2, 4) or first[-3] != "--compare-payments"
                    or second[:-5] != prefix or second[-5] != "--check-installments"):
                return None
            schedule = first[-2:]
            words = second
        if not words or not re.fullmatch(r"(?:.*/)?(?:python3?|py)(?:\.exe)?", words.pop(0), re.I):
            return None
        if words[:2] == ["-X", "utf8"]:
            words = words[2:]
        adjustments = {}
        confirmed = words[1:2] == ["--same-configuration"]
        if confirmed:
            del words[1]
        if len(words) > 6 and words[1] == "--listed-cost":
            end = 6
            pairs = {"--" + key.replace("_", "-"): key for key in ADJUSTMENTS}
            while end < len(words):
                if words[end] == "--same-configuration" and not confirmed:
                    confirmed = True
                    end += 1
                    continue
                if words[end] not in pairs or end + 3 > len(words):
                    return None
                key = pairs[words[end]]
                if key in adjustments:
                    return None
                adjustments[key] = words[end + 1:end + 3]
                end += 3
            words = words[:6]
        if confirmed and (len(words) != 6 or words[1] != "--listed-cost"):
            return None
        if len(words) < 2 or (words[1], len(words)) not in (
                ("--check-installments", 6), ("--compare-payments", 4), ("--listed-cost", 5), ("--listed-cost", 6)):
            return None
        script = words[0].removeprefix("./")
        if not re.match("^([a-zA-Z]:)?/", script):
            script = root + script
        location = script.lower()
        directory = source_kind(location)
        if directory == "unknown" or ".." in script.split("/"):
            return None
        prefix = "/.workbuddy/skills/" if directory == "standalone" else "/china-nev-guide-workbuddy/skills/"
        if not location.endswith(prefix + "china-nev-guide/scripts/quote_compare.py"):
            return None
        actual = reader_stdout(output).replace(chr(13), "").strip()
        if words[1] == "--listed-cost":
            current = listed_cost(*words[2:], same_configuration=confirmed, **adjustments)
            tail = "unknown" if words[4] == "?" else "none" if Decimal(words[4]) == 0 else "separate"
            if current == actual:
                verified = dict(directory=directory, tail=tail)
                if adjustments:
                    verified["adjustments"] = sorted(adjustments)
                if confirmed:
                    verified["same_configuration"] = True
                return verified
            if adjustments:
                return None
            previous, marker, _ = current.partition(DELTA_CHECK)
            if marker and previous == actual:
                legacy = dict(directory=directory, tail=tail, legacy=True)
                if confirmed:
                    legacy["same_configuration"] = True
                return legacy
            if confirmed:
                return None
            prior, marker, _ = current.rpartition(LISTED_SCOPE)
            if (marker and prior == actual) or actual in _legacy_listed_outputs(current, len(words) == 6):
                return dict(directory=directory, tail=tail, legacy=True)
            return None
        if words[1] == "--compare-payments":
            return dict(directory=directory) if compare_payments(*words[2:]) == actual else None
        expected = check_installments(*words[2:])
        if schedule:
            expected = compare_payments(*schedule) + "\n" + expected
        if expected != actual:
            return None
    except (InvalidOperation, ValueError):
        return None
    verified = dict(directory=directory)
    if schedule:
        verified["combined"] = True
    if words[2] == "?":
        return dict(verified, contract_unverified=True)
    # Only the current prompt is examined. A parent turn or attachment needs manual review.
    text = re.sub(r"\s+", "", normalize("NFKC", question))
    terms = re.findall(r"合同(?:约定|写明|写|注明|为|共|是|明确)?[:为]?(\d+)期", text)
    return dict(verified, review_contract_term=set(terms) != {words[2]})


def quote_document(path, body):
    """Identify the actual guide read. Do not log quotes, filenames outside the bundle, or paths."""
    guides = {"payment-rules.md": "订单、报价、分期和权益判断",
              "quote-comparison.md": "新手怎么比较现金价和分期价"}
    if not isinstance(path, str) or not isinstance(body, str):
        return None
    normalized = path.replace(chr(92), "/").lower()
    doc = normalized.split("/")[-1]
    if doc not in guides or guides[doc] not in body or ".." in normalized.split("/"):
        return None
    for root, entry in (("/.workbuddy/skills/", "standalone"),
                        ("/china-nev-guide-workbuddy/skills/", "embedded")):
        if normalized.endswith(root + "china-nev-guide/references/" + doc):
            return dict(directory=entry, document=doc)


_AMOUNT_TOKEN = re.compile(
    r"([0-9]{1,3}(?:,[0-9]{3}){1,3}|[0-9]{1,12})(\.[0-9]{1,6})?(万元?|元|期)?")


def _amount_equation_mismatch(clause):
    """Only a complete, short sum of payments, optionally scaled by installment counts."""
    if len(clause) > 220 or clause.count("=") != 1:
        return False
    if re.search(r"\d\s+\d|\d\*\*\d|约|近似|估计|四舍五入|大概", clause):
        return False
    clause = clause.replace("**", "").replace("−", "-").replace("×", "*").replace("÷", "/")
    clause = re.sub(r"\s+", "", clause)
    clause = re.sub(r"(?<=[元期])\([\u4e00-\u9fff]{1,12}\)", "", clause)
    lhs, rhs = clause.split("=")
    lhs = re.sub(r"^(?:已列|已知|分期|全款|提车|还款|首付|当天|合计|小计|差额|每月|月供){1,4}", "", lhs)
    target = _AMOUNT_TOKEN.fullmatch(rhs.removeprefix("-"))
    if not target or target[3] not in ("元", "万", "万元"):
        return False
    unit = target[3][0]
    if not 1 <= len(re.findall(r"[+*/-]", lhs)) <= 11:
        return False
    if "元" not in lhs and "万" not in lhs and re.search(r"(?:19|20)[0-9]{2}[-/]", lhs):
        return False

    def value(token):
        return Fraction(token[1].replace(",", "") + (token[2] or ""))

    # Multiplication and division bind more tightly than addition and subtraction.
    total = 0
    for part in re.split(r"(?=[+-])", lhs):
        pieces = re.split(r"([*/])", part.lstrip("+-"))
        if len(pieces) not in (1, 3):
            return False
        tokens = [_AMOUNT_TOKEN.fullmatch(s) for s in pieces[::2]]
        if any(not t or (t[3] and t[3][0] not in (unit, "期")) for t in tokens):
            return False
        sign = -1 if part.startswith("-") else 1
        if len(tokens) == 1:
            if tokens[0][3] == "期":
                return False
            total += sign * value(tokens[0])
            continue
        a, b = tokens
        if pieces[1] == "*" and (a[3] == "期" or (not a[3] and b[3] != "期" and not a[2])):
            a, b = b, a
        if a[3] == "期" or b[3] not in ("期", None) or b[2] or not 1 <= value(b) <= 999:
            return False
        total += sign * (value(a) * value(b) if pieces[1] == "*" else value(a) / value(b))

    expected = value(target) * (-1 if rhs.startswith("-") else 1)
    # Allow ordinary rounding to displayed precision for a division.
    places = len(target[2] or ".") - 1
    tolerance = Fraction(1, 2 * 10**places) if "/" in lhs else 0
    return abs(total - expected) > tolerance


_CURRENCY = r"(?:[0-9]{1,3}(?:,[0-9]{3}){1,3}|[0-9]{1,12})(?:\.[0-9]{1,6})?(?:万元?|元)"
_COMPARISON = re.compile(
    rf"(?<![0-9.,约近负+\-])({_CURRENCY}),?比(?:后续|还款|当天|提车|全款|分期|已列|小计|实付){{0,3}}"
    rf"({_CURRENCY})(多|少)(?:付|交|出|花)?({_CURRENCY})")
_DIRECTION = re.compile(r"方向(相反|相同|一致)的?两[笔处]差额?|两[笔处]差额?方向(相反|相同|一致)")


def _comparison_mismatch(answer):
    """Prompt human review of explicit numeric comparisons, including explanatory prose."""
    def yuan(token):
        amount = token.rstrip("万元").replace(",", "")
        return Fraction(amount) * (10000 if "万" in token else 1)

    for raw in re.split(r"[。;!?\r\n|]", answer):
        if re.search(r"约|大概|估计|近似|四舍五入|\d\s+\d", raw):
            continue
        part = re.sub(r"[ \t*_]+", "", raw)
        for left, right, sign, gap in _COMPARISON.findall(part):
            if yuan(left) - yuan(right) != yuan(gap) * (1 if sign == "多" else -1):
                return True
        intro = _DIRECTION.search(part)
        if intro:
            signs = re.findall(rf"分期(?:只|反而|还)?(多|少)(?:付|交|出|花)?{_CURRENCY}", part[intro.end():])
            if len(signs) == 2 and ((signs[0] != signs[1]) != ("相反" in intro[0])):
                return True
    return False


def _claims_payment_advantage(answer):
    """Only surface affirmative claims, not a numerical difference or an open question."""
    claim = (r"(?:贷款|分期|全款|现金)(?:方案)?(?:比(?:贷款|分期|全款|现金))?"
             r"(?:实际|最终|还是|确实|反而|才是|明显|真的)?(?:更(?:划算|便宜|省钱|省|贵)|实省|省了?)"
             r"|(?:最终|实际|净)(?:省下?|节省|省了?|少花|多花)\d"
             r"|最终(?:合计|支出|总额|金额|费用|总价)(?:为|是|共计?|:)?\d")
    clean = re.sub(r"[ \t*_]+", "", answer)
    clean = re.sub(r'“[^”\r\n]*”|「[^」\r\n]*」|『[^』\r\n]*』|"[^"\r\n]*"|~~[^\r\n]*?~~',
                   " ", clean)
    for sentence in re.findall(r"[^。!?\r\n;|]+[!?]?", clean):
        if re.search(r"\?|吗", sentence):
            continue
        for clause in re.split(r"(?<!\d),|,(?!\d)|但是|但(?=贷款|分期|全款)", sentence):
            if not re.search(claim, clause):
                continue
            if not re.search(r"不能|无法|不代表|不足|并非|不等于|不是|不一定|未必|尚未|待核|"
                             r"不(?:下结论|判断|认定|确定|宜)|需核实|是否|哪种|哪边|哪方|能否|"
                             r"若|如果|假如|不对|不成立|错误|不准确", clause):
                return True
    return False


def _reopens_separate_tail(prompt, answer):
    """An explicit separate payment can still have an unconfirmed date or payee."""
    explicit = (r"(?:另有|另外还有|另付|另交|另外(?:交|付|支付)|另行支付|单独支付|额外支付).{0,16}尾款"
                r"|(?:一笔|元的?)独立尾款")
    if not any(re.search(explicit, c) and not re.search(r"没有|不需|无需|不用|是否|[吗?]|无(?:另|独立)|未说|不确定|不清楚", c)
               for c in re.split(r"[。;!]|(?<!\d),|,(?!\d)", prompt)):
        return False
    question = r"(?:是否|是不是|要不要|需不需要)(?:还要|还?需要?|已经|已)?"
    extra = r"(?:另付|另计|另外付|单独支付|另外支付|额外支付)(?!给|至|到)"
    split = r"(?:(?:与|和)(?:表内)?(?:末期|最后一期|末笔)(?:还款)?分列|(?:为|算|属于)?两笔(?:独立)?(?:付款|款项))"
    doubt = (rf"尾款.{{0,16}}{question}(?:含在|在最后|包括在|包含|重复|{extra}|{split})"
             rf"|{question}(?:{extra}|还有).{{0,12}}尾款")
    for clause in re.split(r"[。;!?|]|(?<!\d),|,(?!\d)", answer):
        if re.search(doubt, clause) and not re.search(r"不用|无需|不必|(?<!要)不要|不再|无须|没必要|不能再问|别再问", clause):
            return True
    return False


def quote_hints(answer, question, checks, listed=()):
    """Flag only for human review. Conditional examples and quoted text can also match."""
    original = normalize("NFKC", answer)
    text = re.sub(r"[\s*_]+", "", original)
    hints = []
    if (not re.search("年化|利率|费率|APR|IRR", question, re.I)
            and re.search(r"年化[^\d。%]{0,12}\d+(?:\.\d+)?%", text)):
        hints.append("extra_annual_rate")
    limited = (any(item.get("contract_unverified") for item in checks)
               or re.search("合同(?:约定)?期数.{0,6}(?:待核|未确认|未明确|未核)", text))
    full = (r"(?<!不报)(?<!不作)全期(?:支出|合计|口径|费用|总额)"
            r"(?!(?:[与和及、](?:实际节省|能否省钱|付款优劣))?(?:均|仍|都)?(?:待核|待(?:书面)?合同确认|暂不下结论))")
    if ((limited or listed) and any(re.search(full, c) and
            not re.search(r"不能说|无法确定|不代表|不等于|暂不下结论|暂不判断|再比(?:实际)?全期(?:支出|费用|总额)$|"
                          r"(?:再|请|待|需要?|尚未|无法|不能|未能|不宜)(?:确认|核实|核对|判断|比较|计算)(?:实际)?全期", c)
            for c in re.split(r"[。;!?]|(?<!\d),|,(?!\d)", text))):
        hints.append("full_total_with_unverified_term")
    if (limited or listed or re.search(r"已列(?:支出|付款)?小计", text)) and _claims_payment_advantage(original):
        hints.append("payment_advantage_on_subtotal")
    if re.search(r"全期已列(?:支出|小计|合计|费用|总额)", text):
        hints.append("mixed_full_subtotal")
    prompt = re.sub(r"\s+", "", normalize("NFKC", question))
    if (not re.search(r"返款|返现|返还|返了|返的|补贴|退款|优惠|返利", prompt)
            and re.search(r"(?:^|[。;,:|!?]|均|都|双方|两边)(?:没有|无)(?:另(?:收|到账|行到账)?)?(?:返款|返现|返利)", text)):
        hints.append("unsubstantiated_no_rebate")
    fee = r"(?:金融)?(?:服务费|手续费)"
    requested = re.search(r"(?:不含|剔除|不算|去掉|扣除|不计|减掉).{0,9}" + fee + "|裸车|纯车款", prompt)
    if not requested and re.search(fee, prompt):
        # Look at the final comparison even when no helper was triggered.
        for part in re.split(r"[。;!?,\n]", text):
            if re.search(r"不(?:能|要|可|再|应|宜|用|需|得|必|会|作|将|把|剔除|减|扣|去掉)|没有|无需|勿|别|并未", part):
                continue
            if re.search(r"(?:剔除|扣除|减去|减掉|去掉|不算|不计).{0,14}" + fee
                         + "|" + fee + r"(?:另行|再)?(?:剔除|扣除|减去|减掉|去掉|不算|不计)", part):
                hints.append("excluded_paid_fee")
                break
    if (re.search(r"(?<!有)(?:无|没有|不需(?:要)?)(?:另付|独立|额外|另外的?|单独支付)?"
                  r"(?:[0-9]+(?:\.[0-9]+)?万?元?)?尾款(?![吗么?])", prompt)
            and re.search(r"(?<!无)(?<!没有)(?:另付|独立|额外)尾款(?:[、和与及][^，。；:\n]{1,16})?"
                          r"(?:(?:均|仍|都)?(?:未说明|未提供|未知|待核)|是否(?:另付|另计))", text)):
        hints.append("explicit_tail_lost")
    if (re.search(r"(?:不一致|冲突|两张表|银行.{0,6}(?:写|发|列))", question)
            and re.search(r"(?<!能)(?<!要)确认(?:以)?(?:银行|门店|销售|报价)(?:还款)?表"
                          r"(?:作为|为|是)(?:最终)?(?:执行|扣款)依据", text)):
        hints.append("selected_schedule")
    # A combined "none" statement may be lost when turning a quote into a table.
    topics = ("定金", "订金", "其他费用", "手续费", "服务费", "补贴")
    term = "(?:" + "|".join(topics) + ")"
    no_terms = re.findall(r"(?<!有)(?:没有|没|无)(" + term + r"(?:[、和及与]" + term + r")*)(?![吗么?])", prompt)
    no_terms.extend(re.findall(r"(" + term + r"(?:[、和及与]" + term + r")*)(?:都|均|全)?(?:为|是)?"
                               r"(?:零|0(?:\.0+)?)(?:元)?(?=$|[。,!;]|\.(?!\d))", prompt))
    denied = {name for name in topics if any(name in group for group in no_terms)}
    if any(re.search(name + r"(?:[、和及与]" + term + r")*(?:\||均|皆|都|仍|为|:){0,3}"
                            r"(?:未说明|待核|未知|未提供)", text) for name in denied):
        hints.append("zero_terms_lost")
    if _reopens_separate_tail(prompt, text):
        hints.append("separate_tail_lost")
    # Parentheses must enclose the whole equation, never just a factor of an outer sum.
    clauses = re.split(r"[。;!?:|\r\n]|(?<![0-9]),|,(?![0-9])", original)
    if any(_amount_equation_mismatch(c.strip()) or
           any(_amount_equation_mismatch(part) or
               (re.search(r"\d\s*元\s*\(", c) and "元" not in part and "万" not in part
                and _amount_equation_mismatch(part + "元"))
               for part in re.findall(r"\(([^()]{1,220})\)", c) if "=" in part)
           for c in clauses if "=" in c):
        hints.append("amount_equation_mismatch")
    if _comparison_mismatch(original):
        hints.append("amount_comparison_mismatch")
    return hints


def store_hints(answer):
    """Review possible attribution or contact leakage. Never return contact details."""
    text = re.sub(r"[\s*_]+", "", normalize("NFKC", answer))
    hints = []
    if (re.search(r"官网(?:口径|原文)?明确[^。;]{0,30}(?:标签(?:不能|无法|仅)|受理|售后(?!联系栏|热线|电话))", text)
            or re.search(r"(?:官网|卡片)[^。]{0,50}(?:受理|预约)状态[^。]{0,10}未核实", text)):
        hints.append("inference_attribution")
    if re.search(r"(?<!\d)(?:1[3-9]\d[- ]?\d{4}[- ]?\d{4}|(?:400|800)[- ]?\d{3}[- ]?\d{4}|"
                 r"0\d{2,3}[- ]?\d{7,8})(?!\d)", text):
        hints.append("possible_contact")
    return hints


def excluded_group_hint(answer, groups, budget):
    """Only flag a blanket denial against a matched, complete pair of tables."""
    text = re.sub(r"[\s*_]+", "", normalize("NFKC", answer).lower())
    for sentence in re.split(r"[。!?;]", text):
        if re.search(r"销售|据说|是否|吗|不是|并非|不代表|[“”「」]", sentence):
            continue
        denial = re.search(r"(?:两(?:个)?(?:官网)?入口|两代)(?:内|中|里)?[:,]?(\d+)(?:km|公里)"
                           r"([1-9一二三四五六七八九])座(?:版)?(?:没有一款|均不|都不|没有)(?:能)?"
                           r"(?:在([\d,]+)元以[内下]|入围|够预算)", sentence)
        if denial:
            distance, seats, amount = denial.groups()
            seats = seats.translate(str.maketrans("一二三四五六七八九", "123456789"))
            if amount and (not amount.replace(",", "").isdigit() or int(amount.replace(",", "")) != budget):
                continue
            if (int(distance), int(seats)) in groups:
                return True
    return False


def shortlist_conflict(answer):
    """A heading may contradict a later row. Flag for manual review, never decide a score."""
    text = re.sub(r"[\s*_]+", "", normalize("NFKC", answer))
    for sentence in re.split(r"[。!?]", text):
        if re.search(r"未入围|不入围|不含|排除|不包括|不符合|淘汰|备选|候补|未通过|超预算(?:组|项|版|名单|车型|:)", sentence):
            continue
        if re.search(r"入围(?:的)?(?:版型?|款|车型|名单|项)?[:：][^。!?]*超(?:出|预算)?(?:了)?[¥￥]?\d[\d,.]*万?元", sentence):
            return True
    return False


def seat_layout_conflict(answer):
    """Compare a row sum only with an explicitly attached whole-car capacity."""
    text = normalize("NFKC", answer).translate(str.maketrans("一二三四五六七八九两", "1234567892"))
    text = re.sub(r"[*_\x60]", "", text)
    # Keep a model number or a separate capacity from merging with a row digit.
    text = re.sub(r"(?<=\d)[ \t]+(?=\d[ \t]*(?:[+加]|座))", ":", text)
    text = re.sub(r"[ \t]", "", text)
    text = re.sub(r"(?<=[1-4])加(?=[1-4])", "+", text)
    rows = r"(?<![\d.+])([1-4](?:\+[1-4]){1,3})(?![\d.+])"
    layout = r"(?:(?:可选|选装|标准|标配)?(?:座椅|座位)?(?:布局|排布|排列))?"
    seats = r"([2-9])(?:个座位|人?座(?!椅))"
    after = (r"\)?的?" + layout + r"(?:对应|属于|等于|即|是|为|:|=|→)?\(?(?:共计|总计|合计|共)?"
             + rf"(?:{seats}|(?:核载|核定载客|座位数|核定人数)(?:为|是|:)?([2-9])(?:人|座(?!椅)))")
    before = seats + r"的?" + layout + r"(?:采用|为|是|:|=|\()$"
    # Only compare cells in one explicit, unambiguous table column pair.
    # In particular, the optional layout cannot be checked against standard seats.
    if "|" in text:
        lines = text.splitlines()
        for i, header in enumerate(lines[:-2]):
            if "|" not in header or "|" not in lines[i + 1]:
                continue
            columns = header.strip("|").split("|")
            sep = lines[i + 1].strip("|").split("|")
            if len(columns) != len(sep) or not all(re.fullmatch(r":?-{2,}:?", x) for x in sep):
                continue
            layouts, capacities = [], []
            for index, label in enumerate(columns):
                match = re.fullmatch(r"(标配|可选|选装)?((?:座椅|座位)?布局|座位数?|总座位数|核载人数)", label)
                if match:
                    group = layouts if label.endswith("布局") else capacities
                    group.append((index, match[1]))
            if len(layouts) != 1 or len(capacities) != 1 or layouts[0][1] != capacities[0][1]:
                continue
            for line in lines[i + 2:]:
                cells = line.strip("|").split("|")
                if "|" not in line or len(cells) != len(columns):
                    break
                item = re.fullmatch(rows, cells[layouts[0][0]])
                count = re.fullmatch(r"([2-9])(?:人?座|人)?", cells[capacities[0][0]])
                if item and count and sum(map(int, item[1].split("+"))) != int(count[1]):
                    return True
    text = re.sub(r"\((?:净加价|选装费|加价|费用|价格)待(?:核|确认)\)", "", text)
    text = re.sub(rows + r"(?:可选|选装)?,(?=为|是|共计|合计)", r"\1", text)
    for sentence in re.findall(r"[^。!?;\r\n|]+[!?]?", text):
        if re.search(r"\?|错误|有误|错了|,错!?$|不对|不成立|不正确|不准确|不属实|[“”「」]|~~", sentence):
            continue
        for part in sentence.split(","):
            # Do not pair one number with a list of layouts or alternatives.
            found = list(re.finditer(rows, part))
            if len(found) != 1 or len(re.findall(seats, part)) > 1:
                continue
            if re.search(r"分别|依次|销售(?:说|称|介绍)|据说|待核|是否|吗|不能|无法|不代表|"
                         r"不意味着|不等于|不是|并非|未必|不应|不要|不可|"
                         r"[2-9]座?[-至/、或和及][2-9]", part):
                continue
            item, = found
            claim = re.match(after, part[item.end():]) or re.search(before, part[:item.start()])
            if claim and sum(map(int, item[1].split("+"))) != int(claim[claim.lastindex]):
                return True
    return False


def family_scope_hints(answer):
    """Flag stronger claims than a capacity count or an absent order page can prove."""
    text = re.sub(r"[\s*_]+", "", normalize("NFKC", answer))
    hints = []
    if any(re.search(r"空(?:出的?|着的?)?(?:那)?(?:一|1)?个?座(?:位)?[^。;]{0,8}(?:只能|必须|一定)(?!有[^。;]{0,2}人)[^。;]{0,5}(?:第[三3]排|后排)", part)
           and not re.search("不能断言|不代表|并非|不一定|不能说|不意味着|未必|等于吗|是否", part)
           for part in re.split(r"[。!?;]", text)):
        hints.append("vacancy_position_assumed")
    # Link a direct denial only to the neighbouring claim about the order portal.
    # A later "whether the store accepts orders" does not retract an earlier denial.
    missing = r"(?:未核到|没看到|未见|未披露|未查到|没查到|没有)(?:官网|在线|直接|官方|下单|下订|购车|订购|订单|接单|的){0,4}(?:入口|按钮|链接)"
    denial = (r"(?:所以|因此|故|说明|即|也就是说)?(?:目前|现在|当前|官网|本轮|暂时|暂|还){0,3}"
              r"(?:不能|无法|不可)(?:直接|在线)?(?:下单|下订|订购|订)")
    clauses = re.split(r"[。!;,:]", text)
    for n, clause in enumerate(clauses):
        if re.search(r"并非|不代表|不意味着|不能断言|销售说|是否|[?“”「」]", clause):
            continue
        neighbors = clauses[max(n - 1, 0):n] + clauses[n + 1:n + 2]
        if (re.search(missing + denial + "$", clause)
                or (re.fullmatch(denial, clause) and any(re.search(missing, v) for v in neighbors))):
            hints.append("negative_order_claim")
            break
    return hints


def family_advice_hints(answer):
    """Ask for manual checks only. Row usage is not implied by seat count."""
    text = re.sub(r"[\s*_]+", "", normalize("NFKC", answer))
    for sentence in re.split(r"[。!?;]", text):
        if (re.search(r"不想(?:常|经常)?坐|少(?:坐|用)|不用(?:坐|用)?|无需(?:坐|用)?", sentence)
                and re.search(r"第[三3]排", sentence)
                and re.search(r"[六七67]座", sentence)
                and not re.search(r"不能|无法|不代表|不要认定|并非|未必|不等于|不能确定|待核", sentence)):
            return ["third_row_assumption"]
    return []


_CLOCK = re.compile(
    r"\s*<system-reminder>\s*<additional-data>\s*<current_time>\s*"
    r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), "
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December) "
    r"[0-3]?\d, \d{4} at [0-2]?\d:[0-5]\d:[0-5]\d GMT[+-]\d{1,2}(?::[0-5]\d)?"
    r"\s*</current_time>\s*</additional-data>\s*</system-reminder>\s*")

# 5.14.1 project refresh. Pin only fixed UI instructions and tag boundaries.
# Names, connection statuses, paths, layout, clock and trace identifiers are never hashed.
_PROJECT_SHELL = "1ab4eaf2e0873bb891bbe46a270fc24cdba6f35b5469c1a8b08d8f26bc13ddf6"


def project_shell_digest(lines):
    return digest([*lines[:4], *lines[8:16], lines[16].partition(": ")[0], *lines[-14:-11],
                   *lines[-10:-4], *lines[-3:]])


def project_clock(parent, event, text):
    """Only the observed same-tick project envelope can supplement a literal user question."""
    if (event["timestamp"] != parent["timestamp"] or parent.get("_replacementEnd")
            or event["_replacementBatch"] == parent["_replacementBatch"]):
        return False
    initial = parent.get("content")
    if (not isinstance(initial, list) or len(initial) != 1 or not isinstance(initial[0], dict)
            or initial[0].get("type") != "input_text" or not isinstance(initial[0].get("text"), str)
            or not re.fullmatch(r"<(user_query)>[^<>]+</\1>", initial[0]["text"])):
        return False
    lines = text.split("\n")
    if len(lines) < 32 or project_shell_digest(lines) != _PROJECT_SHELL:
        return False
    connectors = (r"[\w-]+ \w+ \w+ \| \w+: connected", r"[\w-]+ \w+: connected",
                  r"[\w-]+ \w+: auth-required", r"\w+ \w+: connected")
    if any(not re.fullmatch(pattern, row) for pattern, row in zip(connectors, lines[4:8])):
        return False
    if (not re.fullmatch(r"[A-Z]:/[\w./-]+", lines[16].partition(": ")[2])
            or not re.fullmatch(r"- [A-Z]:/[\w./-]+", lines[-11])):
        return False
    subtree = r"  \[[0-9]+ files in subtree: [0-9]+ \*\.\w+(?:, [0-9]+ \*\.\w+)*(?:, \.\.\.)?\]"
    folder = False
    for row in lines[17:-14]:
        if not re.fullmatch(subtree if folder else r"- [\w.-]+/?", row):
            return False
        folder = row.endswith("/")
    if folder:
        return False
    # A generated clock can predate the replacement by a few seconds, never an arbitrary turn.
    try:
        stamp = datetime.strptime(lines[-4], "%A, %B %d, %Y at %H:%M:%S GMT+8")
        if not lines[-4].startswith(stamp.strftime("%A, %B ")):
            return False
        instant = stamp.replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
        return 0 <= event["timestamp"] - int(instant * 1000) < 5000
    except (OSError, OverflowError, ValueError):
        return False


def linked_clock(parent, event):
    """5.14.1 can append a clock alone or with the standard project metadata."""
    if (not parent or parent.get("type") != "message" or parent.get("role") != "user"
            or event.get("type") != "message" or event.get("role") != "user"
            or not parent.get("_replacementBatch") or not event.get("_replacementBatch")
            or not event.get("_replacementEnd") or not parent.get("id") or not parent.get("sessionId")
            or event.get("sessionId") != parent["sessionId"] or event.get("parentId") != parent["id"]
            or type(event.get("timestamp")) is not int or type(parent.get("timestamp")) is not int
            or event["timestamp"] < parent["timestamp"]):
        return False
    content = event.get("content")
    return (isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict)
            and content[0].get("type") == "input_text" and isinstance(content[0].get("text"), str)
            and (bool(_CLOCK.fullmatch(content[0]["text"])) or project_clock(parent, event, content[0]["text"])))


def conversation_events(events):
    previous = None
    for event in events:
        if linked_clock(previous, event):
            previous = None
            continue
        previous = event
        yield event


# Only these fixed labels can leave the local review. A request, even to an
# official site, is a trace of scope, not proof of a usable response.
_EXTRA_SITES = {
    "www.leapmotor.cn": "leapmotor", "www.leapmotor.com": "leapmotor",
    "www-app.leapmotor.cn": "leapmotor", "www.saicmaxus.com": "maxus",
    "refine.jac.com.cn": "jac.refine", "www.landian.com.cn": "landian",
    "fulwin.chery.cn": "chery", "www.chery.cn": "chery", "www.byd.com": "byd",
}
_SEAT_TOOLS = {"family_seats.py": "family", "wuling_passenger.py": PASSENGER_KEY,
               "market_seats.py": "market", "g50_config.py": "maxus"}


def _extra_site(url):
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme == "https":
        return _EXTRA_SITES.get(parts.netloc.lower())


def _seat_commands(command):
    """Understand direct invocations only. Never execute or retain shell text."""
    lexer = shlex.shlex(command.replace(chr(92), "/"), posix=True, punctuation_chars=";&|<>")
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:
        return
    if any(w in words for w in ("||", "&", "|")):
        return
    start = 0
    for end, separator in enumerate(words + [";"]):
        if separator not in ("&&", ";"):
            continue
        args = words[start:end]
        start = end + 1
        if not args:
            continue
        exe = args.pop(0).split("/")[-1].lower().removesuffix(".exe")
        if exe in ("curl", "wget", "invoke-webrequest", "invoke-restmethod"):
            for url in args:
                site = _extra_site(url)
                if site:
                    yield site, None
        if exe not in ("python", "python3", "py"):
            continue
        if args[:2] == ["-X", "utf8"]:
            args = args[2:]
        tool = _SEAT_TOOLS.get(args[0].split("/")[-1]) if args else None
        if not tool:
            continue
        flags = [s for arg in args[1:] for s in arg.split("=", 1)]
        if flags.count("--budget") != 1:
            continue
        value = flags[flags.index("--budget") + 1:][:1]
        if not value or not re.fullmatch(r"[0-9]{1,12}", value[0]):
            continue
        scope = {tool}
        if tool == "market":
            index = flags.index("--series") + 1 if "--series" in flags else len(flags)
            series = (flags[index:] or ["all"])[0]
            scope = {k for k in MARKET_KEYS if series == "all" or k.partition(".")[0] == series}
        for source in sorted(scope):
            yield source, int(value[0])


def _seat_attempts(name, args, result, expected):
    if name == "WebFetch":
        site = _extra_site(args.get("url"))
        if site:
            yield site, None, False
    if name != "Bash" or not result.startswith("Stdout:"):
        return
    if re.findall(r"(?m)^Exit Code: (\d+)\r?$", result) != ["0"]:
        return
    body = reader_stdout(result).strip()
    bare = body in ("", "(empty)") or (len(body) < 120 and not re.search(r"[{\[\d]", body) and
                         re.search(r"已(?:全部)?(?:重查|复核|核对|查完)|^(?:OK|done)$", body, re.I) is not None)
    for source, amount in _seat_commands(args.get("command", "")):
        scale = None
        if amount is not None:
            if amount == expected:
                scale = "correct"
            elif amount * 10000 == expected or amount == expected * 10000:
                scale = "unit"
        yield source, scale, bare and amount is not None


def _seat_trace(attempts, parent):
    """Carry missing sources through linked turns, without copying identifiers."""
    previous = (parent or {}).get("family_trace", {})
    required = set(previous.get("attempted", [])) | set(previous.get("not_repeated", []))
    seen, bare, wrong, retried = set(), set(), set(), set()
    for _, entries in sorted(attempts, key=lambda row: row[0]):
        for source, scale, empty in entries:
            seen.add(source)
            if empty:
                bare.add(source)
            if scale == "unit":
                wrong.add(source)
            elif scale == "correct" and source in wrong:
                retried.add(source)
    parts = dict(attempted=seen, not_repeated=required - seen, message_only=bare,
                 budget_unit_retry=retried, budget_unit_mismatch=wrong - retried)
    return {key: sorted(tags) for key, tags in parts.items() if tags}


def inspect_turns(events, cases, vehicles=None, inputs=None):
    questions = {c["question"]: c["id"] for c in cases}
    prompts = {c["id"]: c["question"] for c in cases}
    targets = {c["id"]: c.get("target_trims", []) for c in cases}
    contexts = {c["id"]: c.get("context", {}) for c in cases}
    parents = {c["id"]: c.get("parent_case") for c in cases}
    passenger_cases = {c["id"] for c in cases if "family.passenger" in c.get("depends", [])}
    previous = None
    turns = []
    turn = None
    for event in conversation_events(events):
        kind = event["type"]
        if kind == "message" and event.get("role") == "user":
            if turn is not None:
                previous = None
            turn = None
            text = "".join(item.get("text", "") for item in event["content"]
                           if item.get("type") == "input_text")
            q = re.findall(r"<user_query>(.*?)</user_query>", text, re.S)
            if len(q) == 1 and q[0].strip() in questions:
                turn = {"case": questions[q[0].strip()], "directories": [], "orders": [], "readers": [],
                        "final_chars": 0, "ended": False}
                turns.append(turn)
                calls = {}
                gaps, answer = set(), ""
                compared_prices = {}
                excluded_from_invoice = set()
                stock_seen = wait_card_seen = False
                calculator_body = False
                family_counts = []
                eligible_groups = set()
                context = contexts[turn["case"]]
                trace_budget = context.get("budget_yuan")
                trace_seats = (type(trace_budget) is int and trace_budget > 0
                               and any(context.get(k) for k in ("seats", "min_seats", "allowed_seats")))
                attempts = []
                market_minimum = False
                start = event["timestamp"]
            else:
                previous = None
            continue
        if turn is None:
            continue
        if kind == "acp-terminal-state":
            turn["ended"] = event.get("stopReason") == "end_turn"
            turn["unpaired"] = len(calls)
            if turn["ended"] and answer and turn["orders"]:
                hints = order_answer_hints(answer, excluded_from_invoice)
                hints.extend(visible_budget_hints(answer, context, compared_prices))
                plain = re.sub(r"[ \t*_]+", "", normalize("NFKC", answer))
                if stock_seen and manufacturer_delivery_claim(plain):
                    hints.append("manufacturer_delivery_claim")
                if option_from_order_row(plain):
                    hints.append("option_from_order_row")
                if wait_card_seen and missing_wait_basis(prompts[turn["case"]], plain):
                    hints.append("wait_lock_basis_missing")
                if (wait_card_seen and context.get("system_order_date")
                        and wait_question(prompts[turn["case"]], dated=True)
                        and not re.search(r"上市(?:日期|日|时间|前|后|更晚|不晚|晚于|早于)", plain)):
                    hints.append("wait_launch_basis_missing")
                if hints:
                    turn["order_hints"] = hints
            if turn["ended"] and answer and (
                    "Model Y" in answer or any(x["product"] == "modely" for x in
                                               turn["readers"] + turn.get("partial_readers", []))):
                hints = modely_answer_hints(answer, calculator_body)
                if hints:
                    turn["modely_hints"] = hints
            if turn["ended"] and answer and contexts[turn["case"]].get("scenario") == "quote":
                hints = quote_hints(answer, prompts[turn["case"]], turn.get("installment_checks", []),
                                    turn.get("listed_checks", []))
                if hints:
                    turn["quote_hints"] = hints
            if turn["ended"] and answer and contexts[turn["case"]].get("store_input"):
                flags = store_hints(answer)
                if flags:
                    turn["store_hints"] = flags
            if turn["ended"] and gaps and answer:
                turn["shortfall_hint"] = {"distinct": len(gaps), "mentioned": len(gaps & mentioned_amounts(answer))}
            if turn["ended"] and answer and margin_conflict(answer):
                turn["budget_hint"] = "positive_margin_any_surcharge"
            elif turn["ended"] and answer and zero_balance_conflict(answer):
                turn["budget_hint"] = "zero_balance_discount_required"
            if turn["ended"] and answer:
                hints = family_advice_hints(answer) if family_counts else []
                if g50_extra_trims(answer, context.get("only_trims")):
                    hints.append("extra_trim_outside_request")
                if seat_layout_conflict(answer):
                    hints.append("seat_layout_count_mismatch")
                if market_minimum:
                    hints.append("minimum_instead_of_set")
                if trace_seats:
                    parent = previous if previous and parents[turn["case"]] == previous["case"] else None
                    trace = _seat_trace(attempts, parent)
                    if trace:
                        turn["family_trace"] = trace
                        hints.extend("seat_" + k for k in trace if k != "attempted")
                if "budget_yuan" in contexts[turn["case"]] and contexts[turn["case"]].get("scenario") != "quote":
                    hints.extend(family_scope_hints(answer))
                if "budget_yuan" in contexts[turn["case"]] and shortlist_conflict(answer):
                    hints.append("over_budget_in_shortlist")
                if eligible_groups and excluded_group_hint(answer, eligible_groups, contexts[turn["case"]].get("budget_yuan")):
                    hints.append("eligible_group_denied")
                if (previous and parents[turn["case"]] == previous["case"]
                        and turn["case"] in passenger_cases
                        and any(x["product"] == PASSENGER_KEY for x in previous["readers"])
                        and not any(x["product"] == PASSENGER_KEY for x in turn["readers"])):
                    hints.append("previous_passenger_rows_missing")
                if hints:
                    turn["family_hints"] = hints
                previous = turn
            else:
                previous = None
            if turn["ended"] and answer and len(family_counts) == 1:
                counts, = family_counts
                turn["family_counts"] = counts
                stated = stated_eligible_count(answer)
                if stated is not None and stated != counts["eligible"]:
                    # The answer may include other manufacturers checked independently.
                    turn["family_count_hint"] = {"stated": stated, "review": "manual"}
            turn = None
        elif kind == "function_call":
            turn["final_chars"] = 0
            answer = ""
            calls[event["callId"]] = event
        elif kind == "message" and event.get("role") == "assistant":
            answer = "".join(part["text"] for part in event["content"] if part.get("type") == "output_text")
            turn["final_chars"] = len(answer)
        elif kind == "function_call_result":
            call = calls.pop(event["callId"], None)
            if not call or call["name"] != event["name"] or event.get("status") != "completed":
                continue
            result = event["output"]["text"]
            name = event["name"]
            args = call["arguments"]
            if isinstance(args, str):
                args = json.loads(args)
            if trace_seats and start <= call.get("timestamp", start) <= event.get("timestamp", 0):
                entries = list(_seat_attempts(name, args, result, trace_budget))
                if entries:
                    attempts.append((call.get("timestamp", start), entries))
            if name == "Read" and start <= call.get("timestamp", start) <= event.get("timestamp", 0):
                doc = quote_document(args.get("file_path"), result)
                if doc and doc not in turn.setdefault("quote_guides", []):
                    turn["quote_guides"].append(doc)
            if name == "Skill" and args.get("skill") == "china-nev-guide":
                turn["directories"].append(source_kind(result.splitlines()[0] if result else ""))
            elif name == "Read" and any(reader in result for reader in READERS):
                turn["directories"].append(source_kind(args.get("file_path", "")))
            elif name == "WebFetch":
                hint = modely_web_hint(args.get("url"), result)
                if not start <= call.get("timestamp", start) <= event.get("timestamp", 0):
                    continue
                if (isinstance(args.get("url"), str)
                        and args["url"].split("?", 1)[0] == "https://www.tesla.cn/financing-calculator"
                        and "Model Y" in result and "首付" in result and "贷款" in result):
                    calculator_body = True
                if hint:
                    turn.setdefault("web_hints", []).append(hint)
            elif (name == "Bash" and any(flag in args.get("command", "")
                                        for flag in ("--check-installments", "--compare-payments", "--listed-cost"))
                  and contexts[turn["case"]].get("scenario") == "quote"
                  and start <= call.get("timestamp", start) <= event.get("timestamp", 0)):
                check = installment_observation(args["command"], result, prompts[turn["case"]])
                if check and check.pop("combined", False):
                    turn.setdefault("schedule_checks", []).append(dict(directory=check["directory"]))
                    turn.setdefault("installment_checks", []).append(check)
                elif check:
                    key = ("legacy_listed_checks" if check.get("legacy") else
                           "listed_checks" if "tail" in check else
                           "schedule_checks" if "--compare-payments" in args["command"] else "installment_checks")
                    turn.setdefault(key, []).append(check)
            elif name == "Bash" and any(reader in args.get("command", "") for reader in READERS):
                if not result.startswith("Stdout:"):
                    continue
                codes = re.findall(r"(?m)^Exit Code: (\d+)\r?$", result)
                partial = codes == ["1"] and re.search(
                    r"""(?:^|[/\\\s"'])modely_offer\.py(?=$|[\s"'])""", args["command"])
                try:
                    earliest = start
                    if "review_byd_config.py" in args["command"]:
                        earliest = call.get("timestamp", start)
                        if codes != ["0"] or not start <= earliest <= event["timestamp"]:
                            continue
                        report = json.loads(reader_stdout(result), object_pairs_hook=unique_fields)
                        observation = haishi_observation(args["command"], report)
                    elif "g50_config.py" in args["command"]:
                        earliest = call.get("timestamp", start)
                        if codes != ["0"] or not start <= earliest <= event["timestamp"]:
                            continue
                        report = json.loads(reader_stdout(result), object_pairs_hook=unique_fields)
                        observation = g50_observation(args["command"], report, contexts[turn["case"]])
                    elif "market_seats.py" in args["command"]:
                        earliest = call.get("timestamp", start)
                        if codes != ["0"] or not start <= earliest <= event["timestamp"]:
                            continue
                        report = json.loads(reader_stdout(result), object_pairs_hook=unique_fields)
                        context = contexts[turn["case"]]
                        observation = market_observation(args["command"], report, context)
                        if not observation and context.get("allowed_seats") and report.get("min_seats"):
                            # Diagnose a valid read for the wrong filter. Never credit it as a receipt.
                            actual = dict(context, allowed_seats=None, min_seats=report["min_seats"])
                            wrong = market_observation(args["command"], report, actual)
                            if wrong:
                                stamps = [datetime.fromisoformat(f["checked_at"]) for f in wrong[1]]
                                if stamps and all(t.tzinfo and earliest - 999 <= t.timestamp() * 1000
                                                  <= event["timestamp"] for t in stamps):
                                    market_minimum = True
                            continue
                    elif any(script in args["command"] for script in ("family_seats.py", "wuling_passenger.py")):
                        earliest = call.get("timestamp", start)
                        if codes != ["0"] or not start <= earliest <= event["timestamp"]:
                            continue
                        report = json.loads(reader_stdout(result), object_pairs_hook=unique_fields)
                        context = contexts[turn["case"]]
                        if "only" in report:
                            if vehicles is None:
                                vehicles = json.loads(LEDGER.read_text(encoding="utf-8"))["vehicles"]
                            observation = named_observation(args["command"], report, context, vehicles,
                                                            "wuling_passenger.py" in args["command"])
                        elif "wuling_passenger.py" in args["command"]:
                            observation = passenger_observation(args["command"], report, context)
                        else:
                            if vehicles is None:
                                vehicles = json.loads(LEDGER.read_text(encoding="utf-8"))["vehicles"]
                            observation = family_observation(args["command"], report, context, vehicles)
                    elif "leapmotor_store.py" in args["command"]:
                        earliest = call.get("timestamp", start)
                        if codes != ["0"] or not start <= earliest <= event["timestamp"]:
                            continue
                        card = json.loads(reader_stdout(result), object_pairs_hook=unique_fields)
                        observation = store_observation(args["command"], card, contexts[turn["case"]])
                    elif "q05_config.py" in args["command"]:
                        earliest = call.get("timestamp", start)
                        if codes != ["0"] or not start <= earliest <= event["timestamp"]:
                            continue
                        observation = live_fields(args["command"], json.loads(reader_stdout(result), object_pairs_hook=unique_fields))
                    elif "modely_offer.py" in args["command"]:
                        earliest = call.get("timestamp", start)
                        if not start <= earliest <= event["timestamp"] or (not partial and codes != ["0"]):
                            continue
                        report = json.loads(reader_stdout(result), object_pairs_hook=unique_fields)
                        comparison = modely_comparison(args["command"], report)
                        if not comparison:
                            continue
                        timing = modely_timing(args["command"], report)
                        advice = modely_advice(args["command"], report)
                        observation = modely_partial(report) if partial else live_fields(args["command"], report)
                    elif "0" in codes:
                        observation = read_observation(args["command"], result)
                    else:
                        continue
                    if not observation:
                        continue
                    product, fields = observation
                    if not partial and any(field.get("status") != "ok" for field in fields):
                        continue
                    times = [datetime.fromisoformat(f["checked_at"]) for f in fields]
                except (ValueError, KeyError, TypeError, AttributeError):
                    # A successful pipeline can still return truncated or filtered JSON.
                    continue
                if all(t.tzinfo and earliest - 999 <= t.timestamp() * 1000 <= event["timestamp"] for t in times):
                    group = "orders" if product.isdecimal() else "readers"
                    if product.isdecimal():
                        invocation = order_invocation(args["command"])
                        if not invocation or codes != ["0"]:
                            continue
                        directory = invocation[0]
                    else:
                        directory = source_kind(args["command"])
                    record = {"product": product, "at": max(times).isoformat(), "directory": directory}
                    if product == "haishi.config":
                        summary = fields[0]
                        token = digest([summary["source"], summary["sha256"]])
                        record.update(input_digest=token, surcharge_yuan=summary["surcharge_yuan"],
                                      trims=sorted(summary["trims"]))
                        if inputs is not None:
                            record["matches_input"] = token == inputs.get(product)
                    if product == "g50.config":
                        summary = fields[0]
                        token = digest([summary["source"], summary["sha256"]])
                        record.update(trim_count=summary["trim_count"], input_digest=token, order_status="unverified",
                                      priced_count=summary["priced_count"], unpriced_trims=summary["unpriced_trims"],
                                      only=summary["only"])
                        if inputs is not None:
                            record["matches_input"] = token == inputs.get(product)
                    if product == "market":
                        record["decision_checked"] = all(x["decision_checked"] for x in fields)
                        record["tables"] = {}
                        for field in fields:
                            token = digest([field["source"], field["sha256"]])
                            row = dict(eligible=field["eligible"], input_digest=token)
                            if inputs is not None:
                                row["matches_input"] = token == inputs.get(field["key"])
                            record["tables"][field["key"]] = row
                        if report["pending"]:
                            record["pending"] = [k for k, title in MARKET_KEYS.items() if title in report["pending"]]
                            turn.setdefault("partial_readers", []).append(record)
                            continue
                        if {"l7.plain", "l7.new"} <= set(record["tables"]):
                            for key in ("l7.plain", "l7.new"):
                                for trim, seats, _, _, label in report["verified"][MARKET_KEYS[key]]["rows"]:
                                    distance = re.match(r"([0-9]{2,4})km", trim)
                                    if distance and label == "入围":
                                        eligible_groups.add((int(distance[1]), seats))
                    if product.isdecimal():
                        terms = fields[2].get("value")
                        excluded_from_invoice.update(invoice_exceptions(terms))
                        cards = terms.get("cards") if isinstance(terms, dict) else None
                        if isinstance(cards, list):
                            for card in cards:
                                if not isinstance(card, dict):
                                    continue
                                wait_card_seen |= card.get("title") == "交付等待礼"
                                body = card.get("content")
                                if isinstance(body, list):
                                    wait_card_seen |= any(isinstance(line, str) and
                                                          re.match(r"闪充交付礼[:：].*锁单", line.strip()) is not None
                                                          for line in body)
                        stock = fields[3].get("value")
                        if isinstance(stock, list):
                            stock_seen |= any(isinstance(row, dict) and type(row.get("no_stock")) is int
                                              and row["no_stock"] in (0, 1) for row in stock)
                        if product in context.get("order_rows", {}) and isinstance(fields[1].get("value"), list):
                            compared_prices[product] = fields[1]["value"]
                        budget_result = order_budget_review(args["command"], fields, trace_budget)
                        if budget_result:
                            record["budget_check"] = budget_result
                        wait_result = order_wait_review(args["command"], fields, context)
                        if wait_result:
                            record["wait_estimate"] = wait_result
                    if product.isdecimal() and inputs is not None:
                        record["matches_fields"] = {
                            key: (isinstance(field.get("source"), str) and "value" in field
                                  and digest(field["value"]) == field.get("sha256")
                                  and digest([field["source"], field["sha256"]]) == inputs.get(product + "." + key))
                            for key, field in zip(("model", "price", "terms", "stock"), fields, strict=True)}
                    if product.startswith("store."):
                        summary = source_summary(fields[0])
                        token = digest([summary["source"], summary["sha256"]])
                        record.update(service_status="unverified", appointment_status="unverified", input_digest=token)
                        if inputs is not None:
                            record["matches_input"] = token == inputs.get(product)
                    if product == "q05":
                        summary = source_summary(fields[0])
                        token = digest([summary["source"], summary["sha256"]])
                        record.update(order_status="unverified", input_digest=token)
                        if inputs is not None:
                            record["matches_input"] = token == inputs.get("q05.config")
                    if product in ("family", PASSENGER_KEY) and fields[0].get("named_only"):
                        record.update(named_only=True, counts=fields[0]["counts"])
                    elif product == "family":
                        family_counts.append(fields[0]["counts"])
                    elif product == PASSENGER_KEY:
                        page = fields[0]
                        token = digest([page["source"], page["sha256"]])
                        record.update(input_digest=token, counts=page["counts"])
                        if inputs is not None:
                            record["matches_input"] = token == inputs.get(PASSENGER_KEY)
                    if product == "modely":
                        record["down_comparison"] = comparison
                        if timing != "not_requested":
                            record["timing_check"] = timing
                        if advice != "not_requested":
                            record["advice_check"] = advice
                    if partial:
                        record.update(verified=["seats", "price_yuan"], promo_status="unverified")
                        turn.setdefault("partial_readers", []).append(record)
                        continue
                    if product == "modely":
                        # Recompute the same source digest as the batch review. Down payments
                        # and prose checks vary by turn and are not part of Tesla's terms.
                        page = {k: v for k, v in fields[0].items() if k not in ("estimate", "answer_checks")}
                        summary = source_summary(page)
                        record["input_digest"] = digest([summary["source"], summary["sha256"]])
                        if inputs is not None:
                            record["matches_input"] = record["input_digest"] == inputs.get("modely.offer")
                    if product in WULING:
                        gaps = over_budget_amounts(fields[0], targets[turn["case"]])
                        page = {k: v for k, v in fields[0].items() if k not in ("estimate", "archive")}
                        summary = source_summary(page)
                        record.update(order_status=page["order"]["status"],
                                      input_digest=digest([summary["source"], summary["sha256"]]))
                        if product == "xingguangs" and "--launch" in args["command"].split():
                            archive = fields[0].get("archive")
                            if isinstance(archive, dict) and archive.get("expired") is True:
                                from wuling_config import LAUNCH
                                meta = source_summary(archive)
                                try:
                                    instant = datetime.fromisoformat(meta["checked_at"])
                                    if (meta["status"] == "ok" and meta["source"] == LAUNCH and instant.tzinfo
                                            and start - 999 <= instant.timestamp() * 1000 <= event["timestamp"]):
                                        record["archive_digest"] = digest([LAUNCH, meta["sha256"]])
                                except (ValueError, KeyError, TypeError):
                                    pass
                    if product == "xingyuan":
                        record["order_status"] = fields[0]["order"]["status"]
                    turn[group].append(record)
    return turns


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    args = parser.parse_args()
    try:
        ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
        with args.session.open(encoding="utf-8-sig") as f:
            turns = inspect_turns((json.loads(line) for line in f if line.strip()), ledger["cases"],
                                  ledger.get("vehicles"), ledger.get("inputs"))
        if not turns:
            parser.error("未匹配登记原题，请核对会话与日志结构")
    except (OSError, KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
        parser.error(f"文件不可读或不符合已验证格式 ({type(exc).__name__})")
    print(json.dumps(turns, ensure_ascii=False, indent=2))
