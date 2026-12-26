"""Exercise the cross-brand reader with synthetic HTML only."""

from collections import Counter
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import family_seats as family
import review_batch


def table(rows, attrs=""):
    cells = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in rows)
    return f"<table{attrs}>{cells}</table>"


def jac_pages():
    names = ["5/6/7座" + x + "版" for x in ("家享", "家兴", "家和", "家悦")]
    prices = ["10.05", "11.05", "12.05", "13.05"]
    header = table([["车型(5/6/7座）", "1.5T+DHT"], names + ["6/7座其他版"],
                    ["价格（万元）", *prices, "9.99"]])
    note = ("注：1、配置图例；2、对应配置可选6座/7座，表上价格为5座价格，"
            "6座/7座价格在5座基础上增加4000元；3、其他说明。")
    detail = "<title>江淮X8 E家 - 江淮汽车官网</title>江淮X8 E家产品参数配置表" + header + table([[note]])
    # Deliberately invert the directory to check matching by name instead of index.
    listed = [[n, p + "万元起"] for n, p in zip(names, prices)]
    directory = ('<title>全部车型 - 江淮汽车官网</title><div class="item"><h6>江淮X8 E家</h6>'
                 '<a href="/jhX8Ej/">详情</a>' + table([["配置", "售价"], *reversed(listed)]) + '</div>')
    return {family.JAC: detail, family.JAC_MODELS: directory}


def sgmw_pages(change=None):
    rows = {
        328: [["车型配置", "六座试验版"], ["上市指导价", "12.34万元"], ["车身结构", "5门6座SUV"],
              ["座位数（个）", "6"], ["能源类型", "插电式混合动力"]],
        329: [["车型配置", "1.5T 试验版", "纯电 试验版", "插混 试验版"],
              ["上市指导价", "8.88万元", "11.22万元", "10.11万元"], ["车身结构"] + ["5门7座MPV"] * 3],
        265: [["车型", "纯电版 甲", "纯电版 乙"], ["官方指导价（元）", "77777", "88888"],
              ["乘员数（人）", "5，6", "7"], ["动力形式", "纯电动", "纯电动"]],
    }
    pages = {}
    state = [None, {"path": 2}, family.CATALOG[len(family.BASE):]]

    def add(value):
        state.append(value)
        return len(state) - 1

    def page(name, data, body=""):
        return (f"<title>{name} - 上汽通用五菱SGMW官网</title>{body}"
                f'<script id="__NUXT_DATA__">{json.dumps(data)}</script>')

    for car, grid in rows.items():
        name = family.SGMW[car]
        url = family.URLS[car]
        catalogue = [r.copy() for r in grid]
        if change:
            change(car, grid, catalogue)
        details = json.dumps([dict(value=[dict(name=row[0], value=row[1:]) for row in catalogue])])
        ref = add(car)
        add(dict(id=ref, marketNaming=add(name), isOnSale=add(1), enableStatus=add(1), isDelete=add(0),
                 vehicleConfigDetails=add(dict(vehicleId=ref, configDetails=add(details)))))
        pages[url] = page(name, [None, {"path": 2}, url[len(family.BASE):]], table(grid, ' class="config-table"'))
    pages[family.CATALOG] = page("五菱银标", state)
    return pages


def read(pages):
    with patch.object(family, "fetch", side_effect=lambda url: (pages[url], None)):
        return family.check_family()


