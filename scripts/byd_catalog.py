"""Audit public BYD China navigation separately from rankings and order eligibility."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.client import HTTPException
import json
import re
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from byd_order import BASE, check_catalog_order, check_order
from plan_checks import digest


ORIGIN = "https://www.byd.com"
HOME = ORIGIN + "/cn"
CHANNELS = {"dynastyCar": "王朝", "oceanCar": "海洋"}
ERRORS = (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError)


def require(condition):
    if not condition:
        raise ValueError("无法唯一确认比亚迪中国官网王朝、海洋车型目录")


class Header(HTMLParser):
    def __init__(self):
        super().__init__()
        self.headers = []

    def handle_starttag(self, tag, attrs):
        if tag != "div":
            return
        for key, raw in attrs:
            if key == "data-json" and raw and any(k in raw for k in CHANNELS):
                data = json.loads(raw)
                if isinstance(data, dict) and any(k in data for k in CHANNELS):
                    self.headers.append(data)


def parse_catalog(html):
    reader = Header()
    reader.feed(html)
    reader.close()
    require(len(reader.headers) == 1)
    data, = reader.headers
    require(data["tabType"] == "base" and data["logoLink"] == "/cn")
    require([n["title"] for n in data["navs"] if n["type"] == "car-model"] == list(CHANNELS.values()))
    products = {}
    for section, channel in CHANNELS.items():
        before = len(products)
        for i, group in enumerate(data[section]["navs"]):
            lists = group["carModelData"]
            require(set(lists) == {"bigList", "minCardList", "sellList"})
            for kind, cards in lists.items():
                require(isinstance(cards, list))
                for j, card in enumerate(cards):
                    code, title, page = card["goodsId"], card["title"], card["linkMob"]
                    require(card["type"] == "product" and bool(re.fullmatch("[1-9][0-9]*", code)))
                    require(code not in products and isinstance(title, str) and title.strip())
                    require(re.fullmatch(r"/cn/" + section.removesuffix("Car") +
                                         r"-home/models/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+", page))
                    order = "/cn/order-optional?goods_id=" + code
                    buttons = [b for b in card["btns"] if b.get("btnType") == "order-now"]
                    matched = len(buttons) == 1 and buttons[0].get("btnLink") == order and (
                        buttons[0].get("btnText") == "立即订购")
                    products[code] = {
                        "title": title, "channel": channel, "detail_link": ORIGIN + page,
                        "location": f"{section}.navs[{i}].carModelData.{kind}[{j}]",
                        "order_link": ORIGIN + order if matched else None,
                    }
                    trials = [b for b in card["btns"] if b.get("btnType") == "test-drive"]
                    if len(trials) == 1:
                        url = urlsplit(trials[0].get("btnLink") or "")
                        names = parse_qs(url.query, keep_blank_values=True).get("car_name", [])
                        if (not url.netloc and not url.scheme and url.path == "/cn/test-driver"
                                and len(names) == 1 and names[0].strip() and names[0] != title):
                            products[code]["trial_name"] = names[0]
        require(len(products) > before)
    return products


def read_catalog():
    with urlopen(Request(HOME, headers={"Cache-Control": "no-cache"}), timeout=15) as response:
        require(response.geturl() == HOME)
        return parse_catalog(response.read().decode("utf-8"))


class Detail(HTMLParser):
    """Use the page title and rendered links, ignoring navigation JSON and scripts."""
    def __init__(self):
        super().__init__()
        self.titles, self.order, self.params = [], set(), set()
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
            self.titles.append("")
        if tag == "a":
            link = dict(attrs).get("href") or ""
            if link.startswith("/cn/order-optional?"):
                self.order.add(link)
            if link.startswith("/cn/parameter-comparison?"):
                self.params.add(link)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, text):
        if self.in_title:
            self.titles[-1] += text


def resolve_name(code, card):
    """Use a second label only after checking the identity on the linked model page."""
    if "trial_name" not in card or not card["order_link"]:
        return
    page = Detail()
    url = card["detail_link"]
    with urlopen(Request(url, headers={"Cache-Control": "no-cache"}), timeout=15) as response:
        require(response.geturl() == url)
        page.feed(response.read().decode("utf-8"))
        page.close()
    require(len(page.titles) == 1 and not page.in_title)
    title = page.titles[0].strip()
    trial = card["trial_name"]
    require(title.replace(" ", "") == trial.replace(" ", ""))
    require(page.order == {"/cn/order-optional?goods_id=" + code})
    require(page.params == {"/cn/parameter-comparison?goodsId=" + code})
    card["detail_check"] = dict(title=title, order=page.order.pop(), parameters=page.params.pop(),
                                checked_at=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"))


def expected_name(card):
    return card["trial_name"] if "detail_check" in card else card["title"]


def read_unregistered(code, card):
    """Use both labels in one lookup only after resolving the linked detail page."""
    if "detail_check" in card:
        return check_catalog_order(code, card["trial_name"], title=card["title"],
                                   detail_link=card["detail_link"])
    return check_order(code, card["title"])


def verified_rows(code, card, result, *, allow_alias=False):
    """A missing stock feed cannot cancel independently verified prices."""
    identity = {"goodsId": code, "name": expected_name(card)}
    fields = {}
    for key in ("model", "price", "stock"):
        field = result.get(key, {})
        method = "getGoodsInfoById" if key == "model" else "getFinanceGoodsAttrListByPid"
        if (field.get("status") == "ok" and field.get("source") == f"{BASE}{method}?goodsId={code}"
                and field.get("checked_at") and field.get("sha256") == digest(field.get("value"))):
            fields[key] = field
    model = fields.get("model", {})
    if "alias_check" in model:
        if not allow_alias or "detail_check" not in card:
            return {}
        alias = dict(title=card["title"], trial_name=card["trial_name"],
                     detail_path=urlsplit(card["detail_link"]).path)
        if model["alias_check"] != alias:
            return {}
        identity["name"] = card["title"]
    if model.get("value") != identity:
        return {}
    detail = {"model": identity["name"], "evidence": {
        k: {name: f[name] for name in ("source", "sha256", "checked_at")} for k, f in fields.items()}}
    if "alias_check" in model:
        detail["alias_check"] = model["alias_check"]
    if "price" not in fields:
        return detail
    prices = fields["price"]["value"]
    stock = fields.get("stock", {}).get("value", [])
    keys = {(v["attrId"], v["name"]) for v in prices}
    require(prices and len(keys) == len(prices) == len({v["attrId"] for v in prices}))
    flags = {(v["attrId"], v["name"]): v["no_stock"] for v in stock}
    if set(flags) != keys or len(flags) != len(stock):
        flags = {}
        detail["evidence"].pop("stock", None)
    detail["trims"] = [
        dict(attr_id=v["attrId"], name=v["name"], yuan=v["yuan"], starting_price=v["starting_price"],
             no_stock=flags.get((v["attrId"], v["name"]))) for v in prices]
    return detail


def audit_catalog(registered, orders, cases, passed):
    """Reuse the current batch's orders. Do not retry incomplete calls in the same round."""
    report = dict(source=HOME, scope="比亚迪中国官网首页王朝、海洋车型导航及对应商品。"
                  "alias_check 记录同一商品的首页名、试驾名与详情路径，不证明每个版型的配置或已通过实测。"
                  "订购入口仅证页面列示。价格单位为元，starting_price 为起价标志。"
                  "no_stock 为 1 时有缺货信号，0 不保证现车。预售、在售、仅存量、停订及当地可订性仍须另核。",
                  status="unverified")
    try:
        cards = read_catalog()
    except ERRORS:
        report["checked_at"] = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
        report["reason"] = "本轮官网目录不完整或存在歧义，不能推断缺失车型"
        return report
    report.update(checked_at=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
                  status="ok", directory_sha256=digest(cards), products=cards,
                  registered_not_in_directory=sorted(set(registered) - cards.keys()))
    with ThreadPoolExecutor(max_workers=2) as pool:
        details = {k: pool.submit(resolve_name, k, v) for k, v in cards.items() if "trial_name" in v}
        for code, job in details.items():
            try:
                job.result()
            except ERRORS:
                cards[code]["detail_pending"] = True
        extra = {k: pool.submit(read_unregistered, k, card)
                 for k, card in cards.items() if k not in registered}
        for code, card in cards.items():
            card["sale_status"] = "待核"
            try:
                result = extra[code].result() if code in extra else orders.get(code, {})
                card.update(verified_rows(code, card, result, allow_alias=code in extra))
            except ERRORS:
                card["pending_reason"] = "商品读取失败或版型字段异常"
            if "model" not in card:
                card.setdefault("pending_reason", "目录与商品身份未核实，不能借用其他版本的价格")
            elif "trims" not in card:
                card["pending_reason"] = "未核实名下版型价格"
            # Link exact dependencies. A case about the series is not a test of every SKU.
            related = [c["id"] for c in cases if code + ".model" in c["depends"]]
            card["cases"] = related
            card["passed_both"] = [case for case in related if "model" in card and "alias_check" not in card and all(
                (case, entry) in passed for entry in ("skill", "expert"))]
    trims = [t for card in cards.values() for t in card.get("trims", [])]
    report["summary"] = {
        "channels": dict(Counter(c["channel"] for c in cards.values())),
        "directory_products": len(cards),
        "order_links": sum(c["order_link"] is not None for c in cards.values()),
        "verified_models": sum("model" in c for c in cards.values()),
        "priced_products": sum(bool(c.get("trims")) for c in cards.values()),
        "priced_trims": len(trims),
        "starting_prices": sum(t["starting_price"] for t in trims),
        "stock_flags": sum(t["no_stock"] is not None for t in trims),
        "shortage_signals": sum(t["no_stock"] == 1 for t in trims),
        "products_with_cases": sum(bool(c["cases"]) for c in cards.values()),
        "products_with_passed_case": sum(bool(c["passed_both"]) for c in cards.values()),
    }
    return report
