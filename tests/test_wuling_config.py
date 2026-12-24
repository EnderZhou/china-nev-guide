"""Synthetic SGMW HTML and directory data. No live HTTP in package tests."""

from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timedelta
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import wuling_config as w


MINI = [
    ["款型名称", "205km 进阶款", "205km 臻享款", "301km 进阶款", "301km 臻享款"],
    ["上市价格", "4.38万", "4.88万", "4.88万", "5.38万"],
    ["车身形式"] + ["4门4座"] * 4,
    ["CLTC工况续航里程（km）", "205", "205", "301", "301"],
    ["直流快充时间（SOC 30%-80%，常温）", "30min", "31min", "32min", "33min"],
    ["倒车影像", "-", "●", "-", "●"],
    ["后倒车雷达"] + ["●"] * 4,
    ["套色车顶（黑色）"] + ["○ "] * 4,
]
STAR = [
    ["车型", "60km 进阶型", "130km 领航型", "130km 旗舰型", "130km 高功率旗舰型", "510km 领航型", "510km 旗舰型"],
    ["官方指导价", "9.78万", "10.78万", "11.78万", "12.78万", "11.78万", "12.78万"],
    ["车身结构"] + ["5门5座SUV"] * 6,
    ["CLTC续航里程（km）", "60", "130", "130", "130", "510", "510"],
    ["燃料形式"] + ["插电式混合动力"] * 4 + ["纯电动"] * 2,
    ["前排座椅通风加热", "-", "-", "●", "●", "-", "●"],
    ["定速巡航", "●", "●", "-", "-", "●", "-"],
    ["0-130km/h全速域自适应巡航", "-", "-", "●", "●", "-", "●"],
    ["高速领航辅助", "-", "-", "○", "-", "-", "○"],
]


def page(series, car_id=None, rows=None, flag=0):
    name = w.MODELS[series]
    mini = series == "miniev"
    rows = rows or (MINI if mini else STAR)
    prices = [43800, 54800] if mini else [107800, 137800]
    legend = w.LEGENDS[series]
    card = (f'<div class="car-name">{name}</div><div class="car-price">'
            f'￥{prices[0]/10000:.2f}-{prices[1]/10000:.2f}万</div>')
    url = w.URLS[car_id] if car_id else w.CATALOG
    state = [["Reactive", 1], {"path": 2}, url[len(w.BASE):]]

    def add(item):
        state.append(item)
        return len(state) - 1

    if car_id:
        title = name
        add(dict(marketNaming=add(name), minPrice=add(prices[0]), maxPrice=add(prices[1])))
        cells = "".join("<tr>" + "".join(f"<td><span>{v}</span></td>" for v in row) + "</tr>" for row in rows)
        body = (("" if mini else card) + name + "参数配置" + f'<table class="config-table">{cells}</table>'
                f'<div class="remark-content">{legend}</div>')
    else:
        title = "五菱银标"
        body = card * len(w.IDS[series])
        config = json.dumps([{"value": [dict(name=row[0], value=row[1:]) for row in rows]}])
        for key, kind in w.IDS[series].items():
            spec = add(dict(vehicleId=add(key), configDetails=add(config), remark=add(legend)))
            add(dict(marketNaming=add(name), brandType=add("银标"), id=add(key), vehicleConfigDetails=spec,
                     isOnSale=add(1 if kind == "纯电" else flag), isDelete=add(0), enableStatus=add(1),
                     dynamicType=add("纯电动力" if kind == "纯电" else "混合动力"), minPrice=add(prices[0]),
                     maxPrice=add(prices[1]), updatedBy=add("PRIVATE_DO_NOT_EMIT")))
    return (f'<title>{title} - 上汽通用五菱SGMW官网</title>{body}'
            f'<script type="application/json" id="__NUXT_DATA__">{json.dumps(state)}</script>')


