"""Synthetic two-column evidence. No saved page, account or browser needed."""

from io import StringIO
from contextlib import redirect_stdout
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import review_byd_config as config


TITLE = "2026款海狮06EV配置表及参数表"
OPTION = '<svg class="value-item-○"><path></path></svg>'
LEGEND = '1、“●”表示有此配置，“—”表示无此配置 “○”表示可选装。'
SURCHARGE = ('7、选装天神之眼 B- 辅助驾驶激光版(DiPilot 300)'
             '(附带智能座舱高阶版-DiLink 150)，建议零售价增加8300元。')


def row(label, values):
    cells = "".join(f'<span class="value-item">{value}</span>' for value in values)
    return (f'<div class="C-item-body-item"><span class="name">{label}</span>'
            f'<span class="value">{cells}</span></div>')


def group(title, rows):
    return (f'<div class="C-parameters-item"><div class="C-item-header"><h3 class="title">{title}</h3></div>'
            f'<div class="C-item-body">{rows}</div></div>')


def fixture(wide=False):
    variants = [("605领航版", 137800), ("710远航版", 148600)]
    if wide:
        variants = [("605旗舰版", 161700), variants[1], ("710远航旗舰版", 175500), variants[0]]
    heads = "".join(f'<div class="C-car-item"><h2 class="C-car-title">{TITLE}</h2>'
                    f'<p class="C-car-subtitle">{name}</p><div class="price">价格：¥{price}</div></div>'
                    for name, price in variants)
    identity = group(TITLE, row("车型", [x[0] for x in variants]) +
                     row("建议零售价（元）", [x[1] for x in variants]))
    driver = group("DiPilot辅助驾驶", row("天神之眼&nbsp;B — 辅助驾驶激光版（DiPilot 300）", [OPTION] * len(variants)))
    notes = {1: LEGEND, 7: SURCHARGE, 12: "12、本配置表自2026年1月起适用。"}
    body = "\n".join(notes.get(n, f"{n}、其他说明。") for n in range(1, 13))
    header = f'<div class="C-car">{heads}</div>'
    if wide:
        header = '<div class="C-car"></div>' + header.replace("C-car", "C-right")
    return ('<title>参数对比</title><div class="C"><h1 class="C-title">' + TITLE +
            f'</h1><div class="C-sticky-link"><a href="/cn/order-optional?goods_id=10041">立即订购</a></div>'
            f'{header}<div class="C-parameters">{identity}{driver}'
            f'<div class="C-parameters-note"><pre>注：\n{body}</pre></div></div></div>'
            '<footer>private</footer>').replace('class="C', 'class="cmp__parameter-comparison')


def inspect(page):
    with patch.object(config, "render", return_value=page):
        return config.check_config()


def order_rows():
    def row(number, name, amount):
        return dict(attrId=number, name=name, price=amount, goodId=10041, type="车型",
                    priceRemark=str(amount), priceRemarkView=f"{amount:,}", no_stock=0)

    return [row(7, "710远航版（天神之眼B）", 156900), row(3, "605领航版", 137800),
            row(2, "605旗舰版", 148600), row(5, "710远航版", 148600),
            row(1, "605领航版（天神之眼B）", 146100), row(9, "605旗舰版（天神之眼B）", 156900)]


def supplier(rows, name="2026款海狮06EV"):
    def fetch(url):
        info = dict(goodsinfoList=dict(items=[dict(id=10041, name=name)]))
        data = info if "getGoodsInfoById?" in url else rows
        return dict(source=url, checked_at="2026-12-28T10:00:00+08:00"), data, None
    return fetch


def order(rows, name="2026款海狮06EV"):
    with patch.object(config.byd_order, "fetch", side_effect=supplier(rows, name)):
        return config.byd_order.check_order("10041", "2026款海狮06EV")


