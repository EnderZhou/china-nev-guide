"""Filter exact trims using evidence supplied from the current lookup."""

import json
import re
import sys
from decimal import Decimal


PRICE = re.compile(
    r"(?P<label>(?:全国)?建议零售价|统一零售价|统一指导价|上市指导价|官方指导价|厂商指导价|市场指导价|"
    r"指导价|零售价|上市价格|上市价|裸车价|订单列价|厂商定价|组合选装价|选装价)"
    r"(?:\s*[/／]\s*(?P<header_unit>万元|元)|[（(](?P<paren_unit>万元|元)[）)])?"
    r"\s*[:：]?\s*[¥￥]?\s*"
    r"(?P<amount>\d{1,3}(?:[,，]\d{3})+|\d+(?:\.\d+)?)\s*(?P<unit>万元|万|元)?"
)


def confirmed_price_label(excerpt, value, *, starting=False):
    if re.search(r"\bBaaS\b|租电|电池租用|电池租赁", excerpt, re.IGNORECASE):
        return None
    matches = list(PRICE.finditer(excerpt))
    if len(matches) != 1:
        return None
    match = matches[0]
    suffix = excerpt[match.end():]
    if starting:
        if not re.fullmatch(r"\s*起\s*", suffix):
            return None
    elif re.match(r"\s*(?:起|[\d,.，]|(?:[-–—~～/／、]|至|或)\s*\d)", suffix):
        return None
    amount = Decimal(match["amount"].replace(",", "").replace("，", ""))
    unit = match["unit"] or match["header_unit"] or match["paren_unit"]
    if amount * (10_000 if unit in {"万", "万元"} else 1) == value:
        return match["label"]
    return None


SEAT_COUNT = re.compile(
    r"(?:座位数|核定载人数|额定载客人数|乘员数)\s*(?:[（(][^）)]*[）)])?\s*[:：]?\s*(?P<capacity>\d+)"
    r"|(?:\d+\s*门\s*|车身结构\s*[:：]?\s*)(?P<body>\d+)\s*座"
)
ADDITIONAL_SEAT_COUNT = re.compile(r"\s*(?:座|人|个)?\s*(?:[/／、,，~～–—-]|至|或)?\s*\d")


def confirmed_seats(excerpt, value):
    matches = list(SEAT_COUNT.finditer(excerpt))
    if len(matches) != 1:
        return False
    match = matches[0]
    return (
        int(match["capacity"] or match["body"]) == value
        and not ADDITIONAL_SEAT_COUNT.match(excerpt[match.end():])
    )


def current_evidence(item, *, minimum=1):
    return (
        item.get("kind") == "current_official_body"
        and item.get("url", "").startswith("https://")
        and item.get("excerpt", "").strip()
        and type(item.get("value")) is int
        and item["value"] >= minimum
    )


def screen(rows, budget, seats):
    if type(budget) is not int or budget <= 0 or type(seats) is not int or seats <= 0:
        raise ValueError("budget and seats must be positive integers")
    result = {"eligible": [], "pending": [], "excluded": []}
    for row in rows:
        price = row.get("price", {})
        capacity = row.get("seats", {})
        label = confirmed_price_label(price["excerpt"], price["value"]) if current_evidence(price) else None
        if label in {"组合选装价", "选装价"}:
            label = None
        seats_verified = current_evidence(capacity) and confirmed_seats(capacity["excerpt"], capacity["value"])
        total = price.get("value") if label is not None else None
        starting_label = None
        if label is None and current_evidence(price):
            starting_label = confirmed_price_label(price["excerpt"], price["value"], starting=True)
            if starting_label in {"组合选装价", "选装价"}:
                starting_label = None
        base_over_budget = (label is not None or starting_label is not None) and price["value"] > budget
        if "required_options" in row and total is not None:
            options = row["required_options"]
            if options and all(
                current_evidence(option, minimum=0)
                and confirmed_price_label(option["excerpt"], option["value"]) in {"组合选装价", "选装价"}
                for option in options
            ):
                total += sum(option["value"] for option in options)
            else:
                total = None
        candidate = dict(row)
        if "required_options" in row and total is not None:
            candidate["configured_price"] = total
        if label is not None:
            candidate["price_label"] = label
        if starting_label is not None:
            candidate["starting_price"] = price["value"]
            if base_over_budget:
                candidate["minimum_budget_overage"] = price["value"] - budget
        if base_over_budget or (total is not None and total > budget) or (seats_verified and capacity["value"] != seats):
            bucket = "excluded"
        elif total is None or not seats_verified:
            bucket = "pending"
        else:
            bucket = "eligible"
        if total is not None and bucket != "pending":
            candidate["budget_remaining"] = budget - total
        result[bucket].append(candidate)
    return result


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python screen_verified_trims.py INPUT.json")
    with open(sys.argv[1], encoding="utf-8-sig") as source:
        data = json.load(source)
    print(json.dumps(screen(data["trims"], data["budget"], data["seats"]), ensure_ascii=True, indent=2))
