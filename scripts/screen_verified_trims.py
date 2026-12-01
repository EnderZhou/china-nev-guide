"""Filter exact trims using evidence supplied from the current lookup."""

import json
import re
import sys
from decimal import Decimal


PRICE = re.compile(
    r"(?P<label>(?:全国)?建议零售价|统一指导价|上市指导价|官方指导价|厂商指导价|市场指导价|"
    r"指导价|零售价|上市价格|上市价|裸车价|厂商定价)"
    r"(?:\s*[/／]\s*(?P<header_unit>万元|元)|[（(](?P<paren_unit>万元|元)[）)])?"
    r"\s*[:：]?\s*[¥￥]?\s*"
    r"(?P<amount>\d{1,3}(?:[,，]\d{3})+|\d+(?:\.\d+)?)\s*(?P<unit>万元|万|元)?"
)


def confirmed_price_label(excerpt, value):
    matches = list(PRICE.finditer(excerpt))
    if len(matches) != 1:
        return None
    match = matches[0]
    if re.match(r"\s*(?:起|[\d,.，]|(?:[-–—~～]|至)\s*\d)", excerpt[match.end():]):
        return None
    amount = Decimal(match["amount"].replace(",", "").replace("，", ""))
    unit = match["unit"] or match["header_unit"] or match["paren_unit"]
    if amount * (10_000 if unit in {"万", "万元"} else 1) == value:
        return match["label"]
    return None


def screen(rows, budget, seats):
    if type(budget) is not int or budget <= 0 or type(seats) is not int or seats <= 0:
        raise ValueError("budget and seats must be positive integers")
    result = {"eligible": [], "pending": [], "excluded": []}
    for row in rows:
        price = row.get("price", {})
        capacity = row.get("seats", {})
        evidence = (price, capacity)
        verified = all(
            item.get("kind") == "current_official_body"
            and item.get("url", "").startswith("https://")
            and item.get("excerpt", "").strip()
            and type(item.get("value")) is int
            and item["value"] > 0
            for item in evidence
        )
        if verified:
            count = capacity["value"]
            label = confirmed_price_label(price["excerpt"], price["value"])
            verified = label is not None and bool(re.search(
                rf"(?:座位数|核定载人数|额定载客人数)\s*(?:[（(][^）)]*[）)])?\s*[:：]?\s*{count}(?!\d)"
                rf"|(?:\d+\s*门\s*|车身结构\s*[:：]?\s*){count}\s*座",
                capacity["excerpt"],
            ))
        candidate = dict(row)
        if not verified:
            result["pending"].append(candidate)
            continue
        candidate["price_label"] = label
        candidate["budget_remaining"] = budget - price["value"]
        bucket = "eligible" if capacity["value"] == seats and price["value"] <= budget else "excluded"
        result[bucket].append(candidate)
    return result


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python screen_verified_trims.py INPUT.json")
    with open(sys.argv[1], encoding="utf-8-sig") as source:
        data = json.load(source)
    print(json.dumps(screen(data["trims"], data["budget"], data["seats"]), ensure_ascii=True, indent=2))
