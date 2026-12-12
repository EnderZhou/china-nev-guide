"""Exercise QQ3 trim identity and field isolation without external requests."""

from contextlib import redirect_stdout
from datetime import datetime
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import qq3_config as qq


SHARE = "420分享版"
MODERN = "420摩登版"
LEGEND = "备注：●表示有此配置， - 表示无此配置 ，○ 表示可选装配置；"
PILE = "限时赠送原厂充电桩（不含安装，限11月22日24时前开票购车客户）"
UPGRADE = "限时免费赠送电动前备箱、自动泊车(310km分享版、420km分享版)"
SHARE_HOME = (
    "<p>310 分享版</p><p>65,432限时一口价（元）</p>"
    "<p>420 分享版</p><p><span>79,123</span><br />限时一口价（元）</p>"
    f"<div>升舱礼</div><div>①限时免费赠送影像(420km热爱版)<br />②{UPGRADE}</div>"
    f"<div>补能礼</div><div>{PILE}</div>")
MODERN_HOME = f"<p>420 摩登版</p><p>88,991官方指导价（元）</p><div>惊喜礼①{PILE}</div>"


def column(name, price, mark, package=False):
    label = "官方指导价（元）" if name == MODERN else "限时一口价（元）"
    data = {
        "车型参数": [{"版型": name}, {label: price}],
        "智能驾驶辅助系统": [{"定速巡航": "●"}, {qq.ACC: mark}],
    }
    if package:
        data["升级包"] = [{"L2级辅助驾驶升级包：\n全速自适应巡航(ACC)、车道居中保持": "○"}]
    return {name: data}


