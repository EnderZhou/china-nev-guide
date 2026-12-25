"""Review the two named N90 columns on Xiaomi's public parameter page, not an order."""
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import re
import subprocess

from xiaomi_n90_config import URL, render


NAMES = ("N90 Max", "N90 Max 探索版")
LABELS = ("统一零售价", "能源类型", "座位数（个）", "座椅布局")
VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())


def require(condition):
    if not condition:
        raise ValueError("N90 配置表身份、列或字段不完整")


class Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent = tag, attrs, parent
        self.children, self.data = [], []
        style = "".join((attrs.get("style") or "").lower().split())
        self.hidden = bool((parent and parent.hidden) or tag in ("script", "style", "template", "noscript")
                           or "hidden" in attrs or (attrs.get("aria-hidden") or "").lower().strip() == "true"
                           or "hidden" in (attrs.get("class") or "").split()
                           or "display:none" in style or "visibility:hidden" in style)

    def text(self):
        return " ".join(" ".join(self.data).split())


class Page(HTMLParser):
    """The sticky price header is one table. Each basic parameter is a separate sibling table."""
    def __init__(self, html):
        super().__init__()
        self.current = Node("", {}, None)
        self.nodes = []
        self.feed(html)
        self.close()
        require(not self.current.tag)

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            return
        node = Node(tag, dict(attrs), self.current)
        self.current.children.append(node)
        self.nodes.append(node)
        self.current = node

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        require(self.current.tag == tag)
        self.current = self.current.parent

    def handle_data(self, data):
        if not data.strip() or self.current.hidden:
            return
        node = self.current
        while node:
            if node.tag in ("title", "th", "td") or node.attrs.get("id") == "基本参数":
                node.data.append(data)
                break
            node = node.parent


def row(cell):
    tr = cell.parent
    table = tr.parent.parent
    require(tr.tag == "tr" and tr.parent.tag == "tbody" and table and table.tag == "table")
    require(table.children == [tr.parent] and tr.parent.children == [tr])
    require(len(tr.children) == 3 and tr.children[0] is cell)
    for c in tr.children:
        require(c.tag == "td" and not c.hidden and c.attrs.get("rowspan", "1") == "1"
                and c.attrs.get("colspan", "1") == "1" and c.text())
    return table, tuple(c.text() for c in tr.children[1:])


def extract_trims(html):
    require(isinstance(html, str))
    page = Page(html)
    title, = [n for n in page.nodes if n.tag == "title" and not n.hidden]
    require(title.parent.tag == "head" and title.text() == "参数配置 | 小米澎程")
    marker, = [n for n in page.nodes if n.attrs.get("id") == "基本参数" and not n.hidden]
    section = marker.parent
    require(marker.text() == "基本参数" and section.tag == "div" and section.children[0] is marker)
    tables, values = [], []
    for label in LABELS:
        cell, = [n for n in page.nodes if n.tag in ("td", "th") and not n.hidden and n.text() == label]
        table, pair = row(cell)
        tables.append(table)
        values.append(pair)
    header, power_table, seats_table, layout_table = tables
    # Reject lookalike data in another comparison, reordered fields or a second header.
    parent = section.parent
    require(header.parent is parent and parent.children.index(section) == parent.children.index(header) + 1)
    require(section.children[1] is power_table and seats_table.parent is section and layout_table.parent is section)
    require(section.children.index(layout_table) == section.children.index(seats_table) + 1)
    for table in section.children[1:]:
        require(table.tag == "table" and not table.hidden)
        key = table.children[0].children[0].children[0]
        _, columns = row(key)
        require(all("N90" not in c for c in (key.text(), *columns)))
    prices, powers, seats, layouts = values
    require(powers == ("增程式混合动力",) * 2)
    # A simultaneous flip of both seat rows must not silently follow the old price order.
    require(seats == ("7", "5") and layouts == ("2+2+3", "2+3"))
    trims = []
    for i, name in enumerate(NAMES):
        match = re.fullmatch(re.escape(name) + r" [¥￥] ([1-9][0-9]{2},?[0-9]{3})", prices[i])
        require(match)
        yuan = int(match[1].replace(",", ""))
        trims.append(dict(name=name, yuan=yuan, power=powers[i], seats=int(seats[i]), layout=layouts[i]))
    require(trims[0]["yuan"] < trims[1]["yuan"])
    return trims


def check_config():
    try:
        trims = extract_trims(render(URL))
        result = dict(status="ok", trims=trims)
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError, IndexError,
            AssertionError, subprocess.SubprocessError):
        result = dict(status="unverified", reason="本轮未能核对小米澎程 N90 两个具名版型的同列配置与统一零售价。")
    return dict(source=URL, checked_at=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
                **result)