class ReviewConfigTests(unittest.TestCase):
    def pending(self, page):
        result = inspect(page)
        self.assertEqual(result["status"], "unverified")
        self.assertFalse(result.get("trims"))
        self.assertNotIn("surcharge_yuan", result)
        self.assertNotIn("private", json.dumps(result))

    def test_prices_symbols_and_included_bundle_from_one_current_page(self):
        result = inspect(fixture())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["trims"]["605领航版"]["suggested_with_option_yuan"], 146100)
        self.assertEqual(result["trims"]["710远航版"]["retail_yuan"], 148600)
        self.assertEqual(result["surcharge_yuan"], 8300)
        self.assertEqual(result["applicable_from"], "2026-01")
        self.assertIn("DiLink 150", result["includes"])
        self.assertIn("后装", result["scope"])
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(inspect(fixture().replace("8300", "8100"))["surcharge_yuan"], 8100)

    def test_static_partial_or_duplicate_page_never_reuses_a_previous_result(self):
        page = fixture()
        for bad in ("", "<title>参数对比</title>", page + page, page.split("</pre>")[0],
                    page.replace(TITLE, "另一款"), '<script>' + page + '</script>'):
            self.pending(bad)

    def test_headers_prices_and_column_count_must_agree(self):
        page = fixture()
        for old, new in [("605领航版", "710远航版"), ("137800", "137799"),
                         ("建议零售价", "预售价格"), ("710远航版", "710远航旗舰版"),
                         ("价格：¥137800", "价格：¥137800<sup>起</sup>"),
                         ("605领航版", "605领航版<span>限定款</span>"),
                         ('>148600</span>', '>148600</span><span class="value-item">111111</span>'),
                         ('class="value-item"', 'class="value-item" hidden')]:
            self.pending(page.replace(old, new, 1))
        for invalid in ("0", "-137800", "137800起", "137800.0", "1 37800", "9999999999"):
            self.pending(page.replace("137800", invalid))
        self.pending(page.replace("goods_id=10041", "goods_id=10051"))
        wide = fixture(wide=True)
        report = inspect(wide)
        self.assertEqual(report["columns"], 4)
        self.assertEqual(set(report["trims"]), set(config.TARGETS))
        self.assertEqual(report["trims"]["605领航版"]["column"], 4)
        self.assertEqual(report["trims"]["605领航版"]["retail_yuan"], 137800)
        self.pending(wide.replace("605旗舰版", "605领航版"))
        self.pending(wide.replace('>161700</span>', '>161701</span>'))
        self.pending(wide.replace("value-item-○", "value-item-●", 1))

    def test_symbols_must_be_in_the_named_row_and_in_both_visible_cells(self):
        page = fixture()
        for old, new in [("DiPilot辅助驾驶", "其他驾驶"), ("DiPilot 300", "DiPilot 100"),
                         (OPTION, ""), (OPTION, OPTION * 2), (OPTION, "○"),
                         ("value-item-○", "value-item-●"), (OPTION, OPTION.replace("<svg ", '<svg hidden ')),
                         (OPTION, OPTION.replace("<svg ", '<svg style="display:none" '))]:
            self.pending(page.replace(old, new, 1))

    def test_legend_and_footnote_cannot_be_borrowed_or_contradicted(self):
        page = fixture()
        for old, new in [(LEGEND, ""), ("可选装", "标配"), ("DiLink 150", "DiLink 100"),
                         (SURCHARGE, ""), (SURCHARGE, SURCHARGE * 2), ("7、选装", "7、不支持选装"),
                         ("8、其他说明。", "8、天神之眼 B 增加8800元。"),
                         ("8、其他说明。", "8、○ 表示无此配置。"), ("1月起适用", "13月起适用")]:
            self.pending(page.replace(old, new) + f'<pre>{LEGEND}{SURCHARGE}</pre>')
        for invalid in ("0", "0800", "8300起", "8 300", "8300.4", "10000000", "8300至9900"):
            self.pending(page.replace("8300", invalid))

    def test_renderer_only_reads_fixed_url_with_fresh_profile(self):
        result = subprocess.CompletedProcess([], 0, stdout=fixture().encode())
        with patch.object(config, "browser", return_value="demo"), patch.object(
                subprocess, "run", return_value=result) as run:
            self.assertEqual(config.check_config()["status"], "ok")
            cmd, = run.call_args.args
            self.assertEqual(cmd[-1], "https://www.byd.com/cn/parameter-comparison?goodsId=10041")
            self.assertIn("--headless", cmd)
            self.assertIn("--dump-dom", cmd)
            profile, = [Path(x.split("=", 1)[1]) for x in cmd if x.startswith("--user-data-dir=")]
            self.assertFalse(profile.exists())

    def test_unavailable_browser_or_timeout_returns_no_details(self):
        for issue in (OSError("private"), subprocess.TimeoutExpired("private", 2)):
            with patch.object(config, "render", side_effect=issue), patch.object(
                    config.byd_order, "fetch", side_effect=supplier(None)), redirect_stdout(StringIO()) as output:
                self.assertEqual(config.main([]), 1)
                self.assertEqual(json.loads(output.getvalue())["status"], "unverified")
                self.assertNotIn("private", output.getvalue())

    def test_reordered_columns_and_equal_prices_are_compared_by_exact_name(self):
        table, fields = inspect(fixture(wide=True)), order(order_rows())
        original = deepcopy((table, fields))
        with patch.object(config, "render", side_effect=AssertionError), patch.object(
                config.byd_order, "fetch", side_effect=AssertionError):
            result = config.compare(table, fields)
        self.assertEqual((table, fields), original)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["config"], table)
        self.assertEqual(result["order"]["price"], fields["price"])
        self.assertEqual(set(result["comparison"]), set(config.TARGETS))
        for name, base, option in [("605领航版", "3", "1"), ("710远航版", "5", "7")]:
            pair = result["comparison"][name]
            self.assertEqual(pair["status"], "ok")
            self.assertEqual(pair["base"], dict(status="matched", attrId=base))
            self.assertEqual(pair["option"], dict(status="matched", attrId=option))

    def test_no_cross_trim_inference_when_target_row_is_absent_or_ambiguous(self):
        table = inspect(fixture())
        rows = order_rows()
        for other in [None, rows[0]["name"], "710远航版(天神之眼B)", "710 远航版（天神之眼B）"]:
            changed = rows[1:] if not other else rows + [dict(rows[0], name=other, attrId=10)]
            result = config.compare(table, order(changed))
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["comparison"]["605领航版"]["status"], "ok")
            pair = result["comparison"]["710远航版"]
            self.assertEqual(pair["base"]["status"], "matched")
            self.assertEqual(pair["option"]["status"], "conflict" if other else "unverified")
            self.assertNotIn("attrId", pair["option"])
            self.assertEqual(result["config"]["surcharge_yuan"], 8300)

    def test_price_mismatch_or_lower_bound_never_counts_as_exact_match(self):
        table = inspect(fixture())
        for index in (0, 3):
            for delta, marker in ((0, "起"), (1, ""), (-1, "")):
                rows = order_rows()
                value = rows[index]["price"] + delta
                rows[index].update(price=value, priceRemark=str(value), priceRemarkView=f"{value:,}" + marker)
                result = config.compare(table, order(rows))
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["comparison"]["605领航版"]["status"], "ok")
                pair = result["comparison"]["710远航版"]
                self.assertEqual(pair["status"], "conflict")
                self.assertEqual(pair["option" if index == 0 else "base"]["status"], "conflict")
                self.assertEqual(pair["base" if index == 0 else "option"]["status"], "matched")
                self.assertEqual(result["config"]["surcharge_yuan"], 8300)

    def test_either_source_alone_is_preserved_but_cannot_verify_the_pair(self):
        table = inspect(fixture())
        for source in [order(None), order(order_rows(), "2026款海狮06DM-i")]:
            result = config.compare(table, source)
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["config"], table)
            self.assertEqual(result["order"]["price"]["status"], "unverified")
            self.assertEqual(result["comparison"]["710远航版"]["status"], "unverified")
        fields = order(order_rows())
        missing = config.compare(inspect(""), fields)
        self.assertEqual(missing["status"], "partial")
        self.assertEqual(missing["order"]["price"], fields["price"])
        self.assertEqual(missing["comparison"]["710远航版"]["option"]["status"], "unverified")
        self.assertNotIn("surcharge_yuan", json.dumps(missing))
        self.assertIn("后装", missing["scope"])
        self.assertIn("不能用整车差价推断", missing["scope"])

    def test_other_products_and_noncanonical_endpoints_are_never_linked(self):
        for part, key, value in (("model", "source", "https://invalid.test"),
                                 ("price", "source", "https://invalid.test"),
                                 ("model", "value", dict(goodsId="10051", name=config.MODEL))):
            fields = order(order_rows())
            fields[part][key] = value
            result = config.compare(inspect(fixture()), fields)
            self.assertEqual(result["status"], "partial")
            self.assertTrue(all(row["status"] == "unverified" for row in result["comparison"].values()))

    def test_cli_reads_each_source_once_per_call_and_never_reuses_success(self):
        with patch.object(config, "render", side_effect=[fixture(), ""]) as render, patch.object(
                config.byd_order, "fetch", side_effect=supplier(order_rows())) as fetch:
            for expected, rc in (("ok", 0), ("partial", 1)):
                with redirect_stdout(StringIO()) as output:
                    self.assertEqual(config.main([]), rc)
                self.assertEqual(len(output.getvalue().splitlines()), 1)
                result = json.loads(output.getvalue())
                self.assertEqual(result["status"], expected)
                self.assertNotIn("private", output.getvalue())
                self.assertEqual(result["order"]["price"]["status"], "ok")
        self.assertEqual(render.call_count, 2)
        self.assertCountEqual([call.args[0] for call in fetch.call_args_list],
                              [config.byd_order.BASE + api + "?goodsId=10041"
                               for api in ("getGoodsInfoById", "getFinanceGoodsAttrListByPid")] * 2)
