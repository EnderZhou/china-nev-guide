"""Development-only cross-check of two Fangchengbao China configurations and offers."""
import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPException
import json
import re
from urllib.request import Request, urlopen

BASE = "https://www.fangchengbao.com"
PARAM = BASE + "/car/serial/param/loadCarModelParam.json"
SERIES = {
    "32": ("钛7DM长续航版", "tai7DM", {"70": ("315KM两驱Max版", "FSQZHSC2601"),
                                      "71": ("300KM四驱Ultra版", "FSQZHSC2602")}),
    "34": ("鲨鱼", "shayu", {"87": ("鲨鱼皮卡", "FJPAHG2601")}),
}
ERRORS = (ValueError, TypeError, IndexError, KeyError, AttributeError, RecursionError,
          OSError, HTTPException, OverflowError)

# Mainland order pages reviewed 2026-12-25. For long conditions that cannot
# be parsed exhaustively, do not silently accept edits. Recheck the whole clause
# before refreshing its digest. Dates and the pickup amount are parsed separately.
NOTICES = {
    ("32", "其他说明"): "321f78c59c327926f20c874cfd0a2557dfbf4a6e4353af28830f41ddd5f5db44",
    ("34", "其他说明"): "dd42e7a29034269f63db450258a47ae91bc510ebee49cbf0051cfd652e06cc7b",
    ("32", "金融"): "572a2cf633c99f8d3b3db09e7430ebf74353db4da0467ea3c8e5514f80445dff",
    ("34", "金融"): "4971e0b005708de7d1c35a2ca4097a9b9f653168ca42113f10ad77efba6b5b49",
    ("34", "置换"): "996c022ae032ad4ff07252acf0ac5c38805c52ee66161fc6f29d41ec2eb755c3",
}


def require(ok):
    if not ok:
        raise ValueError("待核")


def notice(series, field, body, condition):
    """A truncated notice can retain the key condition but drop other restrictions."""
    require(body.count(condition) == 1)
    require(sha256(body.encode("utf-8")).hexdigest() == NOTICES[series, field])


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def parse(raw):
    return json.loads(raw, object_pairs_hook=unique)


class Page(HTMLParser):
    def __init__(self, raw, key):
        super().__init__()
        self.key = key
        self.tables = []
        self.feed(raw)
        self.close()
        self.rows, = self.tables

    def handle_starttag(self, tag, attrs):
        values = [value for name, value in attrs if name == "data-json"]
        if not values or tag != "div":
            return
        raw, = values
        if self.key in raw:
            data = parse(raw)
            if self.key in data:
                require(isinstance(data[self.key], list))
                self.tables.append(data[self.key])


def read(url, params=None, referer=None):
    headers = {"User-Agent": "Mozilla/5.0"}
    data = None
    if params:
        headers.update({"Content-Type": "application/json", "Referer": referer})
        data = json.dumps(params, ensure_ascii=False).encode("utf-8")
    with urlopen(Request(url, data=data, headers=headers), timeout=12) as response:
        require(response.geturl() == url and response.status == 200)
        raw = response.read(2_000_001)
        require(len(raw) <= 2_000_000)
        return raw.decode("utf-8")


