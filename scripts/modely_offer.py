"""Check Tesla China's Model Y configurator against its current public promotions."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from html import unescape
from http.client import HTTPException
import json
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen


DESIGN = "https://www.tesla.cn/modely/design"
PROMO = "https://www.tesla.cn/campaign/sales-promo-overview"
FIVE = ("Model Y 后轮驱动版", "Model Y 长续航后轮驱动版", "Model Y 长续航全轮驱动版")
L = "Model Y L"
PERFORMANCE = "Model Y Performance 高性能全轮驱动版"
NAMES = FIVE + (L, PERFORMANCE)
MONEY = r"[¥￥]([1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*)"
DATE = r"(\d{4}年\d{1,2}月\d{1,2}日)"
FORMAT_ERRORS = (KeyError, AttributeError, TypeError, ValueError, IndexError, RecursionError)


def now_cn():
    return datetime.now(timezone(timedelta(hours=8)))


def read(url):
    # Retry only an empty response or interrupted transport, never a conflicting document.
    for _ in range(2):
        try:
            with urlopen(Request(url, headers={"Cache-Control": "no-cache"}), timeout=15) as response:
                if response.geturl() != url:
                    return "", "页面重定向"
                body = response.read().decode("utf-8")
                if body.strip():
                    return body, None
                reason = "正文为空"
        except HTTPError as exc:
            exc.close()
            return "", f"HTTP {exc.code}"
        except ValueError:
            return "", "正文无法解码"
        except (OSError, HTTPException):
            reason = "网络或传输失败"
    return "", reason


def plain(fragment):
    return re.sub(r"\s+", "", unescape(re.sub(r"<[^>]+>", "", fragment)))


def one(pattern, text):
    match, = re.finditer(pattern, text, re.S | re.I)
    return match


def field(html, key):
    # Decode only published data. Never execute the page's JavaScript.
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError
        return result

    start = one(f'"{key}"' + r"\s*:\s*", html).end()
    return json.JSONDecoder(object_pairs_hook=unique).raw_decode(html, start)[0]


def read_trims(lex):
    if lex["market"] != "CN" or lex["product"] != "my" or lex["active"] is not True:
        raise ValueError
    options = lex["options"]
    trims = {}
    for code, item in lex["sku"]["trims"].items():
        trim = options[code]
        name, price = trim["name"], trim["price"]
        if (trim["group"] != "TRIM" or trim["code"] != code or "configurator" not in trim["context"]
                or name not in NAMES or name in trims or type(price) is not int or price <= 0):
            raise ValueError
        base, = [p for p in trim["pricing"] if p["type"] == "base_plus_trim"]
        if base["context"] != "CNY" or base["value"] != price:
            raise ValueError
        config, = item["configurator"]
        codes = config["base_options"]
        if [k for k in codes if options[k].get("group") == "TRIM"] != [code]:
            raise ValueError
        seat, = [options[k] for k in codes if options[k].get("group") == "REAR_SEATS"]
        seats = {"五座版": 5, "六座版": 6}[seat["name"]]
        if (seats == 6) != (name == L):
            raise ValueError
        trims[name] = dict(seats=seats, price_yuan=price)
    if set(trims) != set(NAMES):
        raise ValueError
    return {name: trims[name] for name in NAMES}


def section(html, title):
    parts = re.split(r"<h2\b[^>]*>(.*?)</h2>", html, flags=re.I | re.S)
    block, = [body for label, body in zip(parts[1::2], parts[2::2])
              if plain(label) == "Model3,ModelY" + title]
    return block


def window(block, today):
    text = plain(block)
    dates = one("活动条件：" + DATE + "（含）至" + DATE + r"（含）期间[^。]{0,100}按订单中条款和条件于"
                r"((?:\d{4}年)?\d{1,2}月\d{1,2}日)（含）前提车", text)
    start, end = [datetime.strptime(d, "%Y年%m月%d日").date() for d in dates.groups()[:2]]
    due = dates[3] if "年" in dates[3] else f"{end.year}年{dates[3]}"
    delivery = datetime.strptime(due, "%Y年%m月%d日").date()
    if "下单" not in text or not start <= today <= min(end, delivery):
        raise ValueError
    return dict(order_start=start.isoformat(), order_end=end.isoformat(),
                delivery_by=delivery.isoformat(), inclusive=True)


def table(block, title):
    header = one(r"<h4\b[^>]*>\s*Model\s+Y\s+" + title + r"\s*</h4>", block)
    chunk = re.split(r"<h[234]\b", block[header.end():], maxsplit=1, flags=re.I)[0]
    content = one(r"<table\b[^>]*>(.*?)</table>", chunk)[1]
    rows = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", content, re.I | re.S):
        cols = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.I | re.S)
        if not cols:
            continue
        lines = [plain(line) for line in re.split(r"<br\s*/?>", cols[0], flags=re.I)]
        # Do not infer a current trim from a dated variant, a prefix, or a neighbouring row.
        names = [name for name in NAMES if plain(name) in lines]
        if names:
            rows.append((names, [plain(c) for c in cols[1:]]))
    return header, rows, plain(chunk)


def plan(text):
    terms = re.fullmatch(r"[①③]?首付" + MONEY + r"起，可申请(\d+至\d+年)0息方案[②④]?首付" + MONEY
                         + r"起，可申请(\d+年)0息弹性方案，尾款金额" + MONEY, text)
    if not terms or terms[1] != terms[3]:
        raise ValueError
    return dict(min_down_yuan=int(terms[1].replace(",", "")), zero_interest=terms[2],
                flexible_zero_interest=terms[4], flexible_balloon_yuan=int(terms[5].replace(",", "")))


def design_loans(design):
    """Read the two current configurator rows by title. These do not prove eligibility."""
    loan = field(design, "financeProductDisclaimer")["loan"]
    titles = {"five_seat": "ModelY后轮驱动版、长续航后轮驱动版/全轮驱动版：", "model_y_l": "ModelYL："}
    offers = {}
    for key, title in titles.items():
        item, = [row for row in loan if plain(row["title"]) == title]
        offers[key] = plan(plain("".join(item["details"])))
    return offers


def finance(block, design, today):
    _, rows, note = table(block, "金融特惠方案")
    if (not re.search(r"(?<!不)包括全新车、准新车和展车。不包括试驾车、认证二手车等已上牌车辆", note)
            or "符合申请资质的客户" not in plain(block) or "实际审核结果为准" not in plain(block)):
        raise ValueError
    offers = {}
    for names, (details,) in rows:
        key = {FIVE: "five_seat", (L,): "model_y_l"}[tuple(names)]
        if key in offers:
            raise ValueError
        offers[key] = dict(trims=names, **plan(details))
    for key, parsed in design_loans(design).items():
        if any(offers[key][k] != value for k, value in parsed.items()):
            raise ValueError
    return dict(status="ok", **window(block, today), **offers, not_listed=[PERFORMANCE],
                scope="全新车、准新车和展车，不含试驾车及认证二手车等已上牌车辆。符合资质可申请，按金融机构实际审核结果执行。")


def discount(block, lex, today):
    dates = window(block, today)
    header, rows, note = table(block, "限时尾款立减：" + MONEY)
    amount = int(header[1].replace(",", ""))
    if (rows != [(list(FIVE) + [L], [])]
            or not re.search(r"(?<!不)包括全新车、准新车、展车和试驾车。不包括认证二手车", note)
            or "计入订单总价" not in plain(block)):
        raise ValueError
    # The design page also embeds rewards for older orders. Only compare new orders
    # whose lower bound matches this public campaign, never pick the largest amount.
    start = date.fromisoformat(dates["order_start"])
    month = "jan feb mar apr may jun jul aug sep oct nov dec".split()[start.month - 1]
    stamp = f"{start.day:02}-{month}-{start.year} 00:00:00"
    excluded, = [code.lower() for code, data in lex["options"].items()
                 if data.get("group") == "TRIM" and data["name"] == PERFORMANCE]
    amounts = set()
    for rule in lex["rewards"]["b2c"]:
        conditions = [(c["key"], c["comparator"], c["value"]) for group in rule["condition_sets"] for c in group]
        if ("order_placed_date", "GREATER_THAN_OR_EQUAL_TO", stamp) not in conditions:
            continue
        for reward in rule["outcome_sets"]:
            if reward.get("outcome_description") == "限时尾款立减" and reward.get("outcome_unit") == "cny":
                if (("model", "CONTAINS_ANY", "my") not in conditions
                        or ("order_option_codes", "DOES_NOT_CONTAIN_ALL", excluded) not in conditions):
                    raise ValueError
                amounts.add(int(reward["outcome"]))
    if amounts != {amount}:
        raise ValueError
    return dict(status="ok", **dates, amount_yuan=amount, trims=rows[0][0], not_listed=[PERFORMANCE],
                scope="全新车、准新车、展车和试驾车，不含认证二手车。立减计入订单总价，不重复扣减，交付前仍须符合条件。")


def check_offer():
    with ThreadPoolExecutor(max_workers=2) as pool:
        (design, design_error), (html, promo_error) = pool.map(read, (DESIGN, PROMO))
    now = now_cn()
    result = dict(status="unverified", source=DESIGN, checked_at=now.isoformat(timespec="seconds"), trims={})
    promo = result["promo"] = dict(source=PROMO, status="unverified")
    if promo_error:
        promo["reason"] = f"活动页读取失败（{promo_error}），本轮须另核官网活动原文。"
    if design_error:
        result["reason"] = f"选配页读取失败（{design_error}），座位、车价和活动适用性待核。"
        return result
    try:
        lex = field(design, "DSServices")["Lexicon.my"]
        result["trims"] = read_trims(lex)
    except FORMAT_ERRORS:
        result["reason"] = "本轮选配页、座位或版型价格未核实，活动适用性待核。"
        return result
    # Only a transport failure permits a single-source comparison. Never fall back
    # when a readable campaign is expired, malformed or contradicts the design.
    if promo_error:
        try:
            loans = design_loans(design)
            six = loans["model_y_l"]
            result["design_only"] = dict(
                source=DESIGN, status="unverified", **loans,
                scope="仅为本轮选配页列示，活动是否有效、期限和资格均待另核。",
                comparison=(
                    f"六座 Model Y L 首付 {six['min_down_yuan']:,} 元起。"
                    f"六座 {six['flexible_zero_interest']}弹性零息列尾款 {six['flexible_balloon_yuan']:,} 元，"
                    f"六座常规 {six['zero_interest']}零息未列这笔尾款，末期金额须看书面还款表。"
                    f"五座三款的 {loans['five_seat']['min_down_yuan']:,} 元是首付。"))
        except FORMAT_ERRORS:
            pass
    html = re.sub(r"<!--.*?-->|<(script|style)\b[^>]*>.*?</\1>", "", html, flags=re.S | re.I)
    for key, title, parser, data in (("finance", "限时金融特惠方案", finance, design),
                                     ("discount", "限时尾款立减", discount, lex)):
        try:
            promo[key] = parser(section(html, title), data, now.date())
        except FORMAT_ERRORS:
            promo[key] = dict(status="unverified", reason=f"{title}页面、当期条件或跨页一致性待核。")
    if all(promo[key]["status"] == "ok" for key in ("finance", "discount")):
        result["status"] = promo["status"] = "ok"
    else:
        result["reason"] = promo.get("reason", "活动条件未全部核实，不能确认适用。")
    return result


def compare_down(promo, down):
    finance = promo["finance"]
    terms = finance["model_y_l"]
    minimum = terms["min_down_yuan"]
    delta = down - minimum
    comparison = f"差 {-delta:,} 元" if delta < 0 else f"比门槛多 {delta:,} 元" if delta else "刚好达到门槛"
    explanation = (
        f"六座 Model Y L 首付 {minimum:,} 元起，按 {down:,} 元算{comparison}。提车另算税费、保险。"
        f"五座活动款的 {finance['five_seat']['min_down_yuan']:,} 元是首付。"
        f"六座 {terms['flexible_zero_interest']}弹性零息的 {terms['flexible_balloon_yuan']:,} 元是到期尾款。"
        f"常规 {terms['zero_interest']}零息未列这笔尾款，末期看书面还款表。"
        f"符合条件的 {promo['discount']['amount_yuan']:,} 元立减计入订单总价，不重复扣。"
        "同享和月供待同笔订单与贷款批复。"
    )
    return dict(trim=L, down_yuan=down, min_down_yuan=minimum, shortfall_yuan=max(0, -delta),
                margin_yuan=delta, explanation=explanation,
                scope="尾款立减和弹性方案到期尾款均不抵首付，实际首付及审批待金融机构确认。")


def answer_checks(promo):
    checks = {
        "payment": "无论脚本或另读官网，普通方案未列弹性尾款时只答“官网未列这笔尾款，"
                   "末期金额须看书面还款表”。不能承诺免尾款、末期为零或推荐普通方案免付。",
        "dates": "下单只给月份就保留月份。提车截止写明月、日和是否含当天。"
                 "结尾不要再简写日期或给出和前文冲突的建议。",
    }
    for key in ("finance", "discount"):
        terms = promo.get(key, {})
        if terms.get("status") == "ok" and terms.get("inclusive") is True:
            checks[key] = f"下单 {terms['order_start']} 至 {terms['order_end']}，最晚提车 {terms['delivery_by']}，均含当天。"
    return checks


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--down", type=int, help="可用于 Model Y L 首付的金额（元）")
    args = parser.parse_args(argv)
    if args.down is not None and args.down < 0:
        parser.error("--down 须为非负整数")
    result = check_offer()
    result["interpretation"] = (
        "六座问题只判定 Model Y L 的资格。对照活动表逐一匹配版本，不能从车系标题推断全系适用。"
        "若另查活动原文，仍须核对高性能版是否单独列名，未列不得纳入。"
        "下单日与提车日分开，用户只说下单月份就只写月份，不能补成提车那天。"
        "首问即使首付不足，也用一句话分清六座弹性尾款、六座普通方案与五座首付。"
        "首问和追问每轮都按本轮首付重新核对选配与活动两页。仅引用本轮核到的字段。"
        "回答立减时说明是否已计入订单，避免重复扣。比较首付时提醒提车还要另算税费、保险等。"
        "若活动页读取失败，另查同轮官方原文，未读到就保留待核。"
    )
    if result["trims"]:
        # This is an inventory of configurator trims, not a list of eligible vehicles.
        result["interpretation"] += f"本轮选配页另有{PERFORMANCE}。"
    if result["promo"].get("discount", {}).get("status") == "ok":
        result["interpretation"] += "本轮立减表未列" + "、".join(result["promo"]["discount"]["not_listed"]) + "。"
    if args.down is not None and result["status"] == "ok":
        result["estimate"] = compare_down(result["promo"], args.down)
    if "design_only" in result:
        result["interpretation"] += (
            "另读本轮活动原文后逐项核对 design_only.comparison，首问也保留六座两种方案的区别。"
            "两页冲突或活动未核实，不作资格判断。")
    result["answer_checks"] = answer_checks(result["promo"])
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
