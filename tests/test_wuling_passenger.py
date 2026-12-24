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
        if change:
            change(key, grid, meta)
        config = json.dumps([dict(value=[dict(name=r[0], value=r[1:]) for r in grid])])
        ref = add(dict(vehicleId=add(key), configDetails=add(config)))
        add(dict(vehicleConfigDetails=ref, **{k: add(v) for k, v in meta.items()}))
        url = passenger.URLS[key]
        header = [None, {"path": 2}, url[len(passenger.BASE):], name, meta["minPrice"], meta["maxPrice"],
                  dict(marketNaming=3, minPrice=4, maxPrice=5)]
        rows = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in grid)
        pages[url] = html(name, header, f'<table class="config-table">{rows}</table>')
    pages[passenger.CATALOG] = html("五菱银标", state)
    return pages


def check(pages, budget=150000, **seats):
    with patch.object(passenger, "fetch", side_effect=lambda url: (pages[url], None)):
        return passenger.check(budget, **seats)


class PassengerTests(unittest.TestCase):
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