def prices(series, urls):
    name, route, models = SERIES[series]
    rows = Page(read(urls["compare"]), "carSeriesList").rows
    row, = [r for r in rows if str(r["seriesCmsId"]) == series or name in (r["seriesName"], r.get("seriesCmsName"))]
    require(row["seriesName"] == row.get("seriesCmsName", name) == name and row["seriesCmsId"] == int(series)
            and row["configurationUrl"] == "/makeOrder.html?type=" + route)
    start = re.fullmatch(r"全国统一零售价([1-9]\d?(?:\.\d{1,4})?)万元起", row["price"])
    require(start)
    catalog = parse(read(urls["catalog"]))
    require("code" not in catalog or (type(catalog["code"]) is int and catalog["code"] == 0))
    goods = catalog["data"]
    items = goods["modelList"]["items"]
    require(len(items) == len(models) and {v["modelId"] for v in items} == set(models))
    for item in items:
        require(item["goodsId"] == series and item["goodsName"] == name
                and item["modelName"] == models[item["modelId"]][0])
    skus = goods["modelSkuList"]["items"]
    require(len({v["sku"] for v in skus}) == len(skus) and {v["modelId"] for v in skus} == set(models))
    for sku in skus:
        trim, product = models[sku["modelId"]]
        require(sku["modelName"] == trim and re.fullmatch(product + r"[0-9]{7}", sku["sku"]))

    # Reproduce the read-only comparison form with the verified, public model IDs.
    params = dict(brandSiteCode="fangchengbao-cn",
                  carSeriesModelList=[dict(carSeriesName=name, carModelIdList=list(models))])
    result = parse(read(PARAM, params, urls["compare"]))
    require(type(result["code"]) is int and result["code"] == 0)
    group, = result["data"]
    require(group["brandSiteCode"] == "fangchengbao-cn" and group["carSeriesName"] == name)
    rows = group["carModelParamCfgList"]
    require(len(rows) == len(models) and {r["carModelId"] for r in rows} == set(models))
    out = []
    for item in rows:
        code = item["carModelId"]
        trim, product = models[code]
        cfg = parse(item["carModelParam"])
        require(cfg["modelCode"] in ("", code) and cfg["modelName"] == item["carModelName"] == trim)
        require(re.fullmatch(r"[1-9][0-9]{4,6}", cfg["price"]))
        out.append(dict(model_id=code, trim=trim, product=product, yuan=int(cfg["price"])))
    require(min(v["yuan"] for v in out) == Decimal(start[1]) * 10000)
    return out


def window(note, event, series):
    day = r"([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日"
    if event == "成功下定":
        pattern = rf"在{day}-{day}（含）期间{event}"
    elif series == "32":
        pattern = rf"权益有效期{day}至{day}（含）（{event}）；"
    else:
        pattern = rf"a\.权益有效期：{day}（含）起至{day}（含）（{event}）；"
    match = re.match(pattern, note)
    require(match and note.count(event) == 1 and note.count("权益有效期") <= 1)
    values = list(map(int, match.groups()))
    begin, end = date(*values[:3]), date(*values[3:])
    require(begin <= end)
    return begin, end