class LaunchTests(unittest.TestCase):
    sample = ("五菱星光S 2025款，限时先享置换补贴价，纯电510km旗舰型10.78万元（上市指导价11.78万元）。"
              "即日起至2025年9月30日，1000元下订。超值焕新礼：不限品牌10000元置换补贴。"
              "超足金融礼：24期0息。置换补贴价=上市指导价-厂家置换补贴10000元。活动有效期：2025年8月15日-9月30日")

    def test_archive_price_is_after_trade_in_and_expired(self):
        with patch.object(w, "fetch", return_value=(self.sample, None)) as fetch:
            offer = w.check_launch()
            fetch.assert_called_once_with(w.LAUNCH)
        self.assertTrue(offer["expired"])
        self.assertEqual(offer["after_trade_in_yuan"], 107800)
        self.assertEqual(offer["launch_yuan"], 117800)

    def test_archive_mismatch_must_not_reuse_earlier_prices(self):
        for bad in (self.sample * 2, self.sample.replace("10.78", "11.78"), self.sample.replace("24期", "36期"),
                    self.sample.replace("旗舰型", "领航型"), self.sample.replace("2025年9", "2026年9")):
            with patch.object(w, "fetch", return_value=(bad, None)):
                offer = w.check_launch()
                self.assertEqual(offer["status"], "unverified")
                self.assertNotIn("launch_yuan", offer)


