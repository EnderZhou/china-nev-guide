"""Offline checks for named Geely columns, order isolation and launch-price budgets."""

from contextlib import redirect_stdout
from datetime import datetime
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import xingyuan_config as xy


ORDER = "https://matrix.geely.com/mall-design/overview/123456"
ORDER_LINK = f'<a href="{ORDER}"><button>立即定购</button></a>'
SHELL = "<title>吉利银河</title><script>var placeholder='星愿 1万元'</script>"


def row(name, *data):
    return {"name": name, "data": list(data)}


class XingyuanTests(unittest.TestCase):
    def setUp(self):
        # Deliberately differ from both the order of price cards and the requested ordering.
        self.header = [row("续航", "410km", "410km", "310km", "310km"),
                       row("版型", "向往版", "乘风版", "向往版", "乘风版")]
        self.basic = [row("车身结构", "5门5座轿车", "", "", ""),
                      row("CLTC工况续航里程（km）", "410", "", "310", "")]
        self.features = [row("540°全景影像", "—", "●", "○", "●"),
                         row("双驱防夹电尾门", "—", "●", "—", "●")]
        self.table = {
            "fixedHeader": self.header,
            "configuration": [row("基本参数", *self.basic), row("舒适驾乘", *self.features)],
            "remark": "注：<br/>1、“●”表示有此配备，“—”表示无此配备，“○”表示可选装；",
        }
        self.cards = ""
        for name, price in [("310km 乘风版", "7.18"), ("410km乘风版", "7.88"),
                            ("310km向往版", "6.4567"), ("410km 向往版", "7.18")]:
            details = "<p>540&deg;全景影像</p><p>双驱防夹电尾门</p>" if "乘风" in name else ""
            self.cards += (f'<div class="model">{name}</div><div class="guidance">'
                           f'<div class="guidance">上市指导价</div><div class="prize">{price}万元</div>'
                           f'</div><div class="detail">{details}</div>')
        self.order = SHELL

    def html(self):
        return ("<title>吉利星愿</title>" + ORDER_LINK + self.cards +
                f"<script>window.configJson = {json.dumps(self.table, ensure_ascii=False)};</script>")

    def fetch(self, request, timeout):
        url = request.full_url
        body = {xy.SOURCE: self.html(), ORDER: self.order}[url]
        if isinstance(body, Exception):
            raise body
        response = BytesIO(body.encode())
        response.geturl = lambda: url
        return response

    def test_fresh_each_run_named_columns_equipment_and_signed_balances(self):
        with patch.object(xy, "urlopen", side_effect=self.fetch) as get, redirect_stdout(StringIO()) as output:
            self.assertEqual(xy.main(["--budget", "72000"]), 0)
            self.assertEqual(len(output.getvalue().splitlines()), 1)
            report = json.loads(output.getvalue())
            self.assertIsNotNone(datetime.fromisoformat(report["checked_at"]).tzinfo)
            self.assertEqual(output.getvalue().count('"checked_at"'), 1)
            self.assertEqual(report["source"], xy.SOURCE)
            self.assertEqual(report["order"]["source"], ORDER)
            self.assertEqual(report["order"]["status"], "unverified")
            self.assertIn("框架", report["order"]["reason"])
            trims = report["trims"]
            self.assertEqual([t["budget"]["balance_yuan"] for t in trims.values()], [7433, 200, 200, -6800])
            self.assertTrue(all(t["seats"] == 5 for t in trims.values()))
            self.assertEqual(trims["310km向往版"]["panorama"], "可选装")
            self.assertEqual(trims["310km向往版"]["tailgate"], "无此配备")
            self.assertEqual(trims["310km乘风版"]["panorama"], "有此配备")
            self.assertEqual(trims["410km向往版"]["panorama"], "无此配备")
            self.assertEqual(trims["410km乘风版"]["price"]["label"], "上市指导价")
            self.assertIn("超出预算", trims["410km乘风版"]["budget"]["explanation"])
            self.cards = self.cards.replace("7.88", "7.99")
            self.order = TimeoutError()
            again = xy.check_config()
            self.assertEqual(again["status"], "ok")
            self.assertEqual(again["order"]["status"], "unverified")
            self.assertEqual(again["trims"]["410km乘风版"]["price"]["yuan"], 79900)
            self.assertEqual([call.args[0].full_url for call in get.call_args_list], [xy.SOURCE, ORDER] * 2)

    def test_changed_budget_keeps_both_410_columns_and_optional_mark(self):
        self.features[0]["data"][0] = "○"
        with patch.object(xy, "urlopen", side_effect=self.fetch), redirect_stdout(StringIO()) as output:
            self.assertEqual(xy.main(["--budget", "79000"]), 0)
        report = json.loads(output.getvalue())
        self.assertIn("410km向往版上市指导价 71,800 元，540°全景影像可选装，双驱防夹电尾门无此配备",
                      report["comparison_410"])
        self.assertIn("410km乘风版上市指导价 78,800 元，540°全景影像有此配备，双驱防夹电尾门有此配备",
                      report["comparison_410"])
        self.assertEqual(report["trims"]["410km乘风版"]["budget"]["balance_yuan"], 200)
        self.assertIn("净加价正好 200 元时刚好够，超过 200 元才超预算", report["comparison_410"])

    def test_inclusive_price_boundary_tracks_changed_official_card(self):
        self.cards = self.cards.replace("7.88", "7.89")
        with patch.object(xy, "urlopen", side_effect=self.fetch):
            trims = xy.check_config()["trims"]
        for limit, wording in [(78899, "净优惠至少要有 1 元"), (78900, "刚好达到裸车上限"),
                               (78901, "超过 1 元才超预算"), (79000, "超过 100 元才超预算")]:
            with self.subTest(limit=limit):
                result = xy.compare_budget(trims, limit)
                self.assertIn("410km向往版上市指导价 71,800 元", result)
                self.assertIn("410km乘风版上市指导价 78,900 元", result)
                self.assertIn(wording, result.split("410km乘风版")[1])
                self.assertEqual(trims["410km乘风版"]["budget"]["balance_yuan"], limit - 78900)

    def test_quote_followup_refreshes_both_pages_and_preserves_user_base(self):
        args = ["--budget", "79000", "--quote-base", "78800", "--add", "200", "--add", "201"]
        self.cards = self.cards.replace("7.88", "7.95")
        with patch.object(xy, "urlopen", side_effect=self.fetch) as get, redirect_stdout(StringIO()) as output:
            self.assertEqual(xy.main(args), 0)
        report = json.loads(output.getvalue())
        self.assertEqual([call.args[0].full_url for call in get.call_args_list], [xy.SOURCE, ORDER])
        self.assertEqual(report["trims"]["410km乘风版"]["price"]["yuan"], 79500)
        rows = report["user_quotes"]["rows"]
        self.assertEqual([(q["total_yuan"], q["balance_yuan"], q["within_budget"]) for q in rows],
                         [(79000, 0, True), (79001, -1, False)])

    def test_quote_summary_distinguishes_remaining_exact_and_excess(self):
        quotes = [{"total_yuan": n} for n in (78800, 79000, 79001)]
        self.assertEqual(xy.quote_summary(quotes, 79000),
                         "按你给出的报价，第 1 家裸车 78,800 元，还剩 200 元。"
                         "第 2 家裸车 79,000 元，正好达到上限，没有超。"
                         "第 3 家裸车 79,001 元，超出 1 元。")

    def test_quote_arithmetic_does_not_claim_site_success(self):
        with patch.object(xy, "fetch", side_effect=TimeoutError()), redirect_stdout(StringIO()) as output:
            self.assertEqual(xy.main(["--budget", "79000", "--quote-base", "80000", "--add", "-1000"]), 1)
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "unverified")
        self.assertFalse(report["trims"])
        self.assertEqual(report["user_quotes"]["rows"][0]["total_yuan"], 79000)
        self.assertIn("未证实", report["user_quotes"]["scope"])

    def test_misaligned_header_unknown_symbol_missing_field_or_conflict(self):
        for field, values in [(self.header[0], ["310km", "310km", "410km", "410km"]),
                              (self.header[1], ["向往版", "向往版", "向往版", "乘风版"]),
                              (self.features[0], ["—", "●", "—"]),
                              (self.features[0], ["?", "●", "—", "●"]),
                              (self.features[1], ["—", "—", "—", "●"]),
                              (self.basic[0], ["", "", "", ""])]:
            with self.subTest(values=values), patch.dict(field, data=values), \
                    patch.object(xy, "urlopen", side_effect=self.fetch):
                result = xy.check_config()
                self.assertEqual(result["status"], "unverified")
                self.assertEqual(result["trims"], {})
        self.features[0]["name"] = "高清倒车影像"
        with patch.object(xy, "urlopen", side_effect=self.fetch):
            self.assertEqual(xy.check_config()["status"], "unverified")

    def test_invalid_legend_duplicate_table_missing_or_ambiguous_price(self):
        html = self.html()
        for bad in (html.replace("可选装", "无此配备"), html + html,
                    html.replace("上市指导价", "成交价", 1), html.replace("7.18万元", "7.18万元起"),
                    html.replace("310km 乘风版", "410km 乘风版"), "<!--" + html + "-->"):
            with patch.object(xy, "fetch", side_effect=[bad, SHELL]), redirect_stdout(StringIO()) as output:
                self.assertEqual(xy.main(["--budget", "72000"]), 1)
                self.assertEqual(json.loads(output.getvalue())["trims"], {})
                self.assertNotIn("balance_yuan", output.getvalue())

    def test_network_failure_does_not_reuse_a_previous_result(self):
        with patch.object(xy, "urlopen", side_effect=TimeoutError()):
            failure = xy.check_config()
        self.assertEqual(failure["status"], "unverified")
        self.assertEqual(failure["order"]["status"], "unverified")
        self.assertFalse(failure["trims"])

    def test_unrecognized_order_link_never_followed(self):
        with patch.object(xy, "fetch", return_value=self.html().replace(ORDER, "https://example.org")) as get:
            result = xy.check_config()
        get.assert_called_once_with(xy.SOURCE)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["order"]["status"], "unverified")
        self.assertIsNone(result["order"]["source"])
