"""Synthetic tables shaped like the separate rows in Xiaomi's rendered comparison."""
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import n90_review as n90


def table(label, a, b):
    return (f'<table><tbody><tr><td>{label}</td><td colspan="1">{a}</td>'
            f'<td colspan="1">{b}</td></tr></tbody></table>')


HEADER = table("统一零售价", "<div>N90 Max</div><div>¥ 242,001</div>",
               "<div>N90 Max 探索版</div><div>¥ 287,002</div>")
POWER = table("能源类型", "增程式混合动力", "增程式混合动力")
SEATS = table("座位数（个）", "7", "5")
LAYOUT = table("座椅布局", "2+2+3", "2+3")
PARAMS = '<div><div id="基本参数"><div>基本参数</div></div>' + POWER + SEATS + LAYOUT + "</div>"
TITLE = '<html><head><title>参数配置 | 小米澎程</title></head><body>'
END = '</body></html>'
PAGE = TITLE + HEADER + PARAMS + END


class N90ReviewTests(unittest.TestCase):
    def review(self, html):
        with patch.object(n90, "render", return_value=html) as render:
            result = n90.check_config()
            render.assert_called_once_with(n90.URL)
        self.assertIsNotNone(datetime.fromisoformat(result["checked_at"]).tzinfo)
        self.assertEqual(result["source"], "https://www.xiaomiev.com/skynomad/car-config")
        return result

    def rejected(self, *pages):
        for i, page in enumerate(pages):
            with self.subTest(index=i):
                result = self.review(page)
                self.assertEqual(result["status"], "unverified")
                self.assertNotIn("trims", result)

    def test_same_columns_and_current_prices_only(self):
        result = self.review(PAGE)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["trims"], [
            dict(name="N90 Max", yuan=242001, power="增程式混合动力", seats=7, layout="2+2+3"),
            dict(name="N90 Max 探索版", yuan=287002, power="增程式混合动力", seats=5, layout="2+3")])
        self.assertEqual(self.review(PAGE.replace("242,001", "243,019"))["trims"][0]["yuan"], 243019)

    def test_missing_identity_or_other_model(self):
        self.rejected(PAGE.replace("小米澎程", "小米汽车"), PAGE.replace("N90", "N70"),
                      PAGE.replace("探索版", ""), PAGE.replace("N90 Max", "N90 Max 探索版", 1),
                      PAGE.replace("统一零售价", "限时起售价"), PAGE.replace("增程式混合动力", "纯电", 1),
                      PAGE.replace(POWER, ""), PAGE.replace(SEATS, ""), PAGE.replace(LAYOUT, ""))

    def test_cross_section_column_loss_and_duplicate(self):
        self.rejected(PAGE.replace(SEATS, SEATS + SEATS), PAGE.replace(LAYOUT, "</div><div>" + LAYOUT),
                      PAGE.replace('colspan="1"', 'colspan="2"', 1),
                      PAGE.replace('<td colspan="1">7</td>', ''), PAGE.replace(HEADER, HEADER * 2),
                      PAGE.replace(HEADER, HEADER + '<div>其他车型</div>'), PAGE.replace("2+2+3", "2+3"),
                      PAGE.replace(SEATS, table("座位数（个）", "5", "7"))
                          .replace(LAYOUT, table("座椅布局", "2+3", "2+2+3")),
                      PAGE.replace("242,001", "301,999"), PAGE.replace("242,001", "242,001 起"),
                      PAGE.replace("¥ 287,002", "¥ 276,000 - 287,002"))

    def test_inert_tables_and_partial_html(self):
        self.rejected("", None, PAGE[:-50], TITLE + '<template>' + HEADER + '</template>' + PARAMS + END,
                      PAGE.replace('id="基本参数"', 'id="基本参数" hidden'),
                      PAGE.replace(SEATS, SEATS.replace("<table>", '<table style="display:none">')),
                      PAGE.replace(SEATS, SEATS.replace("<td ", '<td aria-hidden="true" ')),
                      PAGE.replace("2+2+3", "<span hidden>2+2+3</span>"))

    def test_failure_has_no_fallback_prices_or_internal_details(self):
        for exc in (RuntimeError("internal"), OSError("internal"), subprocess.TimeoutExpired("internal", 4)):
            with patch.object(n90, "render", side_effect=exc):
                result = n90.check_config()
            self.assertEqual(result["status"], "unverified")
            self.assertNotIn("trims", result)
            self.assertNotIn("internal", str(result))

    def test_missing_refresh_blocks_current_and_follow_up_even_after_prior_pass(self):
        from plan_checks import digest, plan
        from review_batch import inspect_batch, source_summary
        page = self.review(PAGE)
        token = digest([n90.URL, source_summary(page)["sha256"]])
        ledger = dict(entries={"skill": "a", "expert": "b"}, inputs={"n90.config": token, "rule": "a"},
                      live_inputs=["n90.config"], runs=[], cases=[
                          dict(id="seats", series=2061, question="人数", checks=["同列"], depends=["n90.config"]),
                          dict(id="price", series=2061, question="加预算", checks=["沿用人数"], depends=["rule"],
                               parent_case="seats")])
        for cell in plan(ledger)["queue"]:
            entry, case = cell["entry"], cell["case"]
            ledger["runs"].append(dict(id=entry + case, case=case, entry=entry, outcome="passed",
                                       evidence="fixture", build="test", fingerprint=cell["fingerprint"],
                                       parent_run=entry + "seats" if case == "price" else None))
        with patch("review_batch.check_n90_config", return_value=page) as check:
            self.assertEqual(inspect_batch(ledger, refresh=True)["plan"]["counts"], {"passed": 4})
            missing = inspect_batch(dict(ledger, live_inputs=[]), refresh=True)
            self.assertEqual(missing["plan"]["counts"], {"blocked": 4})
            self.assertIsNone(missing["changes"]["n90.config"]["observed"])
            check.assert_called_once()
            check.return_value = self.review(PAGE.replace("242,001", "242,002"))
            self.assertEqual(inspect_batch(ledger, refresh=True)["plan"]["counts"], {"retest": 4})
