import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import g50_config as g


def fixture():
    # Distinct synthetic files; no network calls or copies of manufacturer documents.
    sheets, pages = {}, {}
    for title, (url, _, columns) in g.SHEETS.items():
        pages[url] = ("test-" + title).encode()
        sheets[title] = (url, hashlib.sha256(pages[url]).hexdigest(), columns)
    links = "".join(f'<a href="{spec[0]}">{title}</a>' for title, spec in sheets.items())
    pages[g.SOURCE] = ('''<title>G50混动_测试</title>采用全新插混系统
        <div class="module configuration"><h2>车型配置</h2><h3>G50混动</h3>
        <b>领航版</b><label>官方指导价</label><span><em>139,800</em> 元</span>
        <a href="/configure?seriesId=82">更多配置详情</a>''' + links + "</div>").encode()
    scripts = {"/pc/static/js/chunk-common.js?v=10": '"/api/queryCarModel"',
               "/pc/static/js/configure.js?v=10": ".queryCarModel({series_id:this.seriesId}) ● 标准配置 ○ 可选配置"}
    pages[g.DETAIL] = "".join(f'<script src="{src}"></script>' for src in scripts).encode()
    pages.update({g.BASE + k: v.encode() for k, v in scripts.items()})
    options = {"基础参数": {"发动机排量": "1.5L", "CLTC纯电续航（km）": "115",
                        "馈电油耗（L/100km）": "5.4", "交流慢充": "●"},
               "座椅布局": {"2+3 五座（檀木黑）": "○", "2+2+3 七座（星空黑）": "●", "2+3+2 七座（檀木黑）": "○"}}
    models, category = [], []
    for code, name, price in ((2080, "领航版", "139800"), (2081, "旗舰版", "149800")):
        sections = [dict(name=k, list=[dict(field=f, value=x) for f, x in v.items()]) for k, v in options.items()]
        category.append(dict(id=code, name=name))
        models.append(dict(model_id=code, model_name=name, series_id=82, model_version=g.MODEL,
                           status=1, is_deleted=0, model_msrp_text="官方指导价",
                           model_msrp=price, model_configuration=sections))
    data = dict(category={g.MODEL: category}, list=models, car_info=dict(series_name=g.MODEL, configure_remark=""))
    return sheets, pages, data


