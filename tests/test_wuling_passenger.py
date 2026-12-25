"""Synthetic directory and detail pages, including duplicate trim labels."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import wuling_passenger as passenger


def sample(change=None):
    state = [None, {"path": 2}, passenger.CATALOG[len(passenger.BASE):]]
    pages = {}

    def add(obj):
        state.append(obj)
        return len(state) - 1

    def html(title, data, body=""):
        return (f"<title>{title} - 上汽通用五菱SGMW官网</title>{body}"
                f'<script id="__NUXT_DATA__">{json.dumps(data)}</script>')

    for key, name in passenger.MODELS.items():
        hybrid = key == 278
        suffix = [""] if hybrid else []
        trim = "增程式混动 123KM 测试版" if hybrid else "123km 测试版"
        grid = [["车型", trim, trim + " ", *suffix],
                [passenger.PRICE, "100000", "100001", *suffix],
                ["乘员数（人）" if hybrid else "乘员数(人)", "6", "9"],
                ["CLTC纯电续航里程（km）" if key in (278, 331) else "续航里程（km）", "123", "123"]]
        if hybrid:
            grid.append(["动力形式", "增程式插电混动动力", "增程式插电混动动力"])
        if key == 331:
            grid.append(["燃料形式", "纯电动", "纯电动"])
        meta = dict(id=key, marketNaming=name, minPrice=100000, maxPrice=100001, isOnSale=1,
                    enableStatus=1, isDelete=0, dynamicType="混合动力" if hybrid else "纯电动力")
        if hybrid:
            grid.append(["制动系统", "前盘后鼓", "前盘后鼓"])
        else:
            grid.extend([["前盘后鼓式制动", "●", "●"], ["前盘后盘式制动", "—", "○"]])
        if change:
            change(key, grid, meta)
        config = json.dumps([dict(value=[dict(name=r[0], value=r[1:]) for r in grid])])
        remark = meta.pop("remark", "注：表中各符号的意义分别如下：● — 装备，○ — 选装，- —不配备。")
        ref = add(dict(vehicleId=add(key), configDetails=add(config), remark=add(remark)))
        add(dict(vehicleConfigDetails=ref, **{k: add(v) for k, v in meta.items()}))
        url = passenger.URLS[key]
        header = [None, {"path": 2}, url[len(passenger.BASE):], name, meta["minPrice"], meta["maxPrice"],
                  dict(marketNaming=3, minPrice=4, maxPrice=5)]
        rows = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in grid)
        pages[url] = html(name, header, f'<table class="config-table">{rows}</table>'
                          f'<div class="remark-content">{remark}</div>')
    pages[passenger.CATALOG] = html("五菱银标", state)
    return pages


def check(pages, budget=150000, **seats):
    with patch.object(passenger, "fetch", side_effect=lambda url: (pages[url], None)):
        return passenger.check(budget, **seats)


class PassengerTests(unittest.TestCase):
    def test_scope_counts_explicit_coach_columns_only_and_preserves_other_uses(self):
        def change(key, rows, meta):
            if key in (16, 334):
                rows[0][1] = "123km 客车版"
                rows[0][2] = "123km 客车版"
            if key == 334:
                meta["isOnSale"] = 0

        pages = sample(change)
        report = check(pages, seats=6)
        self.assertEqual(report["counts"], dict(eligible=3, pending=1, excluded=4))
        scope = report["scope"]
        for phrase in ("乘用车", "客车", "纯电入围1列、待核1列", "唯一",
                       "指代不明", "重查", "family_seats.py"):
            self.assertIn(phrase, scope)
        self.assertIn("纯电入围2列、待核2列", check(pages, min_seats=6)["scope"])
        failed = check({**pages, passenger.CATALOG: ""}, seats=6)
        self.assertIn("未核", failed["scope"])
        self.assertNotIn("纯电入围", failed["scope"])

    def test_duplicate_names_keep_both_columns_and_their_own_price(self):
        pages = sample()
        broad = check(pages, min_seats=6)
        self.assertEqual(broad["counts"], dict(eligible=8, pending=0, excluded=0))
        for item in broad["models"].values():
            a, b = item["eligible"]
            self.assertEqual(a["trim"], b["trim"])
            self.assertEqual((a["column"], a["seats"], a["yuan"]), (1, 6, 100000))
            self.assertEqual((b["column"], b["seats"], b["yuan"]), (2, 9, 100001))
        for target, price in [(6, 100000), (9, 100001)]:
            for delta in (-1, 0, 1):
                report = check(pages, price + delta, seats=target)
                for item in report["models"].values():
                    self.assertEqual(item["counts"]["eligible"], int(delta >= 0))
                    if delta >= 0:
                        row, = item["eligible"]
                        self.assertEqual((row["seats"], row["yuan"], row["balance"]), (target, price, delta))

    def test_same_standard_brake_and_one_optional_are_not_two_different_defaults(self):
        report = check(sample(), seats=9)
        first, = report["models"][passenger.MODELS[16]]["excluded"]
        second, = report["models"][passenger.MODELS[16]]["eligible"]
        self.assertEqual(first["brakes"], {"前盘后鼓式制动": "标配", "前盘后盘式制动": "无"})
        self.assertEqual(second["brakes"], {"前盘后鼓式制动": "标配", "前盘后盘式制动": "选装"})
        hybrid, = report["models"][passenger.MODELS[278]]["eligible"]
        self.assertEqual(hybrid["brakes"], {"制动系统": "前盘后鼓"})

    def test_brake_row_mismatch_or_bad_legend_retains_confirmed_seats_and_prices(self):
        url = passenger.URLS[16]
        for original, changed in [("○ — 选装", "○ — 装备"), ("<td>○</td>", ""),
                                  ("<td>○</td>", "<td>●</td>"), ("前盘后盘式制动", "其他制动")]:
            pages = sample()
            pages[url] = pages[url].replace(original, changed)
            with self.subTest(changed=changed):
                item = check(pages, seats=9)["models"][passenger.MODELS[16]]
                self.assertEqual(item["status"], "ok")
                row, = item["eligible"]
                self.assertIsNone(row["brakes"])
                self.assertEqual(row["yuan"], 100001)

    def test_two_standard_brake_types_or_unknown_symbol_cannot_confirm_a_configuration(self):
        for value in ("●", "", "?", "○需升级"):
            def change(key, rows, meta):
                if key == 16:
                    rows[-1][2] = value
            item = check(sample(change), seats=9)["models"][passenger.MODELS[16]]
            self.assertIsNone(item["eligible"][0]["brakes"])
            self.assertEqual(item["excluded"][0]["brakes"]["前盘后鼓式制动"], "标配")

    @staticmethod
    def option_pages(label="舒适选装包（1750元）", note="123km 9座测试版 舒适选装包：包含空调+后盘式制动"):
        def change(key, rows, meta):
            if key == 16:
                rows.append([label, "", "○"])
                meta["remark"] = note + "\n注：表中各符号的意义分别如下：● — 装备，○ — 选装，- —不配备。"
        return sample(change)

    def test_package_matches_note_name_seat_range_and_symbol_even_without_room_left(self):
        for margin in (0, -1, 1):
            item = check(self.option_pages(), 101751 + margin, min_seats=6)["models"]["五菱扬光"]
            six, nine = item["eligible"]
            self.assertIsNone(six["package"])
            self.assertEqual(nine["package"]["total_yuan"], 101751)
            self.assertEqual(nine["package"]["balance_yuan"], margin)
            self.assertIn("后盘式制动", nine["package"]["includes"])
            self.assertEqual(nine["package"]["price_yuan"], 1750)
            self.assertEqual(nine["package"]["standalone_availability"], "待核")
            self.assertIsNone(nine["package"]["standalone_price_yuan"])
            self.assertEqual(nine["package"]["bundle_required"], "待核")

    def test_unproven_package_does_not_erase_the_base_vehicle(self):
        for bad_note in ("123km 6座测试版 舒适选装包：包含空调+后盘式制动",
                         "123km 9座测试版 其他选装包：包含空调+后盘式制动",
                         "125km 9座测试版 舒适选装包：包含空调+后盘式制动",
                         "123km 9座测试版 舒适选装包：包含空调+后盘式制动（另收费）"):
            row, = check(self.option_pages(note=bad_note), seats=9)["models"]["五菱扬光"]["eligible"]
            self.assertIsNone(row["package"])
            self.assertEqual(row["yuan"], 100001)
        for label in ("舒适选装包（1750元起）", "舒适选装包（1750至2000元）"):
            row, = check(self.option_pages(label), seats=9)["models"]["五菱扬光"]["eligible"]
            self.assertIsNone(row["package"])

    def test_disagreeing_note_or_marker_does_not_transfer_between_same_name_trims(self):
        url = passenger.URLS[16]
        for old, new in [("空调+", "座椅+"), ("1750元", "1000元"),
                         ("<td></td><td>○</td>", "<td>○</td><td></td>")]:
            pages = self.option_pages()
            self.assertIn(old, pages[url])
            pages[url] = pages[url].replace(old, new)
            item = check(pages, min_seats=6)["models"]["五菱扬光"]
            self.assertTrue(all(x["package"] is None for x in item["eligible"]))

    def test_bundle_must_agree_with_its_own_equipment_column(self):
        for field, feature in (("自适应巡航", "自适应巡航"), ("智能巡航辅助（ACC）", "ACC全速自适应巡航"),
                               ("自动驻车（Autohold）", "Autohold")):
            for mark in ("○", "-", ""):
                def change(key, rows, meta):
                    if key == 16:
                        rows.extend([[field, "○", mark], ["舒适选装包（1750元）", "", "○"]])
                        meta["remark"] = (f"123km 9座测试版 舒适选装包：包含{feature}+后盘式制动\n"
                                          "注：表中各符号的意义分别如下：● — 装备，○ — 选装，- —不配备。")
                pages = sample(change)
                row, = check(pages, 101751, seats=9)["models"]["五菱扬光"]["eligible"]
                self.assertEqual(row["brakes"]["前盘后盘式制动"], "选装")
                self.assertEqual(row["yuan"], 100001)
                if mark == "○":
                    self.assertEqual(row["package"]["balance_yuan"], 0)
                    url = passenger.URLS[16]
                    pages[url] = pages[url].replace(f"<td>{field}</td>", "<td>其他配置</td>")
                    row, = check(pages, 101751, seats=9)["models"]["五菱扬光"]["eligible"]
                self.assertIsNone(row["package"])

    def test_named_seats_must_match_the_passenger_column(self):
        for label, matches in (("六座", False), ("６ 座", False), ("6/9座", False),
                               ("九座", True), ("９ 座", True), ("座椅加热", True)):
            def change(key, rows, meta):
                if key == 16:
                    rows[0][2] = f"123km {label}测试版"
            result = check(sample(change), seats=9)
            self.assertEqual(result["models"]["五菱扬光"]["status"], "ok" if matches else "unverified")
            self.assertEqual(result["counts"]["eligible"], 4 if matches else 3)

    def test_bad_detail_is_local_even_when_same_labels_and_price_range(self):
        url = passenger.URLS[16]
        for old, new in [("<td>6</td><td>9</td>", "<td>9</td><td>6</td>"),
                         ("100000</td><td>100001", "100001</td><td>100000"),
                         ("<td>6</td>", '<td colspan="2">6</td>'),
                         ("<td>9</td>", ""), ("123km 测试版", "123km 其他版"),
                         ("carDetail?id=16", "carDetail?id=278")]:
            with self.subTest(old=old):
                pages = sample()
                pages[url] = pages[url].replace(old, new)
                report = check(pages, seats=6)
                self.assertEqual(report["unverified_models"], 1)
                self.assertEqual(report["models"][passenger.MODELS[16]]["status"], "unverified")
                self.assertEqual(report["counts"]["eligible"], 3)

    def test_empty_directory_or_detail_cannot_count_as_a_negative_result(self):
        for url, failed in [(passenger.CATALOG, 4), (passenger.URLS[334], 1)]:
            report = check({**sample(), url: ""}, min_seats=6)
            self.assertEqual(report["status"], "unverified")
            self.assertEqual(report["unverified_models"], failed)
            self.assertEqual(report["counts"]["eligible"], 2 * (4 - failed))

    def test_unconfirmed_sale_price_range_and_operating_use_are_pending(self):
        def change(key, rows, meta):
            if key == 334:
                meta["isOnSale"] = 0
            if key == 278:
                meta["minPrice"] -= 1
            if key == 16:
                rows[0][2] += "营运版"
        report = check(sample(change), min_seats=6)
        self.assertEqual(report["counts"], dict(eligible=3, pending=5, excluded=0))
        self.assertEqual(report["models"][passenger.MODELS[278]]["power"], "增程")
        self.assertEqual(report["models"][passenger.MODELS[16]]["pending"][0]["column"], 2)
        self.assertEqual(check(sample(change), seats=6)["counts"]["pending"], 2)

    def test_reject_interior_blanks_mixed_seats_ambiguous_prices_and_wrong_power(self):
        for key, row, index, value in [(278, 0, 2, ""), (278, 1, 3, "100002"), (278, 4, 1, "纯电动"),
                                       (331, 4, 2, "汽油"), (16, 2, 1, "6，9"), (16, 1, 1, "100000（起）"),
                                       (16, 1, 1, "100000-100001"), (334, 0, 1, "123km 9座版")]:
            with self.subTest(value=value):
                def change(car, rows, meta):
                    if car == key:
                        rows[row][index] = value
                report = check(sample(change), allowed_seats=[6, 7])
                self.assertEqual(report["unverified_models"], 1)
                self.assertEqual(report["counts"]["eligible"], 3)


if __name__ == "__main__":
    unittest.main()
