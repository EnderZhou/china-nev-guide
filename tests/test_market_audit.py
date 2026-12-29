"""Check the audit against synthetic rankings and calls, with no network access."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from market_audit import audit, from_review, main
from plan_checks import digest, plan
from review_batch import inspect_batch


class MarketAuditTests(unittest.TestCase):
    def setUp(self):
        self.board = {
            "source": "fixture", "sale_type": "retail", "year": 2026, "month": 11, "total": 24,
            "rows": [dict(rank=i, series_id=i, series_name=f"车系{i}", brand_name="样例",
                          retail_sales=30 - i, energy_type=int(i != 1)) for i in range(1, 25)],
        }
        self.data = {
            "entries": {"expert": "a", "skill": "b"}, "products": {"42": "样例"},
            "inputs": {"42.price": digest(["link", "verified"])},
            "vehicles": {"2": {"model": "样例", "year_model": None, "trims": ["标准版"]}},
            "cases": [dict(id=key, series=s, question=key, checks=["check"], depends=["42.price"])
                      for key, s in [("a", "2"), ("b", "2"), ("c", "24"), ("d", "1"), ("e", "50")]],
            "runs": [],
        }
        for cell in plan(self.data)["queue"]:
            if cell["case"] in ("a", "c"):
                self.data["runs"].append(dict(
                    id=cell["case"] + cell["entry"], case=cell["case"], entry=cell["entry"],
                    fingerprint=cell["fingerprint"], outcome="passed", build="old", evidence="private"))

    def test_trim_fields_need_this_refresh_and_a_matching_input(self):
        from market_audit import trim_evidence
        data = dict(vehicles={"479": dict(trims=["舒适版"], power="插混")},
                    inputs={"g50.config": digest(["link", "original"])})
        column = dict(series="479", trim="舒适版", power="插混", seats=7, price_yuan=None,
                      price_pending="原文待核")
        report = dict(mode="live", sources={"g50.config": dict(source="link", status="ok", sha256="original",
                       checked_at="2026-12-28T10:00:00+08:00", verified_fields=[column])}, changes={})
        self.assertIsNone(trim_evidence(data, report)["479"]["舒适版"]["price_yuan"])
        self.assertFalse(trim_evidence(data, dict(report, mode="offline")))
        self.assertFalse(trim_evidence(data, dict(report, changes={"g50.config": {}})))
        column["trim"] = "无此配置"
        with self.assertRaises(ValueError):
            trim_evidence(data, report)
        report["sources"]["g50.config"]["sha256"] = "different"
        self.assertFalse(trim_evidence(data, report))

    def test_order_and_configuration_require_all_current_sources(self):
        from market_audit import trim_evidence
        keys = ["haishi.config", "10041.model", "10041.price"]
        data = dict(vehicles={"76": dict(trims=["EV 样例"], year_model=2026, power="纯电、插混")},
                    inputs={k: digest([k, k]) for k in keys})
        report = dict(mode="live", sources={k: dict(source=k, sha256=k, status="ok", checked_at="now")
                                           for k in keys}, changes={})
        column = dict(series="76", trim="EV 样例", power="纯电", year_model=2026, price_yuan=138000)
        report["sources"]["haishi.config"]["verified_fields"] = [column]
        self.assertEqual(trim_evidence(data, report)["76"]["EV 样例"]["price_yuan"], 138000)
        column["year_model"] = 2025
        with self.assertRaises(ValueError):
            trim_evidence(data, report)
        column["year_model"] = 2026
        report["sources"]["10041.price"]["status"] = "unverified"
        self.assertFalse(trim_evidence(data, report))

    def test_full_board_separate_unranked_and_require_all_registered_cases(self):
        original = digest(self.data)
        report = audit(self.data, self.board)
        self.assertEqual(original, digest(self.data))
        self.assertEqual(report["sales"]["nev_total"], 23)
        self.assertEqual(report["summary"]["ranked_series"],
                         {"unregistered": 21, "pending": 1, "registered_cases_passed": 1})
        first, last = report["series"][0], report["series"][-1]
        self.assertEqual((first["rank"], last["rank"]), (2, 24))
        self.assertEqual(first["vehicle"], self.data["vehicles"]["2"])
        self.assertEqual(first["coverage"], "pending")
        self.assertEqual(first["cases"][1]["entries"]["expert"]["status"], "untested")
        self.assertEqual(last["cases"][0]["entries"]["skill"]["last_build"], "old")
        self.assertEqual([item["reason"] for item in report["outside"]], ["not_nev_marked", "not_ranked"])
        self.assertNotIn("private", json.dumps(report))
        self.board["rows"].reverse()
        self.assertEqual(report["sales"]["sha256"], audit(self.data, self.board)["sales"]["sha256"])
        self.board["rows"][-1]["retail_sales"] += 1  # A non-NEV row still contributes to the digest.
        self.assertNotEqual(report["sales"]["sha256"], audit(self.data, self.board)["sales"]["sha256"])

    def test_failed_refresh_missing_fields_and_expiry_never_reuse_previous_pass(self):
        with patch("review_batch.check_order", return_value={"price": {"status": "unverified"}}) as fetch:
            report = audit(self.data, self.board, refresh=True)
            fetch.assert_called_once_with("42", "样例")
            self.assertEqual(report["summary"]["all_ledger_cells"], {"blocked": 10})
            self.assertEqual(report["series"][-1]["coverage"], "pending")
            fetch.return_value = {}
            missing = audit(self.data, self.board, refresh=True)
            self.assertEqual(missing["summary"]["all_ledger_cells"], {"blocked": 10})
            self.assertIsNone(missing["review"]["changes"]["42.price"]["observed"])
            self.assertEqual(missing["series"][-1]["coverage"], "pending")
        self.data["valid_through"] = {"42.price": "2026-12-31"}
        expired = audit(self.data, self.board, today=date(2027, 1, 1))
        self.assertEqual(expired["summary"]["ranked_series"]["registered_cases_passed"], 0)

    def test_review_binds_complete_ranking_and_ledger_before_rendering(self):
        report = inspect_batch(self.data, sales=self.board)
        self.board["rows"].reverse()
        saved = from_review(self.data, self.board, report)
        self.assertEqual(saved["ledger_sha256"], digest(self.data))
        self.assertEqual(saved["sales"]["sha256"], report["sales"]["sha256"])
        self.board["rows"][-1]["retail_sales"] += 1
        with self.assertRaisesRegex(ValueError, "月榜"):
            from_review(self.data, self.board, report)
        self.board["rows"][-1]["retail_sales"] -= 1
        self.data["cases"][0]["question"] = "new question"
        with self.assertRaisesRegex(ValueError, "登记表"):
            from_review(self.data, self.board, report)
        updated = audit(self.data, self.board)
        self.assertEqual(updated["summary"]["all_ledger_cells"]["retest"], 2)

    def test_deadline_review_is_bound_to_the_date_ledger_and_source_snapshot(self):
        self.data["valid_through"] = {"42.price": "2026-12-31"}
        fields = {"price": {"status": "ok", "source": "link", "sha256": "verified"}}
        with patch("review_batch.check_order", return_value=fields) as read:
            result = inspect_batch(self.data, refresh=True, sales=self.board, today=date(2026, 12, 30))
            saved = from_review(self.data, self.board, result)
            deadlines = saved["review"]["deadline_review"]
            self.assertEqual(deadlines, result["deadline_review"])
            self.assertEqual(deadlines["fields"]["42.price"]["days_left"], 1)
            self.assertEqual((deadlines["case_count"], deadlines["cell_count"]), (5, 10))
            stale = dict(result["sources"], **{"42.price": {"status": "unverified"}})
            for changed in (dict(result, date="2026-12-31"), dict(result, sources=stale),
                            dict(result, deadline_review=dict(deadlines, case_count=3)),
                            dict(result, deadline_review=None)):
                with self.assertRaisesRegex(ValueError, "临期"):
                    from_review(self.data, self.board, changed)
            other = dict(self.data, valid_through={"42.price": "2027-01-01"})
            with self.assertRaisesRegex(ValueError, "临期"):
                from_review(other, self.board, dict(result, ledger_sha256=digest(other)))
            read.assert_called_once_with("42", "样例")

    def test_quote_only_scenarios_do_not_count_as_market_coverage(self):
        initial = audit(self.data, self.board)
        self.data["cases"].append(dict(id="quote", question="首付还差多少？", targets=[],
                                       context={"scenario": "quote"}, checks=["冲抵"], depends=["42.price"]))
        result = audit(self.data, self.board)
        self.assertEqual(len(result["quote_cases"]), 1)
        self.assertEqual(set(result["quote_cases"][0]["entries"]), {"skill", "expert"})
        self.assertEqual(result["summary"]["quote_cases"], 1)
        for key in ("ranked_series", "ledger_trims", "cross_series_cases"):
            self.assertEqual(result["summary"][key], initial["summary"][key])

    def test_vehicle_listing_is_distinct_from_specific_case_targets(self):
        self.data["vehicles"]["2"]["trims"].append("旗舰版")
        self.data["cases"][0]["target_trims"] = ["标准版"]
        row = audit(self.data, self.board)["series"][0]
        self.assertEqual(row["trims_without_targeted_case"], ["旗舰版"])
        self.assertEqual(row["cases"][0]["target_trims"], ["标准版"])
        self.assertNotIn("target_trims", row["cases"][1])
        for targets in (["别的车"], ["标准版", "标准版"], [], "标准版"):
            self.data["cases"][0]["target_trims"] = targets
            with self.assertRaises(ValueError):
                audit(self.data, self.board)

    def test_old_answer_cannot_follow_a_reassigned_trim_or_series(self):
        self.data["require_case_scope"] = True
        case = self.data["cases"][0]
        case["target_trims"] = ["标准版", "旗舰版"]
        self.data["vehicles"]["2"]["trims"].append("旗舰版")
        self.data["vehicles"]["3"] = {"trims": ["标准版", "旗舰版"]}
        # Previously unscoped runs have no model identity. Append fresh observations.
        self.assertFalse(plan(self.data)["passed"])
        for cell in plan(self.data)["queue"]:
            if cell["case"] == "a":
                self.data["runs"].append(dict(id="new-" + cell["entry"], case="a", entry=cell["entry"],
                    tested_scope=cell["scope"], fingerprint=cell["fingerprint"], outcome="passed",
                    build="new", evidence="private"))
        case["target_trims"].reverse()
        self.assertEqual(len(plan(self.data)["passed"]), 2)
        case["target_trims"] = ["旗舰版"]
        self.assertEqual(audit(self.data, self.board)["summary"]["ledger_trims"]["targeted_cases_passed"], 0)
        case.update(series="3", target_trims=["标准版", "旗舰版"])
        self.assertFalse(plan(self.data)["passed"])

    def test_empty_or_duplicate_series_and_wrong_sales_scope_rejected(self):
        for board in [dict(self.board, rows=[], total=0), dict(self.board, sale_type="wholesale"),
                      dict(self.board, total=30)]:
            with self.assertRaises(ValueError):
                audit(self.data, board)
        self.board["rows"][-1]["series_id"] = "2"
        with self.assertRaises(ValueError):
            audit(self.data, self.board)

    def test_targeted_trim_requires_every_named_case_and_entry_including_outside(self):
        self.data["vehicles"]["2"]["trims"] += ["旗舰版", "未出题"]
        self.data["vehicles"]["50"] = {"model": "榜外", "trims": ["标准版"]}
        self.data["cases"][0]["target_trims"] = ["标准版", "旗舰版"]
        self.data["cases"][1]["target_trims"] = ["旗舰版"]
        self.data["cases"][-1]["target_trims"] = ["标准版"]
        cell = next(c for c in plan(self.data)["queue"] if c["case"] == "b" and c["entry"] == "skill")
        self.data["runs"].append(dict(id="bskill", case="b", entry="skill", outcome="passed",
                                      build="test", evidence="private", fingerprint=cell["fingerprint"]))
        report = audit(self.data, self.board)
        self.assertEqual(report["summary"]["ledger_trims"], dict(
            listed=4, without_targeted_case=1, pending=2, targeted_cases_passed=1))
        self.assertEqual(report["series"][0]["targeted_trims"]["旗舰版"],
                         {"cases": ["a", "b"], "pending_entries": {"b": ["expert"]}})
        self.data["vehicles"]["2"]["trims"].append("旗舰版")
        with self.assertRaises(ValueError):
            audit(self.data, self.board)

    def test_catalog_reuses_live_products_and_tracks_the_same_review(self):
        self.data["catalogs"] = ["byd.cn"]
        fields = {"price": {"status": "ok", "source": "link", "sha256": "verified"}}
        with patch("review_batch.check_order", return_value=fields) as read, \
                patch("byd_catalog.audit_catalog", return_value={"status": "unverified"}) as lookup:
            review = inspect_batch(self.data, sales=self.board, refresh=True, catalog=True)
            read.assert_called_once_with("42", "样例")
            self.assertEqual(lookup.call_args.args[1], {"42": fields})
            self.assertEqual(from_review(self.data, self.board, review)["byd_catalog"]["status"], "unverified")
            for key in ("ledger_sha256", "sources_sha256", "plan_sha256"):
                item = dict(review, byd_catalog=dict(review["byd_catalog"], **{key: "stale"}))
                with self.assertRaises(ValueError):
                    from_review(self.data, self.board, item)
            with self.assertRaises(ValueError):
                from_review(self.data, self.board, dict(review, mode="offline"))
            self.assertNotIn("byd_catalog", audit(self.data, self.board))
            with self.assertRaises(ValueError):
                inspect_batch(dict(self.data, catalogs=["unknown"]), refresh=True, catalog=True)
            lookup.assert_called_once()

    def test_review_with_audit_uses_one_live_result_even_on_missing_source(self):
        import review_batch
        with TemporaryDirectory() as temp, redirect_stderr(StringIO()):
            ledger, output = Path(temp) / "ledger.json", Path(temp) / "audit.json"
            ledger.write_text(json.dumps(self.data), encoding="utf-8")
            args = ["review_batch.py", "--sales", "2026", "11", "--refresh", "--audit-output", str(output)]
            with patch.object(sys, "argv", args), patch.object(review_batch, "LEDGER", ledger), \
                    patch.object(review_batch, "rankings", return_value=self.board) as sales, \
                    patch.object(review_batch, "check_order", return_value={"price": {"status": "unverified"}}) as fetch, \
                    redirect_stdout(StringIO()) as out:
                self.assertEqual(review_batch.main(), 1)
                sales.assert_called_once_with(2026, 11)
                fetch.assert_called_once_with("42", "样例")
                report = json.loads(out.getvalue())
                saved = json.loads(output.read_text(encoding="utf-8"))
                self.assertEqual(saved["review"]["sources"], report["sources"])
                self.assertEqual(saved["review"]["deadline_review"], report["deadline_review"])
                self.assertEqual(saved["summary"]["all_ledger_cells"], {"blocked": 10})
                self.assertEqual(saved["summary"]["all_ledger_cells"], report["plan"]["counts"])
                self.assertNotIn("private", json.dumps(saved))
                args[-1] = str(ledger)
                with self.assertRaises(SystemExit):
                    review_batch.main()
                self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), self.data)

    def test_cli_single_fetch_and_no_replacement_on_failed_ranking(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            ledger = Path(tmp) / "ledger.json"
            ledger.write_text(json.dumps(self.data), encoding="utf-8")
            path = Path(tmp) / "report.json"
            args = ["market_audit.py", "--sales", "2026", "11", "--refresh", "--output", str(path)]
            fields = {"price": {"status": "ok", "source": "link", "sha256": "verified"}}
            with patch.object(sys, "argv", args), patch("market_audit.LEDGER", ledger), \
                    patch("market_audit.rankings", return_value=self.board) as sales, \
                    patch("review_batch.check_order", return_value=fields) as fetch:
                self.assertEqual(main(), 0)
                sales.assert_called_once_with(2026, 11)
                fetch.assert_called_once_with("42", "样例")
                saved = path.read_bytes()
                self.assertEqual(json.loads(saved)["review"]["mode"], "live")
                sales.side_effect = OSError("offline")
                with self.assertRaises(SystemExit) as exc:
                    main()
                self.assertEqual(exc.exception.code, 2)
                self.assertEqual(path.read_bytes(), saved)
                fetch.assert_called_once()
