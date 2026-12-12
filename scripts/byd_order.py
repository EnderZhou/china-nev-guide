"""Check one BYD product against the two public order feeds, once per invocation."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
from http.client import HTTPException
import json
import re
from urllib.request import Request, urlopen


BASE = "https://cms-api.byd.com/car/byd/cn/"


def fetch(url):
    request = Request(url, headers={"Cache-Control": "no-cache"})
    try:
        with urlopen(request, timeout=15) as response:
            if response.geturl() != url:
                raise ValueError("官方接口发生重定向")
            payload = json.load(response)
        if (not isinstance(payload, dict) or type(payload.get("code")) is not int
                or payload["code"] != 0 or payload.get("isSuccess") is not True):
            raise ValueError("接口未确认成功")
        data, error = payload.get("data"), None
    except (OSError, HTTPException, ValueError) as exc:
        data, error = None, f"本轮请求或解析失败（{type(exc).__name__}）"
    return {"source": url, "checked_at": datetime.now().astimezone().isoformat(timespec="seconds")}, data, error


def evidence(source, value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return dict(source, status="ok", value=value, sha256=hashlib.sha256(encoded).hexdigest())


def unknown(source, reason):
    return dict(source, status="unverified", reason=reason)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def lines(value):
    if not isinstance(value, list) or not value or not all(map(text, value)):
        raise ValueError("权益正文缺失")
    return [line.strip() for line in value]


def terms(item, goods_id):
    rights = item["carRights"]
    if str(rights["goodsId"]) != goods_id or not text(rights["title"]):
        raise ValueError("权益商品不符")
    cards = rights["cards"]
    if not isinstance(cards, list) or not cards or not all(text(card["title"]) for card in cards):
        raise ValueError("权益卡缺失")
    return {"title": rights["title"], "content": lines(rights["content"]),
            "cards": [{"title": card["title"], "content": lines(card["content"])} for card in cards]}


def trims(rows, goods_id):
    if not isinstance(rows, list) or not rows:
        raise ValueError("未读到版型")
    by_id = {}
    for row in rows:
        key = str(row["attrId"])
        if (str(row["goodId"]) != goods_id or row["type"] != "车型" or not text(row["name"])
                or not key.isdecimal() or key in by_id):
            raise ValueError("版型身份不一致")
        by_id[key] = row
    return [(dict(attrId=key, name=row["name"]), row) for key, row in sorted(by_id.items())]


def price(row):
    amount = row["price"]
    if type(amount) not in (int, float) or not amount > 0 or not float(amount).is_integer():
        raise ValueError("无有效元价")
    labels = {key: row[key] for key in ("priceRemark", "priceRemarkView")}
    expected = {str(int(amount)), f"{int(amount):,}"}
    if any(not text(label) or label.strip().removesuffix("起") not in expected
           for label in labels.values()):
        raise ValueError("价格与展示字段不一致")
    return dict(labels, yuan=int(amount), starting_price=any("起" in label for label in labels.values()))


def stock(row):
    flag = row["no_stock"]
    if type(flag) is not int or flag not in (0, 1):
        raise ValueError("缺少有效供货标记")
    return {"no_stock": flag}


def check_order(goods_id, expected_model):
    goods_id = str(goods_id)
    if not re.fullmatch("[1-9][0-9]*", goods_id) or not text(expected_model):
        raise ValueError("需要正整数商品编号和官网商品全称")
    urls = [f"{BASE}{method}?goodsId={goods_id}"
            for method in ("getGoodsInfoById", "getFinanceGoodsAttrListByPid")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        (info, data, info_error), (listing, rows, list_error) = pool.map(fetch, urls)

    # The trim feed only identifies the parent by ID. Never infer its full name from trim names.
    try:
        items = data["goodsinfoList"]["items"]
        if not isinstance(items, list) or len(items) != 1:
            raise ValueError
        item = items[0]
        if str(item["id"]) != goods_id or item["name"] != expected_model:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        reason = info_error or "商品为空、不唯一或编号及车型全称不匹配"
        return {"model": unknown(info, reason), "terms": unknown(info, reason),
                "price": unknown(listing, list_error or "车型身份待核"),
                "stock": unknown(listing, list_error or "车型身份待核")}

    result = {"model": evidence(info, {"goodsId": goods_id, "name": expected_model})}
    try:
        result["terms"] = evidence(info, terms(item, goods_id))
    except (KeyError, TypeError, ValueError):
        result["terms"] = unknown(info, "权益商品编号、权益卡或细则待核")
    try:
        matched = trims(rows, goods_id)
    except (KeyError, TypeError, ValueError):
        reason = list_error or "版型为空、重复或商品不匹配"
        return dict(result, price=unknown(listing, reason), stock=unknown(listing, reason))
    for field, read in (("price", price), ("stock", stock)):
        try:
            result[field] = evidence(listing, [dict(identity, **read(row)) for identity, row in matched])
        except (KeyError, TypeError, ValueError, OverflowError):
            result[field] = unknown(listing, "版型字段缺失或冲突")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("goods_id", help="官网商品编号")
    parser.add_argument("expected_model", help="官网商品全称，包含年款与代际")
    args = parser.parse_args()
    try:
        result = check_order(args.goods_id, args.expected_model)
    except ValueError as exc:
        parser.error(str(exc))
    # Keep complete order evidence when a client limits the number of output lines.
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0 if all(field["status"] == "ok" for field in result.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
