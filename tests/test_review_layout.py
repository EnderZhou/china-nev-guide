"""Synthetic layouts and trim identities. No network requests in these tests."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import family_seats as family
import review_layout as audit
from test_family_seats import jac_pages, table

SECOND = "第二排2/3个座"
THIRD = "第三排2个座"
MARK = "●（5座无）"


def sample(change=None, jac_rows=None):
    pages = jac_pages()
    state = [None, {"path": 2}, family.CATALOG[len(family.BASE):]]

    def ref(value):
        state.append(value)
        return len(state) - 1

    def page(title, data, body=""):
        return (f"<title>{title} - 上汽通用五菱SGMW官网</title>{body}"
                f'<script id="__NUXT_DATA__">{json.dumps(data)}</script>')

    grids = {
        329: [["车型配置", "1.5T 测试", "插混 甲", "纯电 甲"],
              ["车身结构", *(["5门7座MPV"] * 3)], ["上市指导价", "8万元", "9万元", "10万元"],
              ["座椅布局", "2-2-3", "2-3-2", "2-2-3"]],
        265: [["车型", "纯电版 丙", "纯电版 乙"], ["官方指导价（元）", "90000", "99999"],
              ["乘员数（人）", "5，6", "7"], ["动力形式", "纯电动", "纯电动"],
              ["第二排座椅", "二联体，可折叠", "2独立，带内侧扶手"], ["第三排座椅", "二联体", "三连体，可折叠"]]
    }
    for key, rows in grids.items():
        url, title = family.URLS[key], family.SGMW[key]
        catalogue = [r.copy() for r in rows]
        if change:
            change(key, rows, catalogue)
        details = json.dumps([dict(value=[dict(name=r[0], value=r[1:]) for r in catalogue])])
        index = ref(key)
        ref(dict(id=index, marketNaming=ref(title), isOnSale=ref(1), enableStatus=ref(1), isDelete=ref(0),
                 vehicleConfigDetails=ref(dict(vehicleId=index, configDetails=ref(details)))))
        pages[url] = page(title, [None, {"path": 2}, url[len(family.BASE):]], table(rows, ' class="config-table"'))
    pages[family.CATALOG] = page("五菱银标", state)
    if jac_rows is None:
        jac_rows = [[SECOND] + [MARK] * 5, [THIRD] + [MARK] * 5]
    pages[family.JAC] = pages[family.JAC].replace("配置图例", audit.JAC_LEGEND).replace(
        "<tr><td>注：", table(jac_rows)[7:-8] + "<tr><td>注：")
    return pages


def check(pages):
    with patch.object(family, "fetch", side_effect=lambda url: (pages.get(url, ""), None if url in pages else "待核")) as fetch:
        report = audit.review()
    return report, Counter(call.args[0] for call in fetch.call_args_list)


class LayoutReviewTests(unittest.TestCase):
    def test_vacancy_example_keeps_unknown_front_rows_combined(self):
        cars = check(sample())[0]["models"]
        for row in cars["江淮X8 E家"]["rows"]:
            self.assertIsNone(row["layout"])
            self.assertEqual(row["third_row_max_for_six"], 2)
            self.assertEqual(row["front_vacancy_example_for_six"], {"first_two": 4, "third": 2})
        van, = cars["五菱宏光纯电版"]["rows"]
        self.assertEqual(van["third_row_max_for_six"], 3)
        self.assertEqual(van["front_vacancy_example_for_six"], {"first_two": 3, "third": 3})

    def test_bounds_match_all_capacity_assignments_with_driver(self):
        for total in range(3, 11):
            for front in range(2, total):
                for people in range(1, total + 1):
                    with self.subTest(total=total, front=front, people=people):
                        placements = [(a, b) for a in range(1, front + 1)
                                      for b in range(total - front + 1) if a + b == people]
                        low, high, example = audit.third_row_bounds(total, front, people)
                        self.assertEqual(list(range(low, high + 1)), sorted(b for _, b in placements))
                        self.assertEqual(example is not None, any(a < front for a, _ in placements))
                        if example:
                            self.assertLess(example["first_two"], front)
                            self.assertIn((example["first_two"], example["third"]), placements)

    def test_invalid_or_missing_capacity_has_no_vacancy_claim(self):
        for invalid in ((7, 0, 6), (7, 7, 6), (7, 4, 8), (7, 4, 0), (7, 3.5, 6), (7, 4, True)):
            with self.assertRaises(ValueError):
                audit.third_row_bounds(*invalid)
        def change(key, grid, catalogue):
            if key == 329:
                for rows in (grid, catalogue):
                    rows[-1][-1] = "2-2-2"

        row = check(sample(change))[0]["models"]["星光730"]["rows"][-1]
        self.assertEqual(row["status"], "unverified")
        self.assertNotIn("third_row_max_for_six", row)
        self.assertNotIn("front_vacancy_example_for_six", row)

    def test_same_column_and_no_assumed_row_split(self):
        pages = sample()
        report, calls = check(pages)
        self.assertEqual(calls, Counter(pages.keys()))
        self.assertEqual(report["status"], "ok")
        self.assertIsNotNone(datetime.fromisoformat(report["checked_at"]).tzinfo)
        cars = report["models"]
        self.assertEqual(cars["星光730"]["source"], family.URLS[329])
        self.assertEqual([(r["trim"], r["column"], r["first_two_seats"]) for r in cars["星光730"]["rows"]],
                         [("插混 甲", 2, 5), ("纯电 甲", 3, 4)])
        van, = cars["五菱宏光纯电版"]["rows"]
        self.assertEqual((van["trim"], van["seats"], van["layout"]), ("纯电版 乙", 7, [2, 2, 3]))
        self.assertFalse(van["six_in_first_two"])
        self.assertEqual(van["third_row_min_for_six"], 2)
        jac = cars["江淮X8 E家"]
        self.assertEqual(jac["directory"], family.JAC_MODELS)
        self.assertEqual(len(jac["rows"]), 4)
        for row in jac["rows"]:
            self.assertIsNone(row["layout"])
            self.assertEqual(row["cells"][THIRD], MARK)
            self.assertEqual((row["first_two_seats"], row["third_row_min_for_six"]), (5, 1))

    def test_counts_follow_changed_cells_not_model_names(self):
        def change(key, grid, catalogue):
            for rows in (grid, catalogue):
                if key == 329:
                    rows[-1][1:] = ["2-2-3", "3-3-1", "2-3-2"]
                else:
                    rows[-1][2] = "二联体，可折叠"
        cars = check(sample(change))[0]["models"]
        first, _ = cars["星光730"]["rows"]
        self.assertTrue(first["six_in_first_two"])
        self.assertEqual(first["third_row_min_for_six"], 0)
        self.assertEqual(cars["五菱宏光纯电版"]["rows"][0]["first_two_seats"], 5)

    def test_swapped_cells_disagreeing_with_directory_do_not_leak(self):
        for key in (329, 265):
            def change(car, grid, catalogue):
                if car == key:
                    grid[-1][-2:] = reversed(grid[-1][-2:])
            cars = check(sample(change))[0]["models"]
            self.assertEqual(cars[family.SGMW[key]]["status"], "unverified")
            self.assertEqual(cars["江淮X8 E家"]["status"], "ok")

    def test_capacity_conflict_or_optional_layout_holds_only_affected_column(self):
        def change(key, grid, catalogue):
            for rows in (grid, catalogue):
                rows[-1][-1] = "2-2-2" if key == 329 else "三连体（可选）"
        cars = check(sample(change))[0]["models"]
        self.assertEqual(cars["星光730"]["rows"][0]["status"], "ok")
        for key in (329, 265):
            row = cars[family.SGMW[key]]["rows"][-1]
            self.assertEqual(row["status"], "unverified")
            self.assertNotIn("six_in_first_two", row)

    def test_added_row_count_fields_cannot_be_ignored(self):
        for label in ("第三排座椅数（个）", "第三排乘员数（人）", "第３排乘员人数", "第三排座位数"):
            with self.subTest(label=label):
                def change(key, grid, catalogue):
                    for rows in (grid, catalogue):
                        rows.append([label] + ["1"] * (len(rows[0]) - 1))

                jac = [[SECOND] + [MARK] * 5, [THIRD] + [MARK] * 5, [label] + ["1"] * 5]
                for model in check(sample(change, jac))[0]["models"].values():
                    self.assertEqual(model["status"], "unverified")
                    self.assertFalse(model["rows"])

    def test_accessory_and_agreeing_capacity_do_not_hide_layout(self):
        def change(key, grid, catalogue):
            for rows in (grid, catalogue):
                if key == 329:
                    rows.append(["座位数（个）", "7", "7", "7"])
                rows.append(["第三排座椅加热"] + ["—"] * (len(rows[0]) - 1))

        self.assertEqual(check(sample(change))[0]["status"], "ok")

    def test_missing_or_duplicate_row_and_duplicate_header(self):
        for mutate in (lambda r: r.pop(), lambda r: r[-1].pop(), lambda r: r.append(r[-1].copy()),
                       lambda r: r[0].__setitem__(-1, r[0][-2]), lambda r: r.append(["座位布局", "2-3-2", "2-2-3"])):
            def change(key, grid, catalogue):
                for rows in (grid, catalogue):
                    mutate(rows)
            cars = check(sample(change))[0]["models"]
            for key in (329, 265):
                self.assertEqual(cars[family.SGMW[key]]["status"], "unverified")

    def test_jac_optional_mark_is_bound_to_header_not_reversed_directory(self):
        pages = sample(jac_rows=[[SECOND] + [MARK] * 5, [THIRD, "○", MARK, MARK, MARK, MARK]])
        jac = check(pages)[0]["models"]["江淮X8 E家"]
        self.assertEqual(jac["status"], "unverified")
        held, = [r for r in jac["rows"] if r["status"] != "ok"]
        self.assertEqual((held["column"], held["trim"]), (1, "家享版 7座"))
        self.assertNotIn("first_two_seats", held)

    def test_no_jac_inference_from_bad_legend_missing_column_or_merged_marks(self):
        html = sample()[family.JAC]
        for bad in (html.replace("标准配置", "可选配置"),
                    html.replace(f"<td>{MARK}</td>", "", 1),
                    html.replace(f"<td>{MARK}", f'<td colspan="2">{MARK}', 1),
                    html.replace(THIRD, "第三排座椅靠背可折叠"),
                    html.replace(THIRD, SECOND)):
            pages = sample()
            pages[family.JAC] = bad
            self.assertEqual(check(pages)[0]["models"]["江淮X8 E家"]["status"], "unverified")

    def test_unavailable_directory_does_not_block_other_brand(self):
        pages = sample()
        del pages[family.CATALOG]
        report, _ = check(pages)
        self.assertEqual(report["status"], "unverified")
        self.assertEqual(report["models"]["江淮X8 E家"]["status"], "ok")
        self.assertEqual(report["models"]["星光730"]["rows"], [])


if __name__ == "__main__":
    unittest.main()
