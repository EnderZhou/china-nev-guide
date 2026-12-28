"""Offline regressions for BYD directory identity, order evidence and coverage."""

from html import escape
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import byd_catalog as catalog
from byd_order import BASE, evidence


def product(code, name, channel):
    return dict(goodsId=code, type="product", title=name,
                linkMob=f"/cn/{channel}-home/models/demo/model-{code}",
                btns=[dict(btnType="order-now", btnText="立即订购",
                           btnLink="/cn/order-optional?goods_id=" + code)])


def directory(first, second):
    def section(card):
        return dict(navs=[dict(carModelData=dict(bigList=[card], minCardList=[], sellList=[]))])

    return dict(tabType="base", logoLink="/cn",
                navs=[dict(type="car-model", title=t) for t in ("王朝", "海洋")],
                dynastyCar=section(first), oceanCar=section(second))


def markup(data):
    body = escape(json.dumps(data, ensure_ascii=False), quote=True)
    return f'<div data-json="{body}"></div>'


def order(code, name):
    def field(value, method="getFinanceGoodsAttrListByPid"):
        return evidence(dict(source=f"{BASE}{method}?goodsId={code}",
                             checked_at="2026-12-01T07:00:00+08:00"), value)

    return dict(
        model=field(dict(goodsId=code, name=name), "getGoodsInfoById"),
        price=field([dict(attrId="12", name="舒享", yuan=61000, starting_price=True),
                     dict(attrId="15", name="豪华", yuan=75000, starting_price=False)]),
        stock=field([dict(attrId="15", name="豪华", no_stock=1),
                     dict(attrId="12", name="舒享", no_stock=0)]))


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.first = product("42", "示例二代", "dynasty")
        self.second = product("420", "示例纯电", "ocean")
        self.data = directory(self.first, self.second)
        http = patch.object(catalog, "urlopen", side_effect=self.page)
        lookup = patch.object(catalog, "check_order", side_effect=order)
        alternate = patch.object(catalog, "check_catalog_order", autospec=True,
                                 side_effect=lambda code, name, **kw: order(code, name))
        self.http, self.lookup = http.start(), lookup.start()
        self.alternate = alternate.start()
        self.addCleanup(http.stop)
        self.addCleanup(lookup.stop)
        self.addCleanup(alternate.stop)

    def page(self, request, timeout):
        self.assertEqual(request.full_url, catalog.HOME)
        response = BytesIO(markup(self.data).encode("utf-8"))
        response.geturl = lambda: request.full_url
        return response

    def test_ambiguous_or_incomplete_directory_never_means_zero_models(self):
        missing = dict(self.data)
        del missing["oceanCar"]
        duplicate = directory(self.first, dict(self.second, goodsId="42"))
        for data in (missing, dict(self.data, dynastyCar={"navs": []}), duplicate,
                     dict(self.data, navs=self.data["navs"][:1])):
            with self.subTest(keys=list(data)):
                self.data = data
                report = catalog.audit_catalog({}, {}, [], set())
                self.assertEqual(report["status"], "unverified")
                self.assertNotIn("products", report)
                self.assertNotIn("summary", report)
        self.lookup.assert_not_called()
        complete = markup(directory(self.first, self.second))
        with self.assertRaises(ValueError):
            catalog.parse_catalog(complete + complete)

    def trial_page(self):
        self.first["btns"].append(dict(btnType="test-drive", btnLink="/cn/test-driver?car_name=示例二代EV"))
        self.detail = ('<title>示例二代EV</title><a href="/cn/order-optional?goods_id=42">订购</a>'
                       '<a href="/cn/parameter-comparison?goodsId=42">参数</a>')

        def fetch(request, timeout):
            if request.full_url == catalog.HOME:
                return self.page(request, timeout)
            response = BytesIO(self.detail.encode("utf8"))
            response.geturl = lambda: request.full_url
            return response
        self.http.side_effect = fetch

    def test_title_difference_requires_both_links_on_same_model_page(self):
        self.trial_page()
        detail = self.detail
        for html in (detail, detail.replace("goodsId=42", "goodsId=420"),
                     detail.replace("goods_id=42", "goods_id=420"), detail.replace("EV", "DM-i"),
                     detail + '<a href="/cn/order-optional?goods_id=420">其他车型</a>'):
            with self.subTest(html=html):
                self.detail = html
                report = catalog.audit_catalog({}, {}, [], set())
                card = report["products"]["42"]
                self.assertEqual("detail_check" in card, html == detail)
                self.assertEqual(card["model"], "示例二代EV" if html == detail else "示例二代")
                self.assertEqual(card["sale_status"], "待核")
        # A stale title must not certify a passed case for a different name.
        self.detail = detail
        report = catalog.audit_catalog({"42": "示例二代"}, {"42": order("42", "示例二代")},
                                       [{"id": "x", "depends": ["42.model"]}],
                                       {("x", "expert"), ("x", "skill")})
        self.assertNotIn("trims", report["products"]["42"])
        self.assertEqual(report["summary"]["products_with_passed_case"], 0)
        self.assertEqual(self.alternate.call_count, 1)

    def test_confirmed_catalog_alias_preserves_original_name_and_cannot_certify_a_case(self):
        self.trial_page()
        alias = dict(title="示例二代", trial_name="示例二代EV", detail_path=self.first["linkMob"])
        response = order("42", alias["title"])
        response["model"]["alias_check"] = alias
        self.alternate.side_effect = None
        self.alternate.return_value = response
        cases = [dict(id="x", depends=["42.model"])]
        passed = {("x", "expert"), ("x", "skill")}
        report = catalog.audit_catalog({}, {}, cases, passed)
        card = report["products"]["42"]
        self.alternate.assert_called_once_with("42", alias["trial_name"], title=alias["title"],
                                               detail_link=catalog.ORIGIN + alias["detail_path"])
        self.lookup.assert_called_once_with("420", "示例纯电")
        self.assertEqual(card["model"], alias["title"])
        self.assertEqual(card["alias_check"], alias)
        self.assertEqual(card["evidence"]["model"]["sha256"], response["model"]["sha256"])
        self.assertEqual([t["yuan"] for t in card["trims"]], [61000, 75000])
        self.assertEqual(card["sale_status"], "待核")
        self.assertEqual(card["passed_both"], [])
        # Registered cases use only their own exact evidence; never retry an alias.
        report = catalog.audit_catalog({"42": alias["title"]}, {"42": response}, cases, passed)
        self.assertEqual(self.alternate.call_count, 1)
        self.assertNotIn("model", report["products"]["42"])
        self.assertEqual(report["summary"]["products_with_passed_case"], 0)

    def test_catalog_alias_requires_exact_labels_and_linked_detail(self):
        self.trial_page()
        alias = dict(title="示例二代", trial_name="示例二代EV", detail_path=self.first["linkMob"])
        response = order("42", alias["title"])
        self.alternate.side_effect = None
        self.alternate.return_value = response
        for wrong in (None, {}, dict(alias, title="示例一代"), dict(alias, trial_name="示例二代DM-i"),
                      dict(alias, detail_path=self.second["linkMob"])):
            with self.subTest(wrong=wrong):
                response["model"]["alias_check"] = wrong
                card = catalog.audit_catalog({}, {}, [], set())["products"]["42"]
                self.assertNotIn("model", card)
                self.assertNotIn("trims", card)
        response["model"]["alias_check"] = alias
        self.alternate.reset_mock()
        self.first["btns"][-1]["btnLink"] += "&car_name="
        card = catalog.audit_catalog({}, {}, [], set())["products"]["42"]
        self.alternate.assert_not_called()
        self.assertNotIn("trial_name", card)
        self.assertEqual(catalog.verified_rows("42", card, response, allow_alias=True), {})

    def test_each_order_button_must_match_its_own_product_and_be_unique(self):
        button = self.first["btns"][0]
        for buttons in ([], self.second["btns"], [button, button],
                        [dict(button, btnText="立即预约")],
                        [dict(button, btnLink=button["btnLink"] + "&goods_id=420")]):
            with self.subTest(buttons=buttons):
                self.first["btns"] = buttons
                cards = catalog.parse_catalog(markup(self.data))
                self.assertIsNone(cards["42"]["order_link"])
                self.assertEqual(cards["420"]["order_link"], catalog.ORIGIN + "/cn/order-optional?goods_id=420")
        self.first["linkMob"] = self.second["linkMob"]
        with self.assertRaises(ValueError):
            catalog.parse_catalog(markup(self.data))

    def test_generation_or_product_mismatch_invalidates_all_trim_data(self):
        for row in (order("42", "示例一代"), order("420", "示例二代")):
            self.assertEqual(catalog.verified_rows("42", self.first, row), {})
        row = order("42", "示例二代")
        row["model"]["sha256"] = "0" * 64
        self.assertEqual(catalog.verified_rows("42", self.first, row), {})

    def test_reversed_stock_order_is_joined_on_trim_identity(self):
        row = catalog.verified_rows("42", self.first, order("42", "示例二代"))
        self.assertEqual(row["trims"], [
            dict(attr_id="12", name="舒享", yuan=61000, starting_price=True, no_stock=0),
            dict(attr_id="15", name="豪华", yuan=75000, starting_price=False, no_stock=1)])

    def test_matching_trim_ids_do_not_make_another_product_a_valid_source(self):
        for key in ("model", "price", "stock"):
            with self.subTest(key=key):
                row = order("42", "示例二代")
                row[key]["source"] = order("420", "示例纯电")[key]["source"]
                result = catalog.verified_rows("42", self.first, row)
                if key == "model":
                    self.assertEqual(result, {})
                    continue
                self.assertEqual(result["model"], "示例二代")
                self.assertNotIn(key, result["evidence"])
                if key == "price":
                    self.assertNotIn("trims", result)
                else:
                    self.assertEqual([v["no_stock"] for v in result["trims"]], [None, None])

    def test_stock_mismatch_does_not_remove_independent_prices(self):
        for attr, name in (("12", "豪华"), ("15", "舒享"), ("12", "舒享"), ("18", "豪华")):
            with self.subTest(attr=attr, name=name):
                row = order("42", "示例二代")
                field = row["stock"]
                field["value"][0].update(attrId=attr, name=name)
                field["sha256"] = catalog.digest(field["value"])
                result = catalog.verified_rows("42", self.first, row)
                self.assertEqual([v["yuan"] for v in result["trims"]], [61000, 75000])
                self.assertTrue(all(v["no_stock"] is None for v in result["trims"]))
                self.assertNotIn("stock", result["evidence"])

    def test_empty_partial_or_duplicate_stock_feed_cannot_supply_a_flag(self):
        for indexes in ((), (0,), (0, 1, 0)):
            with self.subTest(indexes=indexes):
                row = order("42", "示例二代")
                field = row["stock"]
                field["value"] = [field["value"][i] for i in indexes]
                field["sha256"] = catalog.digest(field["value"])
                result = catalog.verified_rows("42", self.first, row)
                self.assertEqual([v["no_stock"] for v in result["trims"]], [None, None])
                self.assertNotIn("stock", result["evidence"])

    def test_one_unavailable_product_does_not_cancel_the_other(self):
        def read(code, name):
            if code == "42":
                raise TimeoutError
            return order(code, name)

        self.lookup.side_effect = read
        report = catalog.audit_catalog({}, {}, [], set())
        self.assertEqual(report["status"], "ok")
        self.assertEqual(self.lookup.call_count, 2)
        self.assertNotIn("trims", report["products"]["42"])
        self.assertEqual(report["products"]["420"]["sale_status"], "待核")
        counts = report["summary"]
        self.assertEqual(counts["channels"], {"王朝": 1, "海洋": 1})
        self.assertEqual([counts[k] for k in ("directory_products", "order_links", "verified_models",
                                              "priced_products", "priced_trims", "starting_prices",
                                              "stock_flags", "shortage_signals")], [2, 2, 1, 1, 2, 1, 2, 1])

    def test_reuse_includes_failed_lookups_and_lasts_for_one_round(self):
        registered = {"42": "示例二代", "99": "其他车"}
        for orders in ({"42": order("42", "示例二代")}, {}):
            report = catalog.audit_catalog(registered, orders, [], set())
            self.assertEqual(report["registered_not_in_directory"], ["99"])
            self.assertEqual("trims" in report["products"]["42"], "42" in orders)
        self.assertEqual(self.lookup.call_args_list, [call("420", "示例纯电")] * 2)
        self.assertEqual(self.http.call_count, 2)

    def test_dual_entry_passes_must_belong_to_the_same_exact_case(self):
        cases = [dict(id="a", depends=["42.model"]), dict(id="b", depends=["42.model"]),
                 dict(id="c", depends=["420.model"]), dict(id="d", depends=["42.price"])]
        passed = {("a", "skill"), ("b", "expert"), ("c", "expert"), ("c", "skill"),
                  ("d", "skill"), ("d", "expert")}
        report = catalog.audit_catalog({}, {}, cases, passed)
        self.assertEqual(report["products"]["42"]["cases"], ["a", "b"])
        self.assertEqual(report["products"]["42"]["passed_both"], [])
        self.assertEqual(report["products"]["420"]["passed_both"], ["c"])
        self.assertEqual(report["summary"]["products_with_cases"], 2)
        self.assertEqual(report["summary"]["products_with_passed_case"], 1)


if __name__ == "__main__":
    unittest.main()