class G50ConfigTests(unittest.TestCase):
    def setUp(self):
        self.sheets, self.pages, self.data = fixture()

    def run_check(self, budget=136800):
        self.pages[g.API] = json.dumps(dict(status=1, data=self.data)).encode()
        with patch.object(g, "SHEETS", self.sheets), patch.object(g, "fetch", side_effect=self.pages.get):
            return g.check(budget)

    def test_two_live_columns_and_two_separate_priced_sheets(self):
        for amount in (136799, 136800, 136801):
            report = self.run_check(amount)
            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["order_status"], "unverified")
            self.assertEqual([r["trim"] for r in report["rows"]], ["行政版", "领航版", "旗舰版", "臻享版"])
            row = report["rows"][0]
            self.assertEqual(row["balance_yuan"], amount - 136800)
            self.assertEqual((row["layout"], row["optional_layout"]), ([2, 2, 3], [2, 3, 2]))
            self.assertIsNone(row["option_net_yuan"])
            self.assertIsNone(report["rows"][-1]["optional_layout"])

    def test_unknown_units_never_enter_budget_or_create_a_seven_seat_option(self):
        sample = Path(__file__).with_name("g50-directory-2026-12-28.json")
        evidence = json.loads(sample.read_text(encoding="utf-8"))
        expected = {item["trim"]: item for item in evidence["additions"]}
        self.assertEqual(set(expected), {"奢享版", "舒适版"})
        for amount in (138000, 155800, 166800, 1668000000):
            report = self.run_check(amount)
            self.assertEqual((report["status"], report["pending"]), ("ok", {}))
            self.assertEqual([x["trim"] for x in report["unpriced"]], list(expected))
            self.assertFalse(set(expected).intersection(x["trim"] for x in report["rows"]))
            for row in report["unpriced"]:
                item = expected[row["trim"]]
                sheet = g.SHEETS[g.MODEL + row["trim"] + " 配置表"]
                self.assertEqual(sheet[:2], (item["source"], item["sha256"]))
                for key in ("source", "position", "price_label", "price_text", "reason", "layout",
                            "optional_layout", "price_yuan", "option_net_yuan"):
                    self.assertEqual(row[key], item[key])
                self.assertEqual((row["seats"], row["optional_seats"]), (7, 5))
                self.assertEqual(row["optional_layout"], [2, 3])
                self.assertIsNone(row["balance_yuan"])

    def test_revised_unpriced_pdf_loses_its_seat_reading(self):
        title = "G50混动舒适版 配置表"
        self.pages[g.SHEETS[title][0]] = b"revised"
        report = self.run_check()
        self.assertEqual(report["status"], "partial")
        self.assertEqual(list(report["pending"]), [title])
        self.assertEqual([x["trim"] for x in report["unpriced"]], ["奢享版"])
        self.assertEqual(len(report["rows"]), 4)

    def test_only_layouts_available_is_still_partial_not_a_budget_decision(self):
        for url, _, columns in g.SHEETS.values():
            if columns[0][1] is not None:
                self.pages[url] = b""
        report = self.run_check()
        self.assertEqual(report["status"], "partial")
        self.assertEqual(len(report["pending"]), 3)
        self.assertEqual(report["rows"], [])
        self.assertEqual(len(report["unpriced"]), 2)

    def test_unchanged_link_but_new_or_missing_bytes(self):
        for value in (b"", b"revised"):
            self.pages[g.SHEETS["G50混动行政版配置表"][0]] = value
            result = self.run_check()
            self.assertEqual(result["status"], "partial")
            self.assertEqual(list(result["pending"]), ["G50混动行政版配置表"])
            self.assertEqual(len(result["rows"]), 3)

    def test_unverified_model_or_lead_column_invalidates_entire_scope(self):
        source = self.pages[g.SOURCE].decode()
        for old, new in [("139,800", "139,799"), ("seriesId=82", "seriesId=83"),
                         ("G50混动_测试", "其他车型_测试")]:
            self.pages[g.SOURCE] = source.replace(old, new).encode()
            report = self.run_check()
            self.assertEqual(report["status"], "unverified")
            self.assertFalse(report["rows"])
            self.assertFalse(report["unpriced"])

    def test_new_unrelated_attachment_keeps_verified_columns_without_extending_scope(self):
        before = self.run_check()
        source = self.pages[g.SOURCE]
        for extra in ('<a href="/extra.pdf">新增配置表</a>', "<a href='/new.PDF?v=2'>新款</a>"):
            self.pages[g.SOURCE] = source.replace(b"</div>", extra.encode() + b"</div>")
            report = self.run_check()
            self.assertEqual(report["status"], "partial")
            self.assertEqual(list(report["pending"]), ["新增附件"])
            self.assertEqual(report["rows"], before["rows"])
            self.assertEqual(report["unpriced"], before["unpriced"])
            self.assertEqual(report["sources"], before["sources"])

    def test_renamed_missing_relinked_or_duplicate_attachment_never_reuses_that_column(self):
        source = self.pages[g.SOURCE].decode()
        label = "G50混动行政版配置表"
        url = self.sheets[label][0]
        link = f'<a href="{url}">{label}</a>'
        for replacement in ("", link.replace(label, "其他配置表"), link.replace(url, "/revised.pdf"),
                            link * 2, link + '<a href="/new.pdf">G50混动行政版 配置表</a>',
                            link + link.replace(label, "新增配置表")):
            with self.subTest(replacement=replacement):
                self.pages[g.SOURCE] = source.replace(link, replacement).encode()
                report = self.run_check()
                self.assertEqual(report["status"], "partial")
                self.assertEqual(list(report["pending"]), [label])
                self.assertEqual([x["trim"] for x in report["rows"]], ["领航版", "旗舰版", "臻享版"])
                self.assertEqual(len(report["unpriced"]), 2)

    def test_swapped_attachments_do_not_inherit_either_price_or_layout(self):
        left, right = "G50混动行政版配置表", "G50混动舒适版 配置表"
        one, two = self.sheets[left][0], self.sheets[right][0]
        source = self.pages[g.SOURCE].decode()
        self.pages[g.SOURCE] = source.replace(one, "$swap").replace(two, one).replace("$swap", two).encode()
        report = self.run_check()
        self.assertEqual(report["status"], "partial")
        self.assertEqual(set(report["pending"]), {left, right})
        self.assertEqual([x["trim"] for x in report["rows"]], ["领航版", "旗舰版", "臻享版"])
        self.assertEqual([x["trim"] for x in report["unpriced"]], ["奢享版"])

    def test_online_column_mismatch_only_holds_related_file(self):
        for key, value in [("model_id", 2081), ("model_msrp", "139800起"), ("model_name", "旗舰版"),
                           ("series_id", 81), ("status", 0), ("is_deleted", 1)]:
            with patch.dict(self.data["list"][0], {key: value}):
                self.assertEqual([x["trim"] for x in self.run_check()["rows"]], ["行政版", "臻享版"])

    def test_missing_layout_charging_or_changed_footnote(self):
        for part, index in [(0, 3), (1, 1), (1, 2)]:
            cell = self.data["list"][1]["model_configuration"][part]["list"][index]
            with patch.dict(cell, value="无"):
                self.assertIn("G50混动配置表", self.run_check()["pending"])
        self.data["car_info"]["configure_remark"] = "座椅布局另付"
        self.assertIn("G50混动配置表", self.run_check()["pending"])

    def test_no_budget_guess_or_false_verification(self):
        for amount in (True, 0, -3, 7.5):
            with self.assertRaises(ValueError):
                self.run_check(amount)
        self.pages[g.DETAIL] = b""
        self.assertEqual(self.run_check()["status"], "partial")
        self.pages[g.SOURCE] = b""
        self.assertEqual(self.run_check()["status"], "unverified")

    def test_extra_group_cannot_contradict_the_standard_layout_or_price(self):
        groups = self.data["list"][0]["model_configuration"]
        for field, value in (("核定载客人数", "5"), ("座椅排列", "2+3+2"),
                             ("说明", "七座需增购2000元座椅包"), ("座位数（人）", "六人")):
            with self.subTest(field=field):
                groups.append(dict(name="其他参数", list=[dict(field=field, value=value)]))
                result = self.run_check(139800)
                groups.pop()
                self.assertEqual(set(result["pending"]), {"G50混动配置表"})
                self.assertEqual([row["trim"] for row in result["rows"]], ["行政版", "臻享版"])

    def test_second_layout_marked_optional_does_not_conflict(self):
        self.data["list"][1]["model_configuration"].append(
            dict(name="其他参数", list=[dict(field="座椅排列（可选）", value="2+3+2")]))
        self.assertEqual(self.run_check()["status"], "ok")
