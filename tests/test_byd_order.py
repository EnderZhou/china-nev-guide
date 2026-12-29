"""Offline regression for independent BYD order fields and fresh evidence."""

from contextlib import redirect_stdout
from datetime import datetime
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import byd_order


class OrderTests(unittest.TestCase):
    def setUp(self):
        self.item = {"id": "42", "name": "示例二代", "carRights": {
            "goodsId": "42", "title": "权益", "content": ["审批条件"],
            "cards": [{"title": "购车礼", "content": ["适用条款"]}]}}
        self.row = {"goodId": "42", "attrId": "12", "type": "车型", "name": "舒享",
                    "price": 61000.0, "priceRemark": "61,000起", "priceRemarkView": "61,000",
                    "no_stock": 0}
        self.details = {"code": 0, "isSuccess": True, "data": {"goodsinfoList": {"items": [self.item]}}}
        self.listing = {"code": 0, "isSuccess": True, "data": [self.row]}
        mock = patch.object(byd_order, "urlopen", side_effect=self.respond)
        self.request = mock.start()
        self.addCleanup(mock.stop)

    def respond(self, request, timeout):
        url = request.full_url
        value = self.details if "getGoodsInfoById" in url else self.listing
        if isinstance(value, Exception):
            raise value
        response = BytesIO(value if isinstance(value, bytes) else json.dumps(value).encode())
        response.geturl = lambda: url
        return response

    def check(self):
        return byd_order.check_order(42, "示例二代")

    def assert_unknown(self, field):
        self.assertEqual(field["status"], "unverified")
        self.assertNotIn("value", field)
        self.assertNotIn("sha256", field)

    def test_each_call_reads_each_feed_once_and_keeps_both_price_labels(self):
        result = self.check()
        self.assertEqual(self.request.call_count, 2)
        for field in result.values():
            self.assertEqual(field["status"], "ok")
            self.assertTrue(field["source"].endswith("?goodsId=42"))
            self.assertIsNotNone(datetime.fromisoformat(field["checked_at"]).tzinfo)
            self.assertRegex(field["sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(result["price"]["value"][0]["starting_price"])
        self.assertEqual(result["price"]["value"][0]["priceRemarkView"], "61,000")
        self.assertEqual(result["stock"]["value"], [{"attrId": "12", "name": "舒享", "no_stock": 0}])
        self.assertEqual(result["terms"]["value"]["cards"][0]["content"], ["适用条款"])
        self.listing = TimeoutError()
        self.assert_unknown(self.check()["price"])
        self.assertEqual(self.request.call_count, 4)

    def test_only_meaningful_field_changes_update_its_fingerprint(self):
        self.listing["data"].append(dict(self.row, attrId="11", name="基础"))
        before = self.check()
        self.listing["data"].reverse()
        self.listing["timestamp"] = 12345
        self.row["no_stock"] = 1
        self.item["carRights"]["content"] = ["条件变化"]
        after = self.check()
        changed = {name for name in before if before[name]["sha256"] != after[name]["sha256"]}
        self.assertEqual(changed, {"terms", "stock"})

    def test_no_model_match_no_publication_even_with_valid_price_feed(self):
        for data in (TimeoutError(), b"<html/>", dict(self.details, isSuccess=False),
                     dict(self.details, data={"goodsinfoList": {"items": []}}),
                     dict(self.details, data={"goodsinfoList": {"items": [dict(self.item, id=43)]}}),
                     dict(self.details, data={"goodsinfoList": {"items": [dict(self.item, name="示例")]}})):
            self.details = data
            for field in self.check().values():
                self.assert_unknown(field)

    def test_bad_listing_cannot_erase_verified_terms(self):
        for data in (TimeoutError(), b"", dict(self.listing, data=[]),
                     dict(self.listing, data=[dict(self.row, goodId="43")]),
                     dict(self.listing, data=[self.row, self.row])):
            self.listing = data
            result = self.check()
            self.assert_unknown(result["price"])
            self.assert_unknown(result["stock"])
            self.assertEqual(result["terms"]["value"]["content"], ["审批条件"])

    def test_fields_cannot_validate_one_another(self):
        self.row["price"] = 100
        self.item["carRights"]["goodsId"] = "43"
        result = self.check()
        self.assert_unknown(result["terms"])
        self.assert_unknown(result["price"])
        self.assertEqual(result["stock"]["status"], "ok")
        self.row.update(price=61000, no_stock=None)
        self.item["carRights"].update(goodsId="42", content=[" "])
        result = self.check()
        self.assert_unknown(result["terms"])
        self.assert_unknown(result["stock"])
        self.assertEqual(result["price"]["value"][0]["yuan"], 61000)

    def test_full_order_survives_client_line_limit(self):
        self.listing["data"] = [dict(self.row, attrId=str(i), name=f"版型{i}") for i in range(18)]
        with patch.object(sys, "argv", ["byd_order.py", "42", "示例二代"]), redirect_stdout(StringIO()) as output:
            self.assertEqual(byd_order.main(), 0)
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        order = json.loads(lines[0])
        self.assertEqual(set(order), {"model", "price", "terms", "stock"})
        self.assertEqual(len(order["stock"]["value"]), 18)
        self.assertEqual(len(order["price"]["value"]), 18)

    def test_cli_returns_json_on_partial_failure(self):
        with patch.object(sys, "argv", ["byd_order.py", "42", "示例二代"]):
            with redirect_stdout(StringIO()):
                self.assertEqual(byd_order.main(), 0)
            self.listing = TimeoutError()
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(byd_order.main(), 1)
            self.assert_unknown(json.loads(output.getvalue())["price"])

    def test_invalid_id_never_requested(self):
        with self.assertRaises(ValueError):
            byd_order.check_order("42&goodsId=77", "示例二代")
        self.request.assert_not_called()

    def cli(self, *flags, status=0):
        with patch.object(sys, "argv", ["byd_order.py", "42", "示例二代", *flags]):
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(byd_order.main(), status)
        return json.loads(output.getvalue())

    def test_budget_preserves_mixed_minima_and_list_prices_even_for_ties(self):
        self.listing["data"].append(dict(self.row, attrId="13", name="舒享增强", priceRemark="61,000"))
        for amount, left, right in [(60999, "至少差 1 元", "差 1 元"),
                                    (61000, "刚到起价", "刚好达到列价"),
                                    (61001, "最多余 1 元", "余 1 元"),
                                    (61100, "最多余 100 元", "余 100 元")]:
            result = self.cli("--budget", str(amount))
            check = result["price"]["budget_check"]
            self.assertEqual(check["budget_yuan"], amount)
            a, b = check["rows"]
            self.assertEqual([a["attrId"], b["attrId"]], ["12", "13"])
            self.assertEqual([a["label"], b["label"]], ["61,000 元起", "61,000 元"])
            self.assertEqual([a["balance"], b["balance"]], [left, right])
            self.assertEqual(a["line"], f"舒享 61,000 元起，{left}。")
            self.assertEqual(b["line"], f"舒享增强 61,000 元，{right}。")
            self.assertEqual(result["price"]["sha256"], self.check()["price"]["sha256"])

    def test_each_named_variant_keeps_its_own_amount_and_balance_in_one_line(self):
        self.row.update(priceRemark="61,000")
        self.listing["data"].insert(0, dict(self.row, attrId="13", name="舒享（选装包甲）",
                                            price=70100, priceRemark="70,100", priceRemarkView="70,100起"))
        result = self.cli("--budget", "70000")
        rows = result["price"]["budget_check"]["rows"]
        self.assertEqual([(r["attrId"], r["line"]) for r in rows],
                         [("12", "舒享 61,000 元，余 9,000 元。"),
                          ("13", "舒享（选装包甲） 70,100 元起，至少差 100 元。")])
        self.assertEqual(result["terms"]["value"]["content"], ["审批条件"])
        self.assertEqual(len(result["stock"]["value"]), 2)

    def test_derived_budget_sentences_do_not_mutate_the_order_or_its_digest(self):
        source = self.check()
        first = self.cli("--budget", "0")
        second = self.cli("--budget", "71000")
        self.assertEqual(first["price"]["budget_check"]["rows"][0]["line"], "舒享 61,000 元起，至少差 61,000 元。")
        self.assertEqual(second["price"]["budget_check"]["rows"][0]["line"], "舒享 61,000 元起，最多余 10,000 元。")
        for result in (first, second):
            for field in source:
                self.assertEqual(result[field]["value"], source[field]["value"])
                self.assertEqual(result[field]["sha256"], source[field]["sha256"])

    def test_budget_does_not_erase_unknown_prices_or_require_stock(self):
        self.row["no_stock"] = None
        self.assertIn("budget_check", self.cli("--budget", "1", status=1)["price"])
        self.row["priceRemarkView"] = "90,000"
        self.assertNotIn("budget_check", self.cli("--budget", "1", status=1)["price"])
        self.assertNotIn("budget_check", self.cli(status=1)["price"])

    def test_budget_invalid_amount_never_fetches(self):
        for invalid in ("-1", "1.50", "12万"):
            with patch("sys.stderr", StringIO()), self.assertRaises(SystemExit):
                self.cli("--budget", invalid)
        self.request.assert_not_called()

    def test_invoice_exception_belongs_to_its_own_goods_and_not_the_general_window(self):
        rights = self.item["carRights"]
        rights["content"] = ["除体验礼外，其他权益请在指定日期开票。"]
        verified = self.check()
        result = self.cli()
        self.assertEqual(result["terms"]["invoice_check"]["excluded"], ["体验礼"])
        self.assertEqual(result["terms"]["sha256"], verified["terms"]["sha256"])
        self.assertNotIn("invoice_check", verified["terms"])
        rights["content"] = ["除体验礼外，其他权益另行判断。"]
        self.assertNotIn("invoice_check", self.cli()["terms"])
        rights["goodsId"] = "44"
        self.assertNotIn("invoice_check", self.cli(status=1)["terms"])

    def test_catalog_alias_requires_a_consistent_item_and_a_distinct_trial_name(self):
        detail = "https://www.byd.com/cn/dynasty-home/models/demo/model-42"
        trial = "示例二代 EV"
        self.item.update(car_type=trial, detailPage={"_path": detail.removeprefix("https://www.byd.com")},
                         testDriver={"_path": "/cn/test-driver?car_id=11&car_name=示例二代%20EV"})
        self.assert_unknown(byd_order.check_order("42", trial)["model"])
        report = byd_order.check_catalog_order("42", trial, title="示例二代", detail_link=detail)
        self.assertEqual(self.request.call_count, 4)
        self.assertEqual(report["model"]["value"], {"goodsId": "42", "name": "示例二代"})
        self.assertEqual(report["model"]["alias_check"], dict(title="示例二代", trial_name=trial,
                                                              detail_path=detail.removeprefix("https://www.byd.com")))
        self.assertNotIn("alias_check", self.check()["model"])
        self.assertEqual(report["model"]["sha256"], self.check()["model"]["sha256"])

    def test_catalog_alias_cannot_reuse_a_stale_name_or_ambiguous_link(self):
        path = "/cn/dynasty-home/models/demo/model-42"
        target = "https://www.byd.com" + path
        trial = "示例二代EV"
        page = "/cn/test-driver?car_name=" + trial
        self.item.update(car_type=trial, detailPage={"_path": path}, testDriver={"_path": page})
        for dirty, url in [({"car_type": "另一款"}, target), ({"name": "新款"}, target),
                           ({"id": "99"}, target), ({"testDriver": None}, target),
                           ({"detailPage": {"_path": path + "-b"}}, target),
                           ({"testDriver": {"_path": page + "&car_name="}}, target),
                           ({"testDriver": {"_path": "https://other.test" + page}}, target),
                           ({"testDriver": {"_path": page + "错"}}, target),
                           ({}, "https://other.test" + path), ({}, target + "?q=1")]:
            with self.subTest(dirty=dirty, url=url), patch.dict(self.item, dirty):
                report = byd_order.check_catalog_order("42", trial, title="示例二代", detail_link=url)
                for field in report.values():
                    self.assert_unknown(field)

    def test_stock_does_not_resolve_local_delivery_commitments(self):
        for flag in (0, 1, None):
            self.row["no_stock"] = flag
            result = self.cli(status=int(flag is None))
            self.assertIn("是否承诺", result["stock"]["scope"])
            self.assertIn("当地", result["stock"]["scope"])
            self.assertEqual(result["stock"].get("sha256"), self.check()["stock"].get("sha256"))

    def waiting_terms(self, nested=False):
        label = "闪充交付礼" if nested else "交付等待礼"
        clause = (label + "说明：补偿天数按照“交车日期-锁单日期-18天”计算。"
                  "锁单日期：以销服系统的订单创建日期为准，如订单创建日期在上市日之前则统一按照上市日期计算。"
                  "权益对象：在2028年2月29日（含）~2028年4月30日（含）期间交车的用户（不含营运车）。")
        card = "自锁单之日起，超过18天未交车，每延期1天交付，赠送1天免费闪充权益（限非营运车主）"
        rights = self.item["carRights"]
        rights["content"] = [clause, "除" + label + "外，" + ("其它" if nested else "其他") + "权益须开票。"]
        rights["cards"] = [dict(title="充电礼", content=["赠送一年", label + "：" + card]) if nested
                           else dict(title=label, content=[card])]
        return rights

    def test_waiting_rule_uses_the_current_terms_card_and_calendar_dates(self):
        for nested in (False, True):
            self.waiting_terms(nested)
            terms = self.cli()["terms"]
            rule = terms["wait_check"]
            self.assertEqual(rule["benefit"], "闪充交付礼" if nested else "交付等待礼")
            self.assertEqual(rule["delivery_inclusive"], ["2028-02-29", "2028-04-30"])
            self.assertEqual(rule["threshold_days"], 18)
            self.assertIn("订单创建", rule["guidance"])
            self.assertIn("普通下订", rule["guidance"])
            self.assertEqual(terms["sha256"], self.check()["terms"]["sha256"])

    def test_conflicting_blank_or_changed_waiting_terms_never_generate_a_rule(self):
        for case in ("renamed", "threshold", "commercial", "reversed", "invalid", "two", "lock", "exception"):
            rights = self.waiting_terms()
            lines = rights["content"]
            if case == "renamed":
                rights["cards"][0]["title"] = "其他礼"
            if case == "threshold":
                lines[0] = lines[0].replace("18天", "16天")
            if case == "commercial":
                lines[0] = lines[0].replace("不含营运车", "含营运车")
            if case == "reversed":
                lines[0] = lines[0].replace("4月30", "1月30")
            if case == "invalid":
                lines[0] = lines[0].replace("2028", "2027")
            if case == "two":
                lines.append(lines[0].replace("4月30", "4月28"))
            if case == "lock":
                lines[0] = lines[0].replace("订单创建", "提交")
            if case == "exception":
                lines.pop()
            with self.subTest(case=case):
                self.assertNotIn("wait_check", self.cli()["terms"])

    def test_two_delivery_dates_compare_to_the_later_verified_start(self):
        self.waiting_terms()
        result = self.cli("--locked", "2028-02-20", "--launch", "2028-03-01",
                          "--delivery", "2028-03-20", "--delivery", "2028-03-19",
                          "--use", "非营运", "--budget", "62000")
        rows = result["terms"]["wait_estimate"]
        self.assertEqual([x["start"] for x in rows], ["2028-03-01"] * 2)
        self.assertEqual([x["elapsed_days"] for x in rows], [19, 18])
        self.assertEqual([x["extra_days"] for x in rows], [1, 0])
        self.assertTrue(all(x["status"] == "calculated" for x in rows))
        self.assertEqual(result["terms"]["sha256"], self.check()["terms"]["sha256"])
        self.assertIn("budget_check", result["price"])

    def test_calendar_boundaries_and_uncertain_launch_date(self):
        self.waiting_terms()
        result = self.cli("--locked", "2028-02-01", "--use", "非营运",
                          "--delivery", "2028-02-28", "--delivery", "2028-02-29",
                          "--delivery", "2028-04-30", "--delivery", "2028-05-01")
        rows = result["terms"]["wait_estimate"]
        self.assertEqual([x["status"] for x in rows], ["outside_window", "launch_unverified",
                                                       "launch_unverified", "outside_window"])
        self.assertTrue(all("extra_days" not in x for x in rows))
        self.assertEqual([x.get("upper_days") for x in rows], [None, 10, 71, None])
        self.assertEqual(rows[1]["locked"], "2028-02-01")

    def test_unsupported_conditions_cannot_turn_into_entitlement(self):
        self.waiting_terms()
        for flags, expected in [((), "use_unverified"), (("--use", "营运"), "excluded_use"),
                                (("--use", "非营运"), "lock_unverified"),
                                (("--locked", "2028-04-01", "--use", "非营运"), "date_conflict"),
                                (("--launch", "2028-04-01", "--use", "非营运"), "date_conflict")]:
            with self.subTest(flags=flags):
                row, = self.cli("--delivery", "2028-03-20", *flags)["terms"]["wait_estimate"]
                self.assertEqual(row["status"], expected)
                self.assertNotIn("extra_days", row)
                self.assertNotIn("upper_days", row)
        self.item["carRights"]["content"] = ["其他说明"]
        report = self.cli("--delivery", "2028-03-20")["terms"]
        self.assertNotIn("wait_estimate", report)
        self.assertNotIn("wait_check", report)

    def test_bad_date_and_duplicate_inputs_do_not_trigger_fetch(self):
        for options in [("--locked", "2028-03-10"), ("--delivery", "2028-02-31"),
                        ("--delivery", "20280229"), ("--use", "家用", "--delivery", "2028-04-30"),
                        ("--locked", "2028-02-01", "--locked", "2028-03-01", "--delivery", "2028-03-12"),
                        ("--budget", "3", "--budget", "6")]:
            with self.subTest(options=options), patch("sys.stderr", StringIO()), self.assertRaises(SystemExit):
                self.cli(*options)
        self.request.assert_not_called()

    def test_price_rows_are_not_proof_of_a_separate_option(self):
        report = self.cli()["price"]
        self.assertIn("净加价", report["scope"])
        self.assertIn("后装", report["scope"])
        self.assertEqual(report["sha256"], self.check()["price"]["sha256"])