class FamilySeatsTests(unittest.TestCase):
    def test_multiple_layouts_and_powertrains_do_not_multiply_series(self):
        data = read({**jac_pages(), **sgmw_pages()})
        args = ["family_seats.py", "--budget", "124500", "--allowed-seats", "6", "7"]
        with patch.object(sys, "argv", args), patch.object(family, "check_family", return_value=data), \
                patch("sys.stdout", new_callable=StringIO) as output:
            self.assertEqual(family.main(), 0)
        report = json.loads(output.getvalue())
        # Two powertrains of the same model and 3 trims with two seat choices.
        split = report["eligible_series"]
        self.assertEqual(split["by_brand"], {
            "五菱": {"星光L": {"6": 1}, "星光730": {"7": 2}, "五菱宏光纯电版": {"7": 1}},
            "江淮": {"江淮X8 E家": {"6": 3, "7": 3}},
        })
        self.assertEqual((split["series_count"], split["combinations"], split["by_seats"]),
                         (4, 10, {"6": 4, "7": 6}))
        self.assertIn("4个车系", split["summary"])
        self.assertIn("10组", split["summary"])
        self.assertEqual(report["counts"], dict(models=4, eligible=10, pending=1,
                                                excluded=2, by_seats={"6": 4, "7": 6}))

    def test_series_groups_ignore_unverified_sources_and_empty_results(self):
        pages = {**jac_pages(), **sgmw_pages(), family.JAC: ""}
        data = read(pages)
        self.assertEqual(data["status"], "unverified")
        result = family.shortlist(data, 123400, seats=6)
        split = family.eligible_series(result["eligible"])
        self.assertEqual(split["by_brand"], {"五菱": {"星光L": {"6": 1}}})
        self.assertEqual(split["series_count"], 1)
        empty = family.eligible_series(family.shortlist(data, 123399, seats=6)["eligible"])
        self.assertEqual((empty["series_count"], empty["combinations"], empty["by_brand"],
                          empty["by_seats"]), (0, 0, {}, {}))

    def test_scope_limits_power_counts_to_this_screen_and_rechecks_prior_columns(self):
        data = read({**jac_pages(), **sgmw_pages()})
        args = ["family_seats.py", "--budget", "124500", "--seats", "6"]
        with patch.object(sys, "argv", args), patch.object(family, "check_family", return_value=data), \
                patch("sys.stdout", new_callable=StringIO) as output:
            self.assertEqual(family.main(), 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["counts"]["eligible"], 4)
        self.assertEqual(report["counts"]["pending"], 1)
        scope = report["scope"]
        for phrase in ("乘用车候选", "插混入围4组、待核0组", "纯电入围0组、待核1组",
                       "客车另列", "唯一", "指代不明", "重查", "wuling_passenger.py"):
            self.assertIn(phrase, scope)

    def test_jac_fee_once_per_layout_and_one_yuan_boundary(self):
        report = read({**jac_pages(), **sgmw_pages()})
        self.assertEqual(report["status"], "ok")
        trims = report["models"]["江淮X8 E家"]["trims"]
        self.assertEqual(len(trims), 8)
        result = family.shortlist(report, 104500, min_seats=6)
        jac = [r for r in result["eligible"] if r["model"] == "江淮X8 E家"]
        self.assertEqual({r["trim"] for r in jac}, {"家享版 6座", "家享版 7座"})
        for r in jac:
            self.assertEqual((r["base"], r["seat_fee"], r["total"], r["balance"]), (100500, 4000, 104500, 0))
        exact = family.shortlist(report, 104500, seats=6)
        self.assertEqual([r["trim"] for r in exact["eligible"]], ["家享版 6座"])
        below = family.shortlist(report, 104499, seats=6)
        self.assertFalse(below["eligible"])
        self.assertEqual([r["balance"] for r in below["excluded"] if r["trim"] == "家享版 6座"], [-1])

    def test_jac_missing_or_conflicting_evidence_keeps_other_brand(self):
        for key, old, new in [(family.JAC, "6座/7座价格", "仅7座价格"),
                              (family.JAC, "2、对应", "2、仅家享版对应"),
                              (family.JAC, "4000元；", "4000元；需另购选装包；"),
                              (family.JAC, "4000元", "另议"),
                              (family.JAC, "4000元", "0元"),
                              (family.JAC, "10.05", ""),
                              (family.JAC_MODELS, "10.05万元起", "10.06万元起")]:
            with self.subTest(change=new):
                pages = {**jac_pages(), **sgmw_pages()}
                pages[key] = pages[key].replace(old, new)
                report = read(pages)
                self.assertEqual(report["status"], "unverified")
                self.assertEqual(report["models"]["江淮X8 E家"]["status"], "unverified")
                result = family.shortlist(report, 150000, seats=6)
                self.assertEqual([r["model"] for r in result["eligible"]], ["星光L"])

    def test_later_layout_fee_holds_only_the_affected_layout_and_trim(self):
        for note, held in (("6座另收2000元", 4), ("家享版六座需搭配其他套装", 1),
                           ("六座价格在原基础上增加2000元", 4),
                           ("６ / ７ 座加价待定", 8)):
            pages = {**jac_pages(), **sgmw_pages()}
            pages[family.JAC] = pages[family.JAC].replace("其他说明", note)
            report = read(pages)
            result = family.shortlist(report, 150000, min_seats=6)
            pending = [r for r in result["pending"] if r["model"] == "江淮X8 E家"]
            self.assertEqual(len(pending), held)
            self.assertTrue(all("balance" not in r and "total" not in r for r in pending))
            self.assertEqual(sum(r["model"] == "江淮X8 E家" for r in result["eligible"]), 8 - held)
            self.assertTrue(any(r["model"] == "星光L" for r in result["eligible"]))
            boundary = family.shortlist(report, 104500, seats=6)
            self.assertFalse(boundary["eligible"])
            self.assertTrue(any(r["trim"] == "家享版 6座" for r in boundary["pending"]))
            self.assertEqual(review_batch.family_summary(report, "family.seats")["status"], "unverified")

    def assert_extra_fee_held_only_for_named_layout(self, pages):
        data = read(pages)
        result = family.shortlist(data, 104500, seats=6)
        report = dict(filters=dict(budget=104500, seats=6), sources=data["models"],
                      checked_at=data["checked_at"], **result)
        named = family.named_report(report, [["江淮X8 E家", "家享版"]])
        row, = named["rows"]
        self.assertEqual((row["trim"], row["bucket"]), ("家享版 6座", "pending"))
        self.assertFalse({"total", "balance", "option_limit"} & row.keys())
        self.assertEqual(named["counts"], {"eligible": 0, "pending": 1, "excluded": 0})
        broad = family.shortlist(data, 150000, min_seats=6)
        jac = {r["trim"]: r["total"] for r in broad["eligible"] if r["model"] == "江淮X8 E家"}
        self.assertEqual(len(jac), 7)
        self.assertEqual(jac["家享版 7座"], 104500)
        self.assertEqual(jac["家兴版 6座"], 114500)
        self.assertTrue(any(r["model"] == "星光L" for r in broad["eligible"]))

    def test_optional_accessory_does_not_cancel_required_layout_fee(self):
        pages = {**jac_pages(), **sgmw_pages()}
        pages[family.JAC] = pages[family.JAC].replace("其他说明", "家享版六座需另付2000元，可选装天窗")
        self.assert_extra_fee_held_only_for_named_layout(pages)

    def test_fee_after_optional_accessory_with_separate_or_shared_layout(self):
        for note in ("全车系可选装天窗，家享版六座须加价2000元", "全系可选装天窗，但家享版六座另付2,000元",
                     "家享版六座可选装天窗，另收座位费2000元", "家享版，六座，须加价2000元"):
            with self.subTest(note=note):
                pages = {**jac_pages(), **sgmw_pages()}
                pages[family.JAC] = pages[family.JAC].replace("其他说明", note)
                self.assert_extra_fee_held_only_for_named_layout(pages)

    def test_unit_in_charge_header_and_plain_value_belong_to_same_column(self):
        for label, value in (("6座额外费用（元）", "2000"), ("六座差额（元）", "2,000"),
                             ("６座差额/元", "+２，０００.００")):
            with self.subTest(label=label):
                pages = {**jac_pages(), **sgmw_pages()}
                row = table([[label, value, "无", "无", "无", "无"]])[7:-8]
                pages[family.JAC] = pages[family.JAC].replace("<tr><td>注：", row + "<tr><td>注：")
                self.assert_extra_fee_held_only_for_named_layout(pages)

    def test_layout_fee_in_equipment_grid_tracks_header_not_reversed_directory(self):
        pages = {**jac_pages(), **sgmw_pages()}
        row = table([["6座加价", "另收2000元", "无", "无", "无", "无"]])[7:-8]
        pages[family.JAC] = pages[family.JAC].replace("<tr><td>注：", row + "<tr><td>注：")
        self.assert_extra_fee_held_only_for_named_layout(pages)

    def test_unrelated_footnote_keeps_layout_fee(self):
        for note in ("全景天窗另收2000元", "6座和7座请以实车为准", "3座另收1000元",
                     "家享版六座可选装天窗，选装费用另计", "家享版六座可选配行李架，另付2,000元",
                     "6座可选装天窗，在原基础上增加2000元", "家享版六座可选装天窗，选装价2000元"):
            pages = {**jac_pages(), **sgmw_pages()}
            pages[family.JAC] = pages[family.JAC].replace("其他说明", note)
            result = family.shortlist(read(pages), 104500, min_seats=6)
            self.assertEqual({r["trim"] for r in result["eligible"] if r["model"] == "江淮X8 E家"},
                             {"家享版 6座", "家享版 7座"})

    def test_unaligned_charge_column_must_not_be_assigned_by_position(self):
        pages = {**jac_pages(), **sgmw_pages()}
        row = table([["7座费用另计", "无", "另付1200元"]])[7:-8]
        pages[family.JAC] = pages[family.JAC].replace("<tr><td>注：", row + "<tr><td>注：")
        result = family.shortlist(read(pages), 150000, min_seats=6)
        self.assertEqual({r["trim"] for r in result["pending"] if r["model"] == "江淮X8 E家"},
                         {k + "版 7座" for k in ("家享", "家兴", "家和", "家悦")})
        self.assertEqual(sum(r["model"] == "江淮X8 E家" for r in result["eligible"]), 4)

    def test_layout_claim_in_name_cannot_override_body_even_with_matching_state(self):
        for old, new in (("纯电 试验版", "纯电 6座试验版"), ("六座试验版", "六座试验版七座")):
            pages = {**jac_pages(), **sgmw_pages()}
            # Both the separate catalogue state and visible table now give this name.
            for url, raw in pages.items():
                before, after = old, new
                for _ in range(3):
                    raw = raw.replace(before, after)
                    before, after = (json.dumps(x)[1:-1] for x in (before, after))
                pages[url] = raw
            report = read(pages)
            model = "星光730" if old.startswith("纯电") else "星光L"
            self.assertEqual(report["models"][model]["status"], "unverified")
            self.assertEqual(report["models"]["江淮X8 E家"]["status"], "ok")

    def test_new_capacity_fields_cannot_conflict_with_body_or_appear_on_only_one_page(self):
        for label, value, side in (("座位数（个）", "5", "both"), ("乘员数（人）", "5/7", "both"),
                                   ("座椅数/个", "待核", "both"), ("核定载客人数", "7", "detail"),
                                   ("乘员数（人）", "7", "catalogue")):
            with self.subTest(label=label, value=value, side=side):
                def change(car, grid, catalogue):
                    if car == 329:
                        field = [label, "7", value, "7"]
                        if side != "catalogue":
                            grid.append(field)
                        if side != "detail":
                            catalogue.append(field)

                data = read({**jac_pages(), **sgmw_pages(change)})
                self.assertEqual(data["models"]["星光730"]["status"], "unverified")
                result = family.shortlist(data, 150000, seats=7)
                self.assertFalse(any(r["model"] == "星光730" for r in result["eligible"]))
                self.assertTrue(any(r["model"] == "江淮X8 E家" for r in result["eligible"]))

    def test_repeated_capacity_requires_the_same_set_and_ignores_accessories(self):
        def change(car, grid, catalogue):
            for rows in (grid, catalogue):
                if car == 329:
                    rows.append(["座位数（个）", "7", "七座", "７"])
                    rows.append(["第三排座椅加热", "无", "无", "无"])
                if car == 265:
                    rows.append(["核定载客人数（人）", "5/6", "7人"])

        data = read({**jac_pages(), **sgmw_pages(change)})
        self.assertEqual(data["status"], "ok")
        result = family.shortlist(data, 150000, seats=7)
        self.assertEqual(sum(r["model"] == "星光730" for r in result["eligible"]), 2)
        self.assertFalse(any(r["trim"] == "纯电版 甲" for r in result["eligible"]))

    def test_sgmw_skip_petrol_and_hold_mixed_capacity(self):
        report = read({**jac_pages(), **sgmw_pages()})
        broad = family.shortlist(report, 150000, min_seats=6)
        mpv = [(r["power"], r["base"]) for r in broad["eligible"] if r["model"] == "星光730"]
        self.assertEqual(mpv, [("纯电", 112200), ("插混", 101100)])
        exact = family.shortlist(report, 150000, seats=6)
        self.assertTrue(all(r["seats"] == 6 for r in exact["eligible"]))
        for result in (broad, exact):
            pending, = result["pending"]
            self.assertEqual((pending["trim"], pending["seat_options"]), ("纯电版 甲", "乘员数（人）5，6"))
            self.assertNotIn("balance", pending)

    def test_show_body_cell_from_the_same_column_without_guessing_layout(self):
        report = read({**jac_pages(), **sgmw_pages()})
        result = family.shortlist(report, 150000, min_seats=6)
        for row in result["eligible"]:
            if row["model"] == "星光L":
                self.assertEqual(row["body"], "5门6座SUV")
            elif row["model"] == "星光730":
                self.assertEqual(row["body"], "5门7座MPV")
            else:
                self.assertNotIn("body", row)

    def test_grouped_fields_do_not_borrow_body_layout_or_infer_independent_seats(self):
        pages = {**jac_pages(), **sgmw_pages()}
        # An armrest or sliding mechanism does not establish an independent seat.
        rows = [["二排独立扶手（6座）", *(["●"] * 5)],
                ["第二排2/3个座(六座前后滑动，靠背角度可调)", *(["●（5座无）"] * 5)]]
        pages[family.JAC] = pages[family.JAC].replace("<tr><td>注：", table(rows)[7:-8] + "<tr><td>注：")
        result = family.shortlist(read(pages), 120000, min_seats=6)
        groups = family.by_model(result)
        self.assertEqual(groups["星光L"]["over_budget"][0]["body"], "5门6座SUV")
        self.assertEqual(groups["星光730"]["eligible"][0]["body"], "5门7座MPV")
        for name, group in groups.items():
            for row in group["eligible"] + group["over_budget"]:
                if name in ("江淮X8 E家", "五菱宏光纯电版"):
                    self.assertIsNone(row["body"])
                self.assertIsNone(row["seat_layout"])
                self.assertIsNone(row["independent_second_row"])
        self.assertEqual(family.summary_counts(result)["eligible"], 7)

    def test_options_join_by_name_and_positive_margin_includes_equality(self):
        pages = {**jac_pages(), **sgmw_pages()}
        # The order in the separate manufacturer directory is reversed.
        fields = [
            ["选装包", "无", "全景天窗", "感应电动尾门", "副驾电动座椅", "无"],
            ["全景天窗（电动开启+防夹功能）", "—", "○", "●", "●", "●"],
            ["副驾座椅电动4向调节", "—", "—", "—", "○", "—"],
            ["电动尾门（带记忆+感应）", "—", "—", "○", "●", "●"]]
        def sample(rows, budget):
            html = pages[family.JAC].replace("配置图例", "“●”表示标准配置，“○”表示选装配置，“—”表示无此配置")
            html = html.replace("<tr><td>注：", table(rows)[7:-8] + "<tr><td>注：")
            data = read({**pages, family.JAC: html})
            result = family.shortlist(data, budget, seats=6)
            return next(r for r in result["eligible"] if r["trim"] == "家和版 6座")

        row = sample(fields, 124501)
        self.assertEqual(row["equipment"], {"选装包": "感应电动尾门", "全景天窗": "●",
                                            "副驾电动座椅": "—", "感应电动尾门": "○"})
        self.assertEqual(row["balance"], 1)
        self.assertIn("≤1元", row["option_limit"])
        self.assertIn("从2元起", row["option_limit"])
        self.assertIn("刚好到上限", sample(fields, 124500)["option_limit"])
        self.assertIsNone(sample(fields + fields[-1:], 124500)["equipment"])
        fields[-1][3] = "●"
        self.assertIsNone(sample(fields, 124500)["equipment"])
        fields[-1].pop()
        self.assertIsNone(sample(fields, 124500)["equipment"])

    def test_grouped_seat_fee_belongs_only_to_its_model_and_layout(self):
        report = read({**jac_pages(), **sgmw_pages()})
        grouped = family.by_model(family.shortlist(report, 123400, seats=6))
        for bucket in ("eligible", "over_budget"):
            rows = grouped["江淮X8 E家"][bucket]
            self.assertTrue(rows)
            self.assertTrue(all(row["seat_fee_included_yuan"] == 4000 for row in rows))
            self.assertTrue(all(row["yuan"] + row["balance"] == 123400 for row in rows))
        other = grouped[family.SGMW[328]]["eligible"][0]
        self.assertIsNone(other["seat_fee_included_yuan"])
        self.assertEqual(other["yuan"], 123400)

    def test_over_budget_does_not_transfer_between_layouts_or_brands(self):
        report = read({**jac_pages(), **sgmw_pages()})
        grouped = family.by_model(family.shortlist(report, 123400, seats=6))
        self.assertEqual(grouped[family.SGMW[328]]["over_budget"], [])
        self.assertEqual(grouped[family.SGMW[328]]["eligible"][0]["balance"], 0)
        self.assertEqual(grouped[family.SGMW[265]]["unconfirmed"], 1)
        jac = grouped["江淮X8 E家"]
        self.assertEqual(jac["layout_mismatch"], 4)
        self.assertCountEqual([(x["seats"], x["balance"]) for x in jac["over_budget"]],
                         [(6, -1100), (6, -11100)])
        low = family.by_model(family.shortlist(report, 1, seats=6))
        self.assertFalse(low[family.SGMW[265]]["over_budget"])
        self.assertEqual(low[family.SGMW[265]]["unconfirmed"], 1)

    def test_summary_counts_seat_variants_but_not_ambiguous_or_too_expensive(self):
        data = read({**jac_pages(), **sgmw_pages()})
        results = family.shortlist(data, 150000, min_seats=6)
        counts = family.summary_counts(results)
        self.assertEqual(counts["eligible"], sum(counts["by_seats"].values()))
        self.assertEqual(counts["models"], 4)
        self.assertEqual(counts["pending"], 1)
        self.assertEqual(counts["by_seats"]["6"], 5)
        exact = family.shortlist(data, 150000, seats=6)
        self.assertEqual(family.summary_counts(exact)["by_seats"], {"6": 5})
        none = family.shortlist(data, 1, seats=6)
        self.assertEqual(family.summary_counts(none)["models"], 0)
        self.assertEqual(family.summary_counts(none)["eligible"], 0)

    def test_sgmw_catalog_and_detail_must_agree(self):
        for key, old, new in [(329, "11.22万元", "11.23万元"), (328, "5门6座SUV", "5门7座SUV"),
                              (265, "77777", "")]:
            with self.subTest(car=key):
                pages = {**jac_pages(), **sgmw_pages()}
                url = family.URLS[key]
                pages[url] = pages[url].replace(old, new)
                report = read(pages)
                self.assertEqual(report["models"][family.SGMW[key]]["status"], "unverified")
                self.assertEqual(report["models"]["江淮X8 E家"]["status"], "ok")

    def test_sgmw_zero_placeholder_even_when_both_pages_agree(self):
        pages = {url: page.replace("77777", "00000") for url, page in sgmw_pages().items()}
        report = read({**jac_pages(), **pages})
        self.assertEqual(report["models"][family.SGMW[265]]["status"], "unverified")
        result = family.shortlist(report, 150000, min_seats=6)
        self.assertTrue(result["eligible"])
        self.assertFalse(any(r["model"] == family.SGMW[265] for group in result.values() for r in group))

    def test_review_reads_each_url_once_per_batch_and_rechecks_next_batch(self):
        data = {"inputs": {"family.seats": "previous"}, "live_inputs": ["family.seats"]}
        pages = {**jac_pages(), **sgmw_pages()}
        with patch.object(family, "fetch", side_effect=lambda url: (pages[url], None)) as fetch:
            first = review_batch.refresh_sources(data)["family.seats"]
            self.assertEqual(first["status"], "ok")
            self.assertEqual(Counter(call.args[0] for call in fetch.call_args_list), Counter(pages.keys()))
            pages[family.JAC] = pages[family.JAC].replace("4000元", "3600元")
            second = review_batch.refresh_sources(data)["family.seats"]
            self.assertNotEqual(first["sha256"], second["sha256"])
            self.assertEqual(fetch.call_count, 2 * len(pages))
            pages[family.JAC] = ""
            incomplete = review_batch.refresh_sources(data)["family.seats"]
            self.assertEqual(incomplete["status"], "unverified")
            self.assertNotIn("sha256", incomplete)