def benefits(series, raw, today):
    name, _, models = SERIES[series]
    codes = {code for _, code in models.values()}
    rows = Page(raw, "benefits").rows
    # Both paths may deliver identical HTML. A shifted code OR name is a conflict.
    row, = [v for v in rows if re.sub(r"\s+", "", v["carModel"]) == name or
            codes.intersection(re.findall(r"[A-Z0-9]+", v["carModelCode"].upper()))]
    require(row["carModel"] == name and sorted(row["carModelCode"].split()) == sorted(codes))

    def gift(title):
        gift_row, = [r for r in row["content"] if r["title"].strip() == title]
        return [(re.sub(r"\s+", "", r["content"]), re.sub(r"\s+", "", r["popover"]))
                for r in gift_row["descList"]]

    (scope, extra), = gift("其他说明")
    require(not extra)
    brand = "方程豹" if series == "34" else ""
    notice(series, "其他说明", scope, f"上述权益仅适用于{brand}{name}车型")
    periods = []
    if series == "32":
        (label, note), = gift("限时下定礼")
        amount = re.fullmatch(r"保险补贴([1-9][0-9]{2,4})元", label)
        require(amount and note.endswith("成功下定且车辆到店后，在门店通知的提车时间内完成开票即可享"
                                         + amount[1] + "元保险补贴；"))
        periods.append(window(note, "成功下定", series))
        (upgrade, term), = gift("钛享升舱礼")
        audio = re.fullmatch(r"(?:至高价值([1-9][0-9]{2,4})元【舒享升级包】：<br>"
                             r"价值([1-9][0-9]{1,4})元零压云感头枕\*4<br>)?"
                             r"至高价值([1-9][0-9]{2,4})元的帝瓦雷音响升级大礼包", upgrade)
        require(audio and (not audio[1] or int(audio[1]) == int(audio[2]) + int(audio[3])))
        end = periods[0][1]
        require(term == f"仅限在{end.year}年{end.month}月{end.day}日（含）前成功签署购车合同的用户可享；")
        (plan, finance), other = gift("钛享金融礼")
        require(plan == "3年0息，5年低息" and other == ("0首付起，至高60期", ""))
        out = dict(insurance_yuan=int(amount[1]), audio_max_value_yuan=int(audio[3]),
                   conditions="限时下定礼按期内下定且到店后在通知提车时间内开票。钛享升舱礼按截止日前含当日签约。"
                              "钛享金融礼三年零息、五年低息，零首付起至高60期另列。")
    else:
        (plan, finance), zero, balloon = gift("金融礼")
        require(plan == "0利息：首付50%起，24期0息" and zero == ("0首付：最低0首付，至高5年超长贷", "")
                and balloon == ("0月供：首付50%尾款50%，至低1年0利息0月供", ""))
        (pioneer, note), (label, footnote), (other, other_note) = gift("置换礼")
        require(re.fullmatch(r"方程豹先锋车主增/换购补贴[1-9][0-9]{2,4}元", pioneer)
                and re.fullmatch(r"他品置换补贴[1-9][0-9]{2,4}元", other) and not other_note)
        amount = re.fullmatch(r"本品/皮卡置换补贴([1-9][0-9]{2,4})元", label)
        require(amount and not footnote)
        periods.append(window(note, "以新车销服登记日期为准", series))
        condition = "任意品牌皮卡车型换购可享{yuan}元/台置换补贴"
        detail = note.partition("；")[2]
        require(detail.count(condition.format(yuan=amount[1])) == 1)
        notice(series, "置换", detail.replace(condition.format(yuan=amount[1]), condition), condition)
        out = dict(pickup_trade_yuan=int(amount[1]), down_percent=50, interest_free_periods=24,
                   conditions="金融礼首付五成起24期零息。零首付起最长五年、首尾各半零月供另列。"
                              "置换礼按新车销服登记日，任意品牌皮卡换购按专项细则另核，不套先锋车主条件。")
    periods.append(window(finance, "以金融机构系统提单时间为准", series))
    notice(series, "金融", finance.partition("；")[2], "贴息产品仅适用于个人客户")
    start, end = periods[0]
    require(len(set(periods)) == 1 and start <= today <= end)
    return dict(start=start.isoformat(), end=end.isoformat(), inclusive=True,
                finance="以金融机构系统提单日为准，贴息仅限个人，审批待核。", **out)


def now_cn():
    return datetime.now(timezone(timedelta(hours=8)))


def review(series):
    name, route, _ = SERIES[series]
    urls = dict(compare=BASE + "/compare.html?carSeries=" + series,
                catalog=BASE + "/car/fcb/cn/" + series + ".json",
                params=PARAM, order=BASE + "/makeOrder.html?type=" + route)
    result = dict(series=series, model=name, status="unverified", sources=urls,
                  positions="carSeriesList 和 modelList、modelSkuList 对齐 carModelParamCfgList 的 price。"
                            "订购页 benefits 按 carModel 与 carModelCode 取各礼遇 descList 正文及 popover。",
                  scope="配置表列价，单位元。未核选装净价、实际接单、叠加与兑现。下次查询须重开原文。")
    checked = now_cn()
    try:
        result["trims"] = prices(series, urls)
        page = read(urls["order"])
        checked = now_cn()
        result["terms"] = benefits(series, page, checked.date())
        result["status"] = "ok"
    except ERRORS:
        result["reason"] = ("权益读取、对象匹配、条款或有效期待核。" if "trims" in result else
                            "目录、版型或价格待核，暂不关联权益。")
    result["checked_at"] = checked.isoformat(timespec="seconds")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("series", choices=SERIES)
    report = review(parser.parse_args().series)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["status"] == "ok" else 1)
