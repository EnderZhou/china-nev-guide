"""Project-only audit of the public 2026 海狮06EV configuration table. No user profile."""

import argparse
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser
import json
import re
import subprocess
from tempfile import TemporaryDirectory
from unicodedata import normalize

from q05_config import browser


SOURCE = "https://www.byd.com/cn/parameter-comparison?goodsId=10041"
PREFIX = "cmp__parameter-comparison"
TITLE = "2026款海狮06EV配置表及参数表"
TARGETS = ("605领航版", "710远航版")
FULL = (*TARGETS, "605旗舰版", "710远航旗舰版")
FEATURE = "天神之眼B—辅助驾驶激光版(DiPilot300)"
SCOPE = ("仅核两款的配置表选装与建议零售价，含选装建议价按基础价加一次。"
         "配置表适用月份不能用作上市日，成交净价、接单、交车后能否后装及费用仍待核。")


def render():
    executable = browser()
    if not executable:
        raise OSError
    with TemporaryDirectory(prefix="byd-config-public-") as profile:
        cmd = [executable, "--headless", "--no-first-run", "--disable-extensions",
               "--disable-background-networking", "--disable-sync", "--disable-default-apps",
               "--window-size=800,600", "--lang=zh-CN", "--user-data-dir=" + profile,
               "--virtual-time-budget=20000", "--dump-dom", SOURCE]
        run = subprocess.run(cmd, check=True, timeout=45, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return run.stdout.decode("utf8")


def require(condition):
    if not condition:
        raise ValueError("参数表依据不完整或冲突")


class Element:
    def __init__(self, tag, attrs, parent=None):
        self.tag, self.attrs = tag, attrs
        self.children, self.parts = [], []
        self.classes = attrs.get("class", "").split()
        style = re.sub(r"\s+", "", attrs.get("style", "")).lower()
        self.hidden = (bool(parent and parent.hidden) or "hidden" in attrs or attrs.get("aria-hidden") == "true"
                       or "display:none" in style or "visibility:hidden" in style)

    def text(self):
        require(not self.hidden)
        return normalize("NFKC", "".join(self.parts)).strip()

    def find(self, cls=None, tag=None):
        result = []
        for node in self.children:
            if (not cls or cls in node.classes) and (not tag or tag == node.tag):
                require(not node.hidden)
                result.append(node)
            result.extend(node.find(cls, tag))
        return result

    def one(self, cls=None, tag=None):
        only, = self.find(cls, tag)
        return only


class Page(HTMLParser):
    """Keep the comparison component only. Never consume script or navigation metadata."""
    def __init__(self, raw):
        super().__init__()
        self.stack, self.roots, self.order_links = [], [], []
        self.feed(raw)
        self.close()
        require(not self.stack and len(self.roots) == 1)
        # The sticky navigation may be collapsed. Its URL corroborates identity only.
        require(self.order_links in (["/cn/order-optional?goods_id=10041&"],
                                     ["/cn/order-optional?goods_id=10041"]))
        self.root = self.roots[0]

    def handle_starttag(self, tag, attrs):
        if tag not in ("div", "span", "svg", "h1", "h2", "h3", "a", "pre", "p"):
            return
        attrs = dict(attrs)
        if tag == "div" and PREFIX in attrs.get("class", "").split():
            require(not self.stack)
            node = Element(tag, attrs)
            self.roots.append(node)
        elif self.stack:
            if tag == "a" and PREFIX + "-sticky-link" in self.stack[-1].classes:
                href = attrs.get("href", "")
                if "order-optional" in href:
                    self.order_links.append(href)
            node = Element(tag, attrs, self.stack[-1])
            self.stack[-1].children.append(node)
        else:
            return
        self.stack.append(node)

    def handle_endtag(self, tag):
        if self.stack and tag == self.stack[-1].tag:
            self.stack.pop()

    def handle_data(self, text):
        if self.stack:
            self.stack[-1].parts.append(text)


def notes(table):
    pre = table.one(PREFIX + "-parameters-note").one(tag="pre")
    text = pre.text()
    require(not pre.children and not re.search(r"[0-9]\s+[0-9]", text))
    parts = re.split(r"([0-9]+)、", re.sub(r"\s+", "", text))
    require(parts[0] == "注:" and parts[1::2] == [str(i) for i in range(1, 13)])
    items = dict(zip(parts[1::2], parts[2::2], strict=True))
    require(items["1"] == "“●”表示有此配置,“—”表示无此配置“○”表示可选装。")
    require(not any(re.search(r"天神之眼|DiPilot300|DiLink150|选装|零售价|○|本配置表自", v)
                    for k, v in items.items() if k not in ("1", "7", "12")))
    extra = re.fullmatch(r"选装天神之眼B-辅助驾驶激光版\(DiPilot300\)"
                         r"\(附带智能座舱高阶版-DiLink150\),建议零售价增加([1-9][0-9]{0,5})元。", items["7"])
    since = re.fullmatch(r"本配置表自(20[0-9]{2})年([1-9]|1[0-2])月起适用。", items["12"])
    require(extra and since)
    return int(extra[1]), f"{since[1]}-{int(since[2]):02d}"


def parse_config(raw):
    root = Page(raw).root
    require(root.one(PREFIX + "-title", "h1").text() == TITLE)
    table = root.one(PREFIX + "-parameters")
    required = {"车型": TITLE, "建议零售价(元)": TITLE, FEATURE: "DiPilot辅助驾驶"}
    rows = {}
    for group in table.find(PREFIX + "-parameters-item"):
        section = group.one(PREFIX + "-item-header").one("title", "h3").text()
        for row in group.one(PREFIX + "-item-body").find(PREFIX + "-item-body-item"):
            key = re.sub(r"\s+", "", row.one("name").text())
            if key not in required:
                require("天神之眼B" not in key and "DiPilot300" not in key)
                continue
            require(section == required[key] and key not in rows)
            values = row.one("value")
            require(values.children == values.find("value-item", "span") and not values.text())
            rows[key] = values.children
    names = [cell.text() for cell in rows["车型"]]
    require(len(names) in (2, 4) and set(names) == set(TARGETS if len(names) == 2 else FULL))
    # Narrow layouts render a separate two-column comparison beside a four-model carousel.
    heads = root.one(PREFIX + "-car").find(PREFIX + "-car-item")
    kind = "car"
    if len(names) == 4:
        require(not heads)
        kind = "right"
        heads = root.one(PREFIX + "-right").find(PREFIX + "-right-item")
    surcharge, since = notes(table)
    trims = {}
    columns = zip(names, heads, rows["建议零售价(元)"], rows[FEATURE], strict=True)
    for index, (name, head, price, choice) in enumerate(columns, 1):
        require(head.one(PREFIX + f"-{kind}-title").text() == TITLE)
        require(head.one(PREFIX + f"-{kind}-subtitle").text() == name)
        require(not price.children and not rows["车型"][index - 1].children)
        require(re.fullmatch("[1-9][0-9]{4,5}", price.text()))
        require(head.one("price").text() == "价格:¥" + price.text())
        require(not choice.text() and choice.children == [choice.one(tag="svg")]
                and choice.children[0].classes == ["value-item-○"])
        amount = int(price.text())
        require(surcharge < amount)
        if name in TARGETS:
            trims[name] = dict(column=index, retail_yuan=amount, symbol="○", option="可选装",
                               suggested_with_option_yuan=amount + surcharge)
    return dict(title=TITLE, columns=len(names), trims=trims, section="DiPilot辅助驾驶",
                feature=FEATURE, legend={"○": "可选装"}, notes={"legend": 1, "option": 7, "applicable_from": 12},
                includes="智能座舱高阶版 DiLink 150", surcharge_yuan=surcharge, applicable_from=since)


def check_config():
    result = dict(source=SOURCE, status="unverified", scope=SCOPE)
    try:
        result.update(parse_config(render()), status="ok")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        result["reason"] = "本轮未能核全同表车型、列价、辅助驾驶选装标记与脚注，须另核。"
    result["checked_at"] = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    return result


def main(argv=None):
    argparse.ArgumentParser(description=__doc__, allow_abbrev=False).parse_args(argv)
    report = check_config()
    print(json.dumps(report, ensure_ascii=False))
    return int(report["status"] != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
