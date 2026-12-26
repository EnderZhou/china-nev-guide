"""Synthetic changes to individual manufacturer tables, never live pricing."""
import json
import unittest

from test_market_seats import check, hua, jet, m


class ExtraSeatTermsTests(unittest.TestCase):
    def jetour_case(self, *, field=None, value=None, note=""):
        pages = jet()
        title, other = m.L7
        url = m.CONFIG + m.L7[title][0]
        data = json.loads(pages[url])
        model = data["data"][1]  # Seven seats. Listed price exactly matches the budget.
        model["remark"] += note
        if field:
            cells = model["config"][-1]["children"]
            cells.append(dict(cells[0], name=field, value=value))
        pages[url] = json.dumps(data)
        result = check(pages, seats=7, series="l7")
        self.assertIn(other, result["verified"])
        return result

    def test_explicit_set_and_capacity_diverge_with_larger_vehicles(self):
        from screen_verified_trims import seat_predicate
        from test_wuling_passenger import check as coach, sample
        for minimum, expected in [(True, [6, 7, 8, 9]), (False, [6, 7])]:
            args = dict(min_seats=6) if minimum else dict(allowed_seats=[6, 7])
            accepts = seat_predicate(None, args.get("min_seats"), args.get("allowed_seats"))
            rows = [[f"版{n}", n, 100000, 0, "入围" if accepts(n) else "座位不符"] for n in range(5, 10)]
            result = m.decision(rows, 100000, accepts)
            self.assertEqual([rows[n - 1][1] for n in result["eligible_columns"]], expected)
            report = coach(sample(), **args)
            self.assertIn("至少6座" if minimum else "仅接受6座、7座", report["seat_scope"])
            for model in report["models"].values():
                self.assertEqual([x["seats"] for x in model["eligible"]], [6, 9] if minimum else [6])

    def test_conflicting_layout_in_a_different_section(self):
        for field, value in (("座椅布局", "2+3"), ("座位排列", "●２＋２＋２"),
                             ("核定载客人数（人）", "5"), ("2+3 五座", "●")):
            with self.subTest(field=field):
                self.assertEqual(self.jetour_case(field=field, value=value)["status"], "partial")

    def test_seven_seat_price_requires_extra_purchase(self):
        for note in ("选七座需增购 2000 元座椅包", "七座须另行购买舒适包", "七座必须选装座椅包",
                     "五座可选天窗，七座需额外支付２，０００元", "七座差价2000元"):
            with self.subTest(note=note):
                result = self.jetour_case(note="；" + note)
                self.assertEqual(result["status"], "partial")
                self.assertNotIn(next(iter(m.L7)), result["verified"])

    def test_required_fee_can_be_in_a_cell(self):
        for field, value in (("配置说明", "选七座需增购2000元座椅包"), ("七座差价（元）", "2000")):
            with self.subTest(field=field):
                self.assertEqual(self.jetour_case(field=field, value=value)["status"], "partial")

    def test_matching_layout_and_optional_equipment_preserve_default(self):
        note = "；全系可选装车漆，选装价3000元；电七座旗舰版可选舒享选装包（含座椅加热），选装价11000元"
        for field, value in (("座椅布局", "●2＋2＋3"), ("可选座位布局", "2+3"),
                             ("2+3 五座", "○"), ("座位排列", "2+3（选装）")):
            with self.subTest(field=field):
                result = self.jetour_case(field=field, value=value, note=note)
                self.assertEqual(result["verified"][next(iter(m.L7))]["eligible_count"], 1)

    def test_huajing_same_fee_in_html_and_directory_still_needs_review(self):
        pages = hua()
        old = "● — 装备"
        new = old + "；选六座需增购座椅包"
        pages[m.DETAIL] = pages[m.DETAIL].replace(old, new)
        pages[m.DIRECTORY] = pages[m.DIRECTORY].replace(json.dumps(old), json.dumps(new))
        self.assertIn(m.HUA, check(pages, 130001, seats=6, series="huajing")["pending"])
