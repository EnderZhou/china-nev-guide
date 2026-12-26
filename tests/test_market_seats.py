"""Synthetic official tables. No network or customer data."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import market_seats as m


def hua():
    note = "● — 装备"
    grid = [["配置命名"] + [f"120km 试验{i}款 {'六' if i else '五'}座版" for i in range(10)],
            ["上市指导价", "9万"] + ["13.0001万"] * 9, ["座位数（个）", "5"] + ["6"] * 9,
            ["车身结构", "5门5座SUV"] + ["5门6座SUV"] * 9, ["座椅布局", "●2+3"] + ["●2+2+2"] * 9,
            ["能源类型"] + ["插电式混合动力"] * 10, ["CLTC纯电续航里程（km)"] + ["120"] * 10]
    state = [None, {"path": 2}, "/huajing"]

    def add(x):
        state.append(x)
        return len(state)-1

    fields = [dict(name=r[0], value=r[1:]) for r in grid]
    config = dict(vehicleId=add(325), status=add(1), isDelete=add(0), remark=add(note),
                  configDetails=add(json.dumps([dict(value=fields)])))
    add(dict(id=add(325), marketNaming=add(m.HUA), vehicleSeries=add(m.HUA), brand=add("华境"),
             enableStatus=add(1), isOnSale=add(1), isDelete=add(0), dynamicType=add("混合动力"),
             minPrice=add(90000), maxPrice=add(130001), vehicleConfigDetails=add(config)))

    def page(title, payload, body):
        return (f"<title>{title} - 上汽通用五菱SGMW官网</title>" + body
                + f'<script id="__NUXT_DATA__">{json.dumps(payload)}</script>')

    card = '<div class="car-name">华境S</div><div class="car-price">￥9-13.0001万</div>'
    table = "".join("<tr><td>" + "</td><td>".join(row) + "</td></tr>" for row in [["车身结构"], *grid])
    html = f'华境S参数配置<table class="config-table">{table}</table><div class="remark-content">{note}</div>'
    info = [None, {"path": 2}, "/cardetail?id=325", m.HUA, 90000, 130001, dict(marketNaming=3, minPrice=4, maxPrice=5)]
    return {m.DIRECTORY: page("华境", state, card), m.DETAIL: page(m.HUA, info, html)}


def jet():
    pages = {m.HOME: "", m.ROUTES: """var apiHOST = '//manager.jetour.com.cn'
        'GetCarModelConfig': apiHOST + '/cmsapi/business/carModelConfig/carModelInfo/'"""}
    for generation, (title, (code, car)) in enumerate(m.L7.items()):
        pages[m.HOME] += f'<a href="/vehicles/{code}/">{title}</a>'
        pages[m.HOME+"vehicles/"+code+"/"] = (f'<title>{title}</title><input id="carName" value="{code}">'
            '<script src="/assets/js/global/api.js"></script><span class="car-price">官方指导价:8万元起</span>')
        models = []
        for i in range(10):
            uid = f"{code}-{i}"
            config = []
            for section, fields in {
                "基本参数": {"座位数": "电动七座" if i else "五座", "CLTC纯电续航里程（km）": "160"},
                "动力系统": {"燃料形式": "汽油", "WLTC馈电油耗（L/100km）": "5"},
                "电动系统": {"家用220V交流充电口（慢充）": "●", "动力模式": "油电混动"},
            }.items():
                cells = [dict(name=k, value=v, nodeId=section, configId=uid) for k, v in fields.items()]
                config.append(dict(name="■"+section, nodeId=section, configId=uid, children=cells))
            models.append(dict(id=uid, carId=car, carName=code, carCode=code, seriesName="山海L7 PLUS",
                               modelName=f"160km{'电七' if i else '五'}座测试{i}版", powerAssembly="1.5TD+1DHT",
                               carPrice=str(90000+i+generation if i else 80000), sort=i,
                               remark="“●”表示有此配备", config=config))
        pages[m.CONFIG+code] = json.dumps(dict(success=True, code=200, data=models))
    return pages


def check(pages, budget=90001, **options):
    with patch.object(m, "fetch", side_effect=lambda url: (pages[url], None) if url in pages else ("", "未返回")):
        return m.check(budget, **options)


class MarketSeatsTests(unittest.TestCase):
    def test_separate_entries_and_one_yuan(self):
        result = check({**hua(), **jet()}, min_seats=6)
        self.assertEqual(result["status"], "ok")
        a, b = [result["verified"][title] for title in m.L7]
        self.assertEqual((a["eligible_count"], b["eligible_count"]), (1, 0))
        self.assertEqual((a["lowest_seat_match_yuan"], b["lowest_seat_match_yuan"]), (90001, 90002))
        self.assertEqual(a["rows"][1][1:], [7, 90001, 0, "入围"])
        self.assertEqual(b["rows"][1][1:], [7, 90002, -1, "超预算"])
        self.assertEqual(b["power"], "插混")
        self.assertEqual(result["verified"][m.HUA]["lowest_seat_match_yuan"], 130001)

    def test_exact_seats_and_same_name_different_generation(self):
        result = check({**hua(), **jet()}, 130001, seats=6)
        self.assertEqual(result["verified"][m.HUA]["eligible_count"], 9)
        for title in m.L7:
            self.assertIsNone(result["verified"][title]["lowest_seat_match_yuan"])
            self.assertEqual(result["verified"][title]["eligible_count"], 0)

    def test_mismatching_marketing_price_layout_and_same_column(self):
        for before, after in [("13.0001万", "13万"), ("5门6座SUV", "5门5座SUV"), ("120km", "100km"),
                              ("●2+2+2", "●2+3"), ("六座版", "五座版"), ("插电式混合动力", "纯电动")]:
            pages = hua()
            pages[m.DETAIL] = pages[m.DETAIL].replace(before, after, 1)
            self.assertIn(m.HUA, check(pages, min_seats=6, series="huajing")["pending"])

    def test_jetour_wrong_generation_missing_column_conflict_or_unbound_cell(self):
        title, other = m.L7
        url = m.CONFIG + m.L7[title][0]
        for key, value in [("carCode", m.L7[other][0]), ("carId", "0"), ("powerAssembly", "EV"),
                           ("carPrice", "80000起"), ("modelName", "160km五座版"), ("remark", "“●”表示有此配备，七座另付")]:
            pages = jet()
            payload = json.loads(pages[url])
            payload["data"][1][key] = value
            pages[url] = json.dumps(payload)
            report = check(pages, min_seats=6, series="l7")
            self.assertEqual(list(report["pending"]), [title])
            self.assertIn(other, report["verified"])
        for error in ("truncated", "copy", "duplicate", "electric"):
            pages = jet()
            payload = json.loads(pages[url])
            items = payload["data"]
            if error == "truncated":
                items.pop()
            elif error == "copy":
                items[1]["config"][0]["children"][0] = items[2]["config"][0]["children"][0]
            elif error == "duplicate":
                items[1]["config"][0]["children"] *= 2
            else:
                items[1]["config"][1]["children"][0]["value"] = "纯电"
            pages[url] = json.dumps(payload)
            self.assertIn(title, check(pages, min_seats=6, series="l7")["pending"])

    def test_empty_unavailable_and_stale_home_do_not_mean_zero(self):
        pages = {**hua(), **jet()}
        pages[m.HOME] = "<!--" + pages[m.HOME] + "-->"
        report = check(pages, min_seats=6)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(list(report["verified"]), [m.HUA])
        self.assertEqual(set(report["pending"]), set(m.L7))
        self.assertEqual(check({}, seats=6)["status"], "unverified")

    def test_allowed_layouts_and_extra_capacity_field(self):
        pages = {**hua(), **jet()}
        report = check(pages, 150000, allowed_seats=[5, 6])
        self.assertEqual(report["verified"][m.HUA]["eligible_count"], 10)
        self.assertTrue(all(report["verified"][t]["eligible_count"] == 1 for t in m.L7))
        title, other = m.L7
        url = m.CONFIG + m.L7[title][0]
        data = json.loads(pages[url])
        cells = data["data"][1]["config"][0]["children"]
        cells.append(dict(cells[0], name="核定乘员数（人）", value="5"))
        pages[url] = json.dumps(data)
        report = check(pages, 150000, allowed_seats=[6, 7])
        self.assertIn(title, report["pending"])
        self.assertIn(other, report["verified"])
        with self.assertRaises(ValueError):
            check(pages, allowed_seats=[6, 6])

    def test_named_matches_and_extra_fees_cannot_enter_the_same_group(self):
        data = check({**hua(), **jet()}, 90003, allowed_seats=[6, 7])
        one, two = m.L7
        first, other = (data["verified"][title]["decision"] for title in (one, two))
        self.assertEqual(first["eligible_columns"], [2, 3, 4])
        self.assertEqual(other["eligible_columns"], [2, 3])
        self.assertEqual(first["seat_counts"], {"5": 1, "7": 9})
        self.assertEqual(first["lowest_columns"], [2])
        self.assertEqual(first["over_budget_columns"], list(range(5, 11)))
        self.assertEqual(first["mismatch_columns"], [1])
        self.assertIn("160km电七座测试3版", first["conclusion"])
        self.assertIn("刚好", first["conclusion"])
        self.assertNotIn("160km电七座测试4版", first["conclusion"])
        self.assertEqual(data["verified"][m.HUA]["decision"]["seat_counts"], {"5": 1, "6": 9})

    def test_decision_keeps_equal_minima_and_does_not_turn_a_failed_read_into_zero(self):
        pages = jet()
        first, other = m.L7
        url = m.CONFIG + m.L7[first][0]
        data = json.loads(pages[url])
        data["data"][2]["carPrice"] = data["data"][1]["carPrice"]
        pages[url] = json.dumps(data)
        pages.pop(m.CONFIG + m.L7[other][0])
        partial = check(pages, 90000, series="l7", seats=7)
        group = partial["verified"][first]["decision"]
        self.assertEqual(group["lowest_columns"], [2, 3])
        self.assertIn("超1元", group["conclusion"])
        self.assertEqual(group["eligible_columns"], [])
        self.assertNotIn("decision", partial["pending"][other])
        six = check(pages, 90000, series="l7", seats=6)["verified"][first]["decision"]
        self.assertEqual(six["lowest_columns"], [])
        self.assertEqual(six["over_budget_columns"], [])
        self.assertIn("未见符合座位", six["conclusion"])

    def test_render_rejects_contradictory_eligibility_and_bad_balance(self):
        rows = [["160km电七座测试版", 7, 110001, -1, "超预算"]]
        self.assertEqual(m.decision(rows, 110000, lambda n: n == 7)["eligible_columns"], [])
        for index, wrong in ((3, 1), (4, "入围"), (4, "座位不符")):
            broken = [rows[0].copy()]
            broken[0][index] = wrong
            with self.assertRaises(ValueError):
                m.decision(broken, 110000, lambda n: n == 7)

    def test_bad_targets_are_rejected(self):
        for target in ({}, dict(seats=0), dict(seats=6, min_seats=6)):
            with self.assertRaises(ValueError):
                check({}, **target)