class NamedRowsTests(unittest.TestCase):
    def test_named_series_use_only_eligible_rows_after_alias_resolution(self):
        code, data = self.run_named(("五菱星光 L", "试验版"), ("江淮X8 E家", "家享版"),
                                    ("江淮X8 E家", "家兴版"), ("江淮 X8 E 家", "家兴版六座"),
                                    ("五菱宏光纯电版", "纯电版 甲"), budget=123399)
        self.assertEqual(code, 0)
        self.assertEqual(data["counts"], {"eligible": 2, "pending": 1, "excluded": 1})
        split = data["eligible_series"]
        self.assertEqual(split["by_brand"], {"江淮": {"江淮X8 E家": {"6": 2}}})
        self.assertEqual((split["series_count"], split["combinations"]), (1, 2))
        self.assertEqual(split, family.eligible_series(data["rows"]))

    def run_named(self, *pairs, budget=123400, seats=6):
        from contextlib import redirect_stdout
        data = read({**jac_pages(), **sgmw_pages()})
        flags = [word for pair in pairs for word in ("--only", *pair)]
        argv = ["family_seats.py", "--budget", str(budget), "--seats", str(seats), *flags]
        with patch.object(family, "check_family", return_value=data), patch.object(sys, "argv", argv):
            with redirect_stdout(StringIO()) as output:
                code = family.main()
        return code, json.loads(output.getvalue())

    def test_named_multiple_models_keep_only_verified_requested_rows(self):
        for budget in (123399, 123400, 123401):
            code, data = self.run_named(("五菱星光 L", "试验版"), ("江淮 X8 E家", "家兴版"), budget=budget)
            self.assertEqual(code, 0)
            self.assertEqual(data["counts"]["eligible"], 2 if budget >= 123400 else 1)
            self.assertEqual(len(data["rows"]), 2)
            a, b = data["rows"]
            self.assertEqual((a["power"], a["balance"], a["seats"]), ("插混", budget - 123400, 6))
            self.assertEqual((b["trim"], b["seat_fee"], b["total"]), ("家兴版 6座", 4000, 114500))
            self.assertNotIn("家享版", str(data))
            self.assertNotIn("星光730", str(data))
            self.assertEqual(data["eligible_by_power"], {"插混": data["counts"]["eligible"]})

    def test_named_power_selection_uses_only_matching_rows_and_proven_fees(self):
        code, data = self.run_named(("星光L", "试验版"), ("江淮X8 E家", "家兴版"))
        self.assertEqual(code, 0)
        self.assertEqual(data["eligible_rows_by_power"], {"纯电": [], "插混": [1, 2], "增程": []})
        self.assertEqual(data["rows"][0]["fee_evidence"], "只核到本版列价")
        self.assertEqual(data["rows"][1]["fee_evidence"], "座位加价4000元已计入本行总价")
        code, data = self.run_named(("星光L", "试验版"), ("江淮X8 E家", "家兴版"), budget=123399)
        self.assertEqual(data["eligible_rows_by_power"]["插混"], [2])
        self.assertEqual(data["eligible_rows_by_power"]["纯电"], [])

    def test_missing_ambiguous_or_cross_model_trims_never_expand(self):
        for pair in (("星光L", "家和版"), ("星光730", "试验版"), ("其他", "舒适版"),
                     ("星光L", "七座试验版"), ("星光", "六座试验版"), ("星光L", " "), ("五菱江淮X8 E家", "家和版")):
            code, data = self.run_named(pair)
            self.assertEqual(code, 1, pair)
            self.assertEqual(data["status"], "unverified")
            self.assertEqual(data["rows"], [])
            self.assertEqual(data["unresolved"], [1])
        code, data = self.run_named(("江淮X8 E家", "家享版"), ("星光L", "错版"))
        self.assertEqual(code, 1)
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["unresolved"], [2])

    def test_seat_specific_alias_and_duplicate_requests_do_not_double_count(self):
        code, data = self.run_named(("星光L", "6座试验版"), ("五菱星光L", "六座试验版"))
        self.assertEqual(code, 0)
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["counts"]["eligible"], 1)
        code, data = self.run_named(("星光730", "纯电试验版"), seats=7)
        self.assertEqual(data["eligible_by_power"], {"纯电": 1})

    def test_passenger_named_cli_keeps_duplicate_columns_outside_count(self):
        from contextlib import redirect_stdout
        import wuling_passenger as passenger
        from test_wuling_passenger import sample
        pages = sample()
        argv = ["wuling_passenger.py", "--budget", "100001", "--seats", "6",
                "--only", "扬光", "123公里测试版"]
        with patch.object(passenger, "fetch", side_effect=lambda url: (pages[url], None)), patch.object(sys, "argv", argv):
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(passenger.main(), 0)
        data = json.loads(output.getvalue())
        self.assertEqual([(r["column"], r["seats"], r["bucket"]) for r in data["rows"]],
                         [(1, 6, "eligible"), (2, 9, "excluded")])
        self.assertEqual(data["eligible_by_power"], {"纯电": 1})
        self.assertNotIn("扬光L", str(data))
        self.assertEqual([r["balance"] for r in data["rows"]], [1, 0])


if __name__ == "__main__":
    unittest.main()