class WulingTests(unittest.TestCase):
    def setUp(self):
        self.pages = {}
        client = patch.object(w, "urlopen", side_effect=self.respond)
        self.mock = client.start()
        self.addCleanup(client.stop)

    def respond(self, request, timeout):
        self.assertEqual(request.get_header("Cache-control"), "no-cache")
        key = next((i for i, url in w.URLS.items() if url == request.full_url), None)
        self.assertEqual(request.full_url, w.URLS[key] if key else w.CATALOG)
        html = self.pages[key]
        if isinstance(html, Exception):
            raise html
        result = BytesIO(html.encode())
        result.geturl = lambda: request.full_url
        return result

    def prepare(self, series):
        self.pages = {i: page(series, i) for i in [*w.IDS[series], None]}

    def cli(self, series, budget, status=0):
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(w.main(["--series", series, "--budget", str(budget)]), status)
        line = out.getvalue()
        self.assertEqual(len(line.splitlines()), 1)
        self.assertNotIn("PRIVATE_DO_NOT_EMIT", line)
        self.assertEqual(line.count('"checked_at"'), 1)
        data = json.loads(line)
        self.assertEqual(datetime.fromisoformat(data["checked_at"]).utcoffset(), timedelta(hours=8))
        self.assertEqual(w.valid_report(data), status == 0)
        return data

    def test_same_price_different_camera_and_range(self):
        self.prepare("miniev")
        result = self.cli("miniev", 49000)
        trims = result["trims"]
        self.assertEqual(trims["205km 臻享款"]["price"], trims["301km 进阶款"]["price"])
        self.assertEqual(trims["205km 臻享款"]["camera"], "标配")
        self.assertEqual(trims["301km 进阶款"]["camera"], "无")
        self.assertEqual(trims["301km 进阶款"]["radar"], "标配")
        self.assertEqual(trims["301km 进阶款"]["dc_30_80_min"], 32)
        self.assertEqual(result["estimate"]["by_trim"]["301km 臻享款"], "至少需净优惠 4800 元")
        self.assertEqual(result["price_range"], dict(status="conflict", directory_yuan=[43800, 54800],
                                                     table_yuan=[43800, 53800]))
        self.assertEqual(result["order"]["status"], "unverified")

    def test_roof_is_optional_without_fee_and_rechecks_each_followup(self):
        self.prepare("miniev")
        for budget, expected in ((44000, "还可净加 200 元"), (43800, "刚好够"), (43799, "至少需净优惠 1 元")):
            data = self.cli("miniev", budget)
            self.assertEqual(data["estimate"]["by_trim"]["205km 进阶款"], expected)
            self.assertEqual(data["trims"]["205km 进阶款"]["black_roof"], "选装")
            self.assertIn("选装费用待核", data["estimate"]["scope"])
        self.assertCountEqual([q.args[0].full_url for q in self.mock.call_args_list], [w.URLS[321], w.CATALOG] * 3)

    def test_star_power_and_high_power_trim_not_interchangeable(self):
        self.prepare("xingguangs")
        result = self.cli("xingguangs", 128000)
        trims = result["trims"]
        self.assertEqual(result["catalog"]["isOnSale"], {"纯电": 1, "插混": 0})
        self.assertEqual(result["order"]["status"], "unverified")
        self.assertEqual(trims["插混 130km 旗舰型"]["acc"], "标配")
        self.assertEqual(trims["纯电 510km 领航型"]["acc"], "无")
        self.assertEqual(trims["纯电 510km 领航型"]["cruise"], "标配")
        self.assertEqual(trims["纯电 510km 领航型"]["front_vent_heat"], "无")
        self.assertEqual(trims["纯电 510km 旗舰型"]["highway_assist"], "选装")
        self.assertEqual(trims["插混 130km 高功率旗舰型"]["highway_assist"], "无")
        self.assertEqual(result["estimate"]["by_trim"]["纯电 510km 旗舰型"], "还可净加 200 元")
        self.assertEqual(self.cli("xingguangs", 118000)["estimate"]["by_trim"]["纯电 510km 旗舰型"],
                         "至少需净优惠 9800 元")
        self.assertCountEqual([q.args[0].full_url for q in self.mock.call_args_list],
                              [w.URLS[301], w.URLS[304], w.CATALOG] * 2)

    def test_estimate_distinguishes_conflict_unknown_fee_and_budget(self):
        self.prepare("xingguangs")
        data = self.cli("xingguangs", 118000)
        estimate = data["estimate"]
        self.assertIn("页头和目录为 107,800 至 137,800 元", estimate["price_note"])
        self.assertIn("逐版表为 97,800 至 127,800 元", estimate["price_note"])
        self.assertIn("可选不能证明收费或免费", estimate["scope"])
        self.assertIn("只有订单确认净收费", estimate["scope"])
        self.assertEqual(estimate["by_trim"]["纯电 510km 旗舰型"], "至少需净优惠 9800 元")
        data["price_range"] = w.price_range(data["trims"], [97800, 127800])
        self.assertEqual(w.estimate(data, 118000)["price_note"], "")

    def test_price_margin_is_inclusive_and_not_an_option_fee(self):
        self.prepare("xingguangs")
        result = self.cli("xingguangs", 118000)["estimate"]
        self.assertIn("插混 0、纯电 1", result["scope"])
        self.assertIn("插混 130km 旗舰型、纯电 510km 领航型按表价最多可净加 200 元，"
                      "加 200 元刚好 118000 元，加 201 元才超 1 元。", result["budget_limits"])
        self.prepare("miniev")
        exact = self.cli("miniev", 43800)["estimate"]
        self.assertEqual(len(exact["budget_limits"]), 1)
        self.assertIn("加 0 元刚好 43800 元，加 1 元才超 1 元", exact["budget_limits"][0])
        self.assertFalse(self.cli("miniev", 43799)["estimate"]["budget_limits"])

    def test_roof_gap_includes_no_surcharge_and_conditional_surcharge(self):
        self.prepare("miniev")
        data = self.cli("miniev", 49000)
        self.assertEqual(data["estimate"]["option_gaps"], {
            "301km 臻享款": "301km 臻享款选装黑顶是否收费待核。即使不另收费，仍至少需净优惠 4800 元。"
                         "若订单确认另收 X 元，则至少需净优惠（4800＋X）元。"
        })
        self.assertEqual(w.estimate(data, 53800)["option_gaps"], {})
        self.assertEqual(set(w.estimate(data, 43799)["option_gaps"]), set(w.TRIMS["miniev"]))

    def test_highway_gap_applies_only_to_optional_over_budget_trims(self):
        self.prepare("xingguangs")
        data = self.cli("xingguangs", 117800)
        gaps = data["estimate"]["option_gaps"]
        self.assertEqual(set(gaps), {"纯电 510km 旗舰型"})
        self.assertIn("高速领航辅助是否收费待核", gaps["纯电 510km 旗舰型"])
        self.assertIn("（10000＋X）元", gaps["纯电 510km 旗舰型"])
        data["trims"]["插混 130km 高功率旗舰型"]["highway_assist"] = "标配"
        revised = w.estimate(data, 117799)["option_gaps"]
        self.assertEqual(set(revised), {"插混 130km 旗舰型", "纯电 510km 旗舰型"})
        self.assertIn("（1＋X）元", revised["插混 130km 旗舰型"])
        self.assertIn("（10001＋X）元", revised["纯电 510km 旗舰型"])

    def test_sale_note_uses_both_live_flags_without_promising_orders(self):
        self.prepare("xingguangs")
        data = self.cli("xingguangs", 118000)
        note = data["estimate"]["sale_note"]
        self.assertIn("插混 0、纯电 1", note)
        self.assertIn("不能据此判断当地能否接新单", note)
        data["catalog"]["isOnSale"] = {"插混": 1, "纯电": 0}
        self.assertIn("插混 1、纯电 0", w.estimate(data, 118000)["sale_note"])
        self.prepare("miniev")
        self.assertEqual(self.cli("miniev", 49000)["estimate"]["sale_note"], "")

    def test_cross_page_reordered_columns_match_by_name(self):
        self.prepare("xingguangs")
        reverse = [[row[0], *row[:0:-1]] for row in STAR]
        self.pages[304] = page("xingguangs", 304, reverse)
        self.assertTrue(w.valid_report(w.check_config("xingguangs")))
        reverse[-1] = STAR[-1]
        self.pages[304] = page("xingguangs", 304, reverse)
        result = self.cli("xingguangs", 128000, 1)
        self.assertNotIn("estimate", result)
        self.assertFalse(result["trims"])

    def test_page_failure_does_not_promote_directory_to_order(self):
        self.prepare("xingguangs")
        self.pages[304] = w.HTTPError(w.URLS[304], 403, "PRIVATE_DO_NOT_EMIT", {}, None)
        result = self.cli("xingguangs", 100000, 1)
        self.assertEqual(result["pages"]["插混"]["reason"], "HTTP 403")
        self.assertEqual(result["pages"]["纯电"]["status"], "ok")
        self.assertEqual(result["order"]["status"], "unverified")
        self.assertNotIn("estimate", result)
        self.prepare("miniev")
        self.pages[None] = TimeoutError()
        self.assertEqual(self.cli("miniev", 50000, 1)["catalog"]["status"], "unverified")

    def test_wrong_generation_missing_column_or_invalid_legend(self):
        self.prepare("miniev")
        html = self.pages[321]
        for wrong in (html.replace("第五代", "第三代"), html.replace("4.88万", "4.88万起"),
                      html.replace("代表选装", "代表标配"), html.replace("205km 臻享款", "205km 进阶款"),
                      html.replace("○ ", "○ 另加价"), html.replace("SOC 30%", "SOC 20%"),
                      html.replace("<td><span>32min</span></td>", "")):
            self.pages[321] = wrong
            result = self.cli("miniev", 50000, 1)
            self.assertEqual(result["pages"]["纯电"]["status"], "unverified")
            self.assertNotIn("estimate", result)

    def test_wrong_power_or_malformed_sale_flag(self):
        self.prepare("xingguangs")
        self.pages[None] = page("xingguangs", flag=True)
        self.assertNotIn("estimate", self.cli("xingguangs", 130000, 1))
        self.prepare("xingguangs")
        self.pages[304] = self.pages[304].replace("插电式混合动力", "纯电动", 1)
        self.assertEqual(self.cli("xingguangs", 130000, 1)["pages"]["插混"]["status"], "unverified")

    def test_partial_or_modified_output_rejected_by_validator(self):
        self.prepare("miniev")
        result = w.check_config("miniev")
        self.assertTrue(w.valid_report(result))
        for key in ["pages", "price_range", "catalog", "order", "trims", "checked_at", "source"]:
            other = deepcopy(result)
            other.pop(key)
            self.assertFalse(w.valid_report(other))
        other = deepcopy(result)
        other["trims"]["205km 进阶款"]["price"]["yuan"] = 1
        self.assertFalse(w.valid_report(other))
        other = deepcopy(result)
        other["checked_at"] = "unknown"
        self.assertFalse(w.valid_report(other))
        result["catalog"]["isOnSale"]["纯电"] = "0"
        self.assertFalse(w.valid_report(result))