def html(columns, legend=LEGEND):
    payload = json.dumps({"config": columns}, ensure_ascii=False)
    return f'<p class="note">{legend}</p><script>var configJson = {payload};</script>'


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.share = column(SHARE, "79,123", "○", True)
        self.modern = column(MODERN, "88991", "●")
        self.other = column("310分享版", "65,432", "-", True)
        self.bodies = {qq.PAGES[SHARE]: html([self.other, self.share]),
                       qq.PAGES[MODERN]: html([self.modern]),
                       qq.HOMES[SHARE]: SHARE_HOME * 2,
                       qq.HOMES[MODERN]: MODERN_HOME}

    def respond(self, request, timeout):
        url = request.full_url
        body = self.bodies[url]
        if isinstance(body, Exception):
            raise body
        response = BytesIO(body.encode())
        response.geturl = lambda: url
        return response

    def test_four_pages_refetched_and_single_line(self):
        with patch.object(qq, "urlopen", side_effect=self.respond) as mocked, redirect_stdout(StringIO()) as out:
            self.assertEqual(qq.main([]), 0)
            self.assertEqual(len(out.getvalue().splitlines()), 1)
            result = json.loads(out.getvalue())
            for name, record in result.items():
                self.assertEqual(record["source"], qq.PAGES[name])
                self.assertIsNotNone(datetime.fromisoformat(record["checked_at"]).tzinfo)
                offer = record["offer"]
                self.assertEqual(offer["source"], qq.HOMES[name])
                self.assertEqual(offer["status"], "ok")
                self.assertNotIn("checked_at", offer)
                self.assertEqual(offer["charging_pile"], PILE)
                self.assertEqual(offer["price"]["yuan"], record["price"]["yuan"])
            self.assertEqual(result[SHARE]["offer"]["upgrade_gift"], UPGRADE)
            self.assertNotIn("upgrade_gift", result[MODERN]["offer"])
            self.assertIn("是否必须买包、是否另收费、能否叠加一口价均待订单确认", result[SHARE]["interpretation"])
            self.assertNotIn("interpretation", result[MODERN])
            self.assertEqual(result[SHARE]["price"]["yuan"], 79123)
            self.assertEqual(result[SHARE]["price"]["label"], "限时一口价（元）")
            self.assertEqual(result[SHARE]["acc"]["meaning"], "可选装配置")
            self.assertEqual(result[SHARE]["l2_package"]["raw"], "○")
            self.assertIn(qq.ACC, result[SHARE]["l2_package"]["label"])
            self.assertEqual(result[MODERN]["price"]["yuan"], 88991)
            self.assertEqual(result[MODERN]["price"]["label"], "官方指导价（元）")
            self.assertEqual(result[MODERN]["acc"]["raw"], "●")
            self.assertEqual(result[MODERN]["l2_package"]["status"], "not_listed")
            self.bodies[qq.PAGES[SHARE]] = TimeoutError()
            again = qq.check_configs()
            self.assertCountEqual([args.args[0].full_url for args in mocked.call_args_list],
                                  list(self.bodies) * 2)
            self.assertEqual(again[SHARE]["status"], "unverified")
            self.assertNotIn("price", again[SHARE])
            self.assertEqual(again[MODERN]["status"], "ok")

    def test_home_price_conflicts_and_missing_home_keep_verified_config(self):
        for body in (TimeoutError(), "", MODERN_HOME, SHARE_HOME.replace("79,123", "79,123起"),
                     SHARE_HOME.replace("限时一口价", "官方指导价"),
                     SHARE_HOME.replace("79,123", "80,123"),
                     SHARE_HOME + SHARE_HOME.replace("79,123", "80,123")):
            self.bodies[qq.HOMES[SHARE]] = body
            with patch.object(qq, "urlopen", side_effect=self.respond), redirect_stdout(StringIO()) as out:
                self.assertEqual(qq.main([]), 1)
            result = json.loads(out.getvalue())
            record = result[SHARE]
            self.assertEqual(record["status"], "unverified")
            self.assertEqual(record["offer"]["status"], "unverified")
            self.assertEqual(record["offer"]["source"], qq.HOMES[SHARE])
            self.assertEqual(record["price"]["yuan"], 79123)
            self.assertEqual(record["acc"]["meaning"], "可选装配置")
            self.assertNotIn("interpretation", record)
            self.assertEqual(result[MODERN]["status"], "ok")

    def test_budget_uses_each_fresh_label_and_never_a_conflict(self):
        def quote(amount, expected):
            with patch.object(qq, "urlopen", side_effect=self.respond), redirect_stdout(StringIO()) as output:
                self.assertEqual(qq.main(["--budget", str(amount)]), expected)
            return json.loads(output.getvalue())
        data = quote(85000, 0)
        self.assertEqual(data[SHARE]["budget"]["balance_yuan"], 5877)
        self.assertIn("净加价", data[SHARE]["budget"]["explanation"])
        self.assertEqual(data[MODERN]["budget"]["balance_yuan"], -3991)
        self.assertIn("已超预算", data[MODERN]["budget"]["explanation"])
        self.bodies[qq.HOMES[SHARE]] = TimeoutError()
        data = quote(88991, 1)
        self.assertNotIn("budget", data[SHARE])
        self.assertEqual(data[MODERN]["budget"]["balance_yuan"], 0)

    def test_acc_charge_unknown_even_when_room_for_options_is_positive(self):
        for limit in ([], ["--budget", "90000"], ["--budget", "70000"]):
            with patch.object(qq, "urlopen", side_effect=self.respond), redirect_stdout(StringIO()) as output:
                self.assertEqual(qq.main(limit), 0)
            data = json.loads(output.getvalue())
            decision = data[SHARE]["acc_decision"]
            self.assertEqual(decision["extra_charge"], "待核")
            self.assertIsNone(decision["confirmed_fee_yuan"])
            self.assertIn("是否另外收钱还没查到", decision["conclusion"])
            self.assertEqual("10,877" in decision["conclusion"], "90000" in limit)
            self.assertNotIn("acc_decision", data[MODERN])

    def test_missing_or_conflicting_terms_not_filled_from_hidden_or_wrong_trim(self):
        for bad in (SHARE_HOME.replace("420km分享版", "420km热爱版"),
                    SHARE_HOME.replace("不含安装", "含安装"),
                    SHARE_HOME.replace(PILE, f"<!--{PILE}--><script>{PILE}</script>"),
                    SHARE_HOME + SHARE_HOME.replace("11月", "12月"),
                    SHARE_HOME + SHARE_HOME.replace("自动泊车", "其他功能")):
            self.bodies[qq.HOMES[SHARE]] = bad
            with patch.object(qq, "urlopen", side_effect=self.respond):
                record = qq.fetch(SHARE)
            self.assertEqual(record["offer"]["status"], "unverified")
            self.assertEqual(record["offer"]["price"]["yuan"], 79123)
            self.assertNotIn("interpretation", record)

    def test_interpretation_requires_optional_acc_and_matching_optional_package(self):
        base = html([self.share])
        for changed in (base.replace("○", "●", 1), base.replace('保持": "○"', '保持": "-"'),
                        base.replace("包：\\n" + qq.ACC, "包：\\n其他功能"),
                        base.replace("包：\\n", "包：\\n不含"),
                        base.replace(LEGEND, "")):
            self.assertNotEqual(changed, base)
            self.bodies[qq.PAGES[SHARE]] = changed
            with patch.object(qq, "urlopen", side_effect=self.respond):
                self.assertNotIn("interpretation", qq.fetch(SHARE))

    def test_missing_repeated_or_mismatched_column_and_empty_page(self):
        for bad in ("", "<html/>", html([]), html([self.other]), html([self.modern]),
                    html([self.share, self.share]), html([{SHARE: self.modern[MODERN]}]),
                    html([self.share, self.other]).replace("310分享版", SHARE)):
            self.bodies[qq.PAGES[SHARE]] = bad
            with patch.object(qq, "urlopen", side_effect=self.respond), redirect_stdout(StringIO()) as out:
                self.assertEqual(qq.main([]), 1)
            result = json.loads(out.getvalue())
            self.assertEqual(result[SHARE]["status"], "unverified")
            self.assertNotIn("acc", result[SHARE])
            self.assertEqual(result[MODERN]["status"], "ok")

    def test_missing_legend_does_not_erase_price_or_invent_meaning(self):
        for legend in ("", LEGEND.replace("可选装配置", "标配")):
            record = qq.parse_config(html([self.share], legend), SHARE)
            self.assertEqual(record["price"]["yuan"], 79123)
            self.assertEqual(record["legend"]["status"], "unverified")
            self.assertEqual(record["acc"]["raw"], "○")
            self.assertNotIn("meaning", record["acc"])
            self.assertEqual(record["status"], "unverified")

    def test_acc_not_inferred_from_cruise_package_or_other_trim(self):
        rows = self.share[SHARE]["智能驾驶辅助系统"]
        for fields in ([], [{qq.ACC: "●（限时赠送）"}], [{qq.ACC: "-"}, {qq.ACC: "○"}]):
            rows[1:] = fields
            record = qq.parse_config(html([self.share, self.other]), SHARE)
            self.assertEqual(record["acc"]["status"], "unverified")
            self.assertEqual(record["cruise"]["meaning"], "有此配置")
            self.assertEqual(record["l2_package"]["status"], "ok")

    def test_bad_price_missing_or_changed_package_keeps_acc(self):
        for package in (None, [{"L2级辅助驾驶升级包：仅其他功能": "○"}]):
            self.share[SHARE]["升级包"] = package
            self.share[SHARE]["车型参数"][1]["限时一口价（元）"] = "7,9,123"
            record = qq.parse_config(html([self.share]), SHARE)
            self.assertEqual(record["status"], "unverified")
            self.assertEqual(record["l2_package"]["status"], "unverified")
            self.assertNotIn("yuan", record["price"])
            self.assertEqual(record["acc"]["meaning"], "可选装配置")
