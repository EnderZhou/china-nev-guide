"""Synthetic public catalog and Q05New model pages. No network or browser required."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import q05_config as q05


TITLE = "<title>长安启源</title>"
DIRECTORY = TITLE + '<a href="#/Q05New">长安启源Q05</a><a href="#/Q05New">探索长安启源Q05</a>'


def row(label, values):
    return "<tr><th>" + label + "</th>" + "".join(f"<td>{v}</td>" for v in values) + "</tr>"


def fixture():
    return (TITLE + '<a aria-current="page" href="#/Q05New">长安启源Q05</a>'
            '全球都市精品纯电SUV<div class="car_peizhi_box"><span>' + q05.LEGEND + '</span>'
            '<table><thead>' + row("车型", q05.TARGETS)
            + row("官方指导价", ["7.38万", "8.19万", "8.19万", "9.6543万", "10.23万", "10.73万", "11.38万"])
            + "</thead>" + row("CLTC纯电续航里程（km）", [405, 405, 506, 506, 506, 405, 506])
            + row("540°高清全景影像（含透明底盘）", ["○", "—", "○", "●", "—", "●", "●"])
            + row("热泵空调", ["—", "—", "●", "●", "●", "—", "—"])
            + '</table><p class="pz_tips">' + q05.NOTE + '</p></div><form>private</form>')


def check(page, directory=DIRECTORY):
    pages = {q05.CATALOG: directory, q05.SOURCE: page}
    with patch.object(q05, "browser", return_value="test"), patch.object(
            q05, "render", side_effect=lambda exe, url: pages[url]):
        return q05.check_config()


class Q05Tests(unittest.TestCase):
    def run_offline_cli(self, *args):
        with patch.object(sys, "argv", [q05.__file__, *args]), patch.object(
                subprocess, "run", side_effect=OSError("offline")) as render, \
                redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            with self.assertRaises(SystemExit) as exit_code:
                runpy.run_path(q05.__file__, run_name="__main__")
        render.assert_not_called()
        return exit_code.exception.code, out.getvalue(), err.getvalue()

    def test_help_is_offline_and_shows_exact_no_argument_command(self):
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                code, out, err = self.run_offline_cli(flag)
                self.assertEqual((code, err), (0, ""))
                self.assertIn("python -X utf8 scripts/q05_config.py", out)
                self.assertIn("不带参数", out)
                self.assertNotIn('"checked_at"', out)

    def test_unknown_and_combined_arguments_fail_offline(self):
        for args in (["--hel"], ["--help=true"], ["-hh"], ["--"], ["--budget", "100000"],
                     ["--help", "extra"], ["extra", "--help"], ["--help", "--help"]):
            with self.subTest(args=args):
                code, out, err = self.run_offline_cli(*args)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("--help", err)

    def test_named_columns_are_joined_before_reading_price_and_symbols(self):
        detail = fixture()
        report = check(detail)
        self.assertTrue(q05.valid_report(report))
        self.assertEqual(report["catalog"], {"status": "ok", "source": q05.CATALOG})
        self.assertEqual(report["order"]["status"], "unverified")
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(report["trims"]["2027款 506舒享版"], {
            "column": 4, "price": {"label": "官方指导价", "yuan": 96543}, "cltc_km": 506,
            "panorama": "标配", "heat_pump": "标配"})
        self.assertEqual(report["trims"]["2027款 506乐享版"]["panorama"], "选配")
        self.assertEqual(report["trims"]["2027款 405畅享版"]["panorama"], "无此配置")
        swapped = detail.replace(q05.TARGETS[3], "tmp").replace(q05.TARGETS[2], q05.TARGETS[3])
        changed = check(swapped.replace("tmp", q05.TARGETS[2]))
        self.assertEqual(changed["trims"]["2027款 506舒享版"]["column"], 3)
        self.assertEqual(changed["trims"]["2027款 506舒享版"]["panorama"], "选配")

    def test_missing_or_old_hybrid_catalog_route_never_proves_current_status(self):
        for catalog in [TITLE, DIRECTORY.replace(q05.ROUTE, "#/Q05"), DIRECTORY.replace("探索", "咨询")]:
            report = check(fixture(), catalog)
            self.assertEqual(report["status"], "unverified")
            self.assertEqual(report["catalog"]["status"], "unverified")
            self.assertFalse(report["trims"])

    def test_ambiguous_tables_symbols_or_footnotes_cannot_justify_a_positive_result(self):
        page = fixture()
        for old, new in [
            (q05.ROUTE, "#/Q05"), ('aria-current="page"', ''), ('纯电SUV', '插混SUV'),
            ('参数配置以店内', '参数配置另以店内'), ("代表标配", "代表选配"),
            (q05.TARGETS[3], q05.TARGETS[4]), (q05.TARGETS[3], "未知新款"),
            ("9.6543万", "9.6543万起"), ("9.6543万", "9.1万-9.9万"),
            ("<td>506</td>", "<td>405</td>"), ("<td>506</td>", ""),
            ("<td>●</td>", '<td colspan="2">●</td>'), ("<td>●</td>", '<td hidden>●</td>'),
            ("<td>●</td>", "<td>●(OTA)</td>"), ("<td>○</td>", "<td></td>"),
            ("热泵空调", "其他设备"), ("</table>", row("热泵空调", ["●"] * 7) + "</table>"),
            ("</table>", "</table><table></table>"),
        ]:
            with self.subTest(old=old, new=new):
                self.assertIn(old, page)
                report = check(page.replace(old, new, 1))
                self.assertEqual(report["status"], "unverified")
                self.assertFalse(report["trims"])
                self.assertEqual(report["catalog"]["status"], "ok")
                self.assertFalse(q05.valid_report(report))

    def test_offline_cli_is_one_line_and_hides_errors_and_profile(self):
        for browser in (None, "test"):
            with patch.object(q05, "browser", return_value=browser), patch.object(
                    q05, "render", side_effect=subprocess.TimeoutExpired("private", 20)), redirect_stdout(StringIO()) as out:
                self.assertEqual(q05.main(), 1)
            self.assertEqual(len(out.getvalue().splitlines()), 1)
            self.assertNotIn("private", out.getvalue())
            self.assertFalse(json.loads(out.getvalue())["trims"])

    def test_each_run_is_fresh_uses_empty_profile_and_only_fixed_public_addresses(self):
        profiles, urls = [], []

        def fake(cmd, **kwargs):
            self.assertIn("--headless", cmd)
            self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
            profile, = [Path(x.partition("=")[-1]) for x in cmd if x.startswith("--user-data-dir=")]
            self.assertFalse(list(profile.iterdir()))
            profiles.append(profile)
            urls.append(cmd[-1])
            payload = DIRECTORY if cmd[-1] == q05.CATALOG else fixture()
            return subprocess.CompletedProcess(cmd, 0, stdout=payload.encode())

        with patch.object(q05, "browser", return_value="test"), patch.object(q05.subprocess, "run", side_effect=fake):
            with self.assertRaises(ValueError):
                q05.render("test", "https://example.org")
            for _ in range(2):
                with redirect_stdout(StringIO()) as out:
                    self.assertEqual(q05.main(), 0)
                self.assertEqual(len(out.getvalue().splitlines()), 1)
                self.assertTrue(q05.valid_report(json.loads(out.getvalue())))
        self.assertEqual(len(set(profiles)), 4)
        self.assertFalse(any(p.exists() for p in profiles))
        self.assertCountEqual(urls, [q05.CATALOG, q05.SOURCE] * 2)

    def test_readback_does_not_accept_fabricated_orders_or_misaligned_rows(self):
        report = check(fixture())
        for edit in (lambda r: r["order"].update(status="ok"),
                     lambda r: r["catalog"].update(source=q05.SOURCE),
                     lambda r: r["trims"][q05.TARGETS[0]].update(column=2),
                     lambda r: r["trims"][q05.TARGETS[3]].update(panorama="未知"),
                     lambda r: r["trims"][q05.TARGETS[3]].update(cltc_km=405),
                     lambda r: r["trims"][q05.TARGETS[3]]["price"].update(label="限时价"),
                     lambda r: r["trims"].pop(q05.TARGETS[5])):
            changed = deepcopy(report)
            edit(changed)
            self.assertFalse(q05.valid_report(changed))


if __name__ == "__main__":
    unittest.main()
