"""Offline boundary and provenance checks for the cross-brand shortlist."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from screen_verified_trims import screen


def fixture(n=6, price=139_999, *, model="甲牌 A", trim="长续航", host="cars.example"):
    identity = dict(model=model, trim=trim, lookup_id="turn-1", trim_id="a1",
                    year_model=2026, region="全国", power="纯电")
    evidence = dict(identity, kind="current_official_body", url=f"https://{host}/config")
    return dict(identity, official_hosts=[host],
                price=dict(evidence, value=price, excerpt=f"官方指导价（元）{price:,}"),
                seats=dict(evidence, value=n, excerpt=f"乘员数（人）{n}"))


def with_options(*names):
    row = fixture(price=138_000)
    row["combination"] = list(names)
    row["required_options"] = [
        dict(row["price"], value=1000, excerpt="选装价 1,000 元",
             option=name, combination=list(names)) for name in names
    ]
    return row


class ScreenVerifiedTrimsTests(unittest.TestCase):
    def check_bucket(self, row, bucket, *, budget=140_000):
        original = deepcopy(row)
        result = screen([row], budget, seats=6)
        self.assertEqual([k for k, v in result.items() if v], [bucket])
        self.assertEqual(row, original)
        item, = result[bucket]
        if bucket != "eligible":
            self.assertTrue(item["reasons"])
        if bucket == "pending":
            self.assertNotIn("budget_remaining", item)
        return item

    def test_headcount_layout_and_explicit_alternatives(self):
        rows = [fixture(), fixture(7, model="乙牌 B", host="model-b.example"),
                fixture(9, model="丙牌 C", host="model-c.example"),
                fixture(5, model="丁牌 D", host="model-d.example")]
        for mode, expected in ((dict(min_seats=6), [6, 7, 9]),
                               (dict(seats=6), [6]),
                               (dict(allowed_seats=[7, 6]), [6, 7])):
            with self.subTest(mode=mode):
                result = screen(rows, 140_000, **mode)
                self.assertEqual([r["seats"]["value"] for r in result["eligible"]], expected)
                self.assertEqual(len(result["excluded"]), 4 - len(expected))
        self.assertEqual(screen(rows, 140_000, 6), screen(rows, 140_000, seats=6))

    def test_never_guess_seat_intent(self):
        for kwargs in ({}, dict(seats=6, min_seats=6), dict(seats=6, allowed_seats=[6]),
                       dict(min_seats=6, allowed_seats=[6]), dict(seats=True), dict(seats=0),
                       dict(min_seats=-2), dict(allowed_seats=[]), dict(allowed_seats="67"),
                       dict(allowed_seats=[6, 6]), dict(allowed_seats=[True, 7])):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                screen([], 140_000, **kwargs)
        for value in (0, -1, True, 14.0):
            with self.assertRaises(ValueError):
                screen([], value, min_seats=6)

    def test_one_yuan_either_side_of_budget(self):
        for delta in (-1, 0, 1):
            row = fixture(price=140_000 + delta)
            item = self.check_bucket(row, "eligible" if delta <= 0 else "excluded")
            self.assertEqual(item["budget_remaining"], -delta)
            self.assertEqual(item["price_label"], "官方指导价")

    def test_same_model_and_column_required_even_if_values_look_valid(self):
        for where in ("price", "seats"):
            for field, other in (("model", "乙牌 A"), ("trim", "舒享"), ("trim_id", "a2"),
                                 ("year_model", 2027), ("power", "插混"), ("region", "上海"),
                                 ("lookup_id", "turn-2")):
                with self.subTest(where=where, field=field):
                    row = fixture()
                    row[where][field] = other
                    self.check_bucket(row, "pending")
                    del row[where][field]
                    self.check_bucket(row, "pending")

    def test_same_name_different_column_or_brand_cannot_join_without_trim_id(self):
        row = with_options("舒适包")
        for obj in (row, row["seats"], row["price"], *row["required_options"]):
            del obj["trim_id"]
            obj.update(brand="甲牌", column=7)
        self.check_bucket(row, "eligible")
        for source in (row, row["price"], row["seats"], *row["required_options"]):
            for field, wrong in (("column", 6), ("column", "7"), ("brand", "乙牌")):
                expected = source[field]
                source[field] = wrong
                self.check_bucket(row, "pending")
                del source[field]
                self.check_bucket(row, "pending")
                source[field] = expected

    def test_https_and_a_self_reported_label_are_not_sufficient(self):
        for field in ("model", "trim", "lookup_id", "official_hosts"):
            row = fixture()
            del row[field]
            self.check_bucket(row, "pending")
        for url in ("https://market.example/", "https://cars.example.fake.test",
                    "https://user@cars.example", "https://cars.example@fake.test",
                    "https://cars.example:8080/", "https://[", "http://cars.example", None):
            row = fixture()
            row["price"]["url"] = url
            self.check_bucket(row, "pending")
        row = fixture()
        row["seats"]["url"] = "https://config.example/detail"
        row["official_hosts"].append("config.example")
        self.check_bucket(row, "eligible")
        for state in ("unverified", "conflict", "expired"):
            row["seats"]["status"] = state
            self.check_bucket(row, "pending")

    def test_starting_price_or_range_cannot_qualify_a_trim(self):
        for excerpt in ("指导价9.98万元（起）", "指导价9.98万元 (起售)",
                        "指导价9.98万元至￥129800", "指导价9.98万元— ¥ 12万",
                        "指导价9.98万 ~ 12万", "指导价9.98万 至 13万", "指导价9.98万起",
                        "畅享版指导价9.98万", "指导价（元）9.98万", "选装价99,800元"):
            with self.subTest(excerpt=excerpt):
                row = fixture(price=99_800)
                row["price"]["excerpt"] = excerpt
                self.check_bucket(row, "pending")
        row = fixture(price=99_800)
        row["price"]["excerpt"] = "上市指导价（元）99,800"
        self.check_bucket(row, "eligible")
        row["price"]["excerpt"] = "官方订单列价 99,800 元起"
        self.check_bucket(row, "pending", budget=99_800)
        item = self.check_bucket(row, "excluded", budget=99_799)
        self.assertEqual(item["minimum_budget_overage"], 1)
        self.assertNotIn("budget_remaining", item)

    def test_single_unambiguous_capacity(self):
        for excerpt in ("座位数6+2", "核定载客人数6人＋1", "座位数（6/7座）6",
                        "乘员数（人）6，7", "座位数6或7", "车身结构 5门6座（可选7座）",
                        "6座或7座", "座位数6+1座", "车身结构5门6座/7座"):
            with self.subTest(excerpt=excerpt):
                row = fixture()
                row["seats"]["excerpt"] = excerpt
                self.check_bucket(row, "pending")
        for excerpt in ("核定载人数 6 人", "座位数\n(个)\n6", "车身结构 5门6座MPV"):
            row = fixture()
            row["seats"]["excerpt"] = excerpt
            self.check_bucket(row, "eligible")

    def test_unknowns_never_override_an_independent_hard_failure(self):
        row = fixture(n=5)
        row["price"]["trim"] = "其他版"
        self.check_bucket(row, "excluded")
        row = fixture(price=140_001)
        row["seats"]["kind"] = "history"
        row["required_options"] = []
        self.check_bucket(row, "excluded")
        # A disqualifying value for another column cannot exclude this version either.
        row["price"]["trim"] = "其他版"
        self.check_bucket(row, "pending")

    def test_two_prices_alone_do_not_establish_combination_eligibility(self):
        row = with_options("舒适包", "加热")
        row["required_options"][0]["combination"].reverse()
        for delta in (-1, 0, 1):
            item = self.check_bucket(row, "eligible" if delta >= 0 else "excluded", budget=140_000 + delta)
            self.assertEqual(item["configured_price"], 140_000)
            self.assertEqual(item["budget_remaining"], delta)
        for field, wrong in (("combination", ["加热"]), ("combination", ["加热", "轮毂"]),
                             ("option", "舒适包"), ("trim", "其他版"), ("lookup_id", "turn-0"),
                             ("kind", "history"), ("excerpt", "组合选装价 1000元")):
            broken = deepcopy(row)
            broken["required_options"][1][field] = wrong
            self.check_bucket(broken, "pending")
        del row["combination"]
        self.check_bucket(row, "pending")

    def test_parameter_table_price_plus_layout_option(self):
        row = fixture(price=136_000)
        row["price"]["excerpt"] = "参数表价格（万元）13.60"
        row["required_options"] = [dict(row["price"], option="六座布局", value=4000, excerpt="选装价4000元")]
        item = self.check_bucket(row, "eligible")
        self.assertEqual(item["price_label"], "参数表价格")
        self.assertEqual(item["configured_price"], 140_000)
        self.assertEqual(self.check_bucket(row, "excluded", budget=139_999)["budget_remaining"], -1)
        row["seats"]["excerpt"] = "乘员数（人）6/7"
        self.check_bucket(row, "pending")

    def test_no_stale_computed_price_or_unknown_option_discount(self):
        row = with_options("舒适包")
        row["required_options"][0].update(value=0, excerpt="组合选装价0元")
        candidate = self.check_bucket(row, "eligible")
        self.assertEqual(candidate["configured_price"], 138_000)
        candidate["required_options"] = []
        self.assertNotIn("configured_price", self.check_bucket(candidate, "pending"))
        candidate["price"] = None
        self.assertNotIn("price_label", self.check_bucket(candidate, "pending"))


if __name__ == "__main__":
    unittest.main()
