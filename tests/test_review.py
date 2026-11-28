"""Regression checks for the 0.5.4 review. Run with unittest discovery."""
import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import facts


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        shutil.copytree(facts.ROOT / "source", self.root / "source")
        shutil.copy(facts.TESTCASES, self.root)
        self.cases = self.root / "test-cases.md"

    def check(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return facts.cmd_check(self.root)

    def test_missing_budget_view_in_selected_root(self):
        self.cases.unlink()
        self.assertEqual(self.check(), 1)

    def test_stale_budget_view_in_selected_root(self):
        self.cases.write_text("stale", encoding="utf-8")
        self.assertEqual(self.check(), 1)

    def test_duplicated_budget_view(self):
        with self.cases.open("a", encoding="utf-8") as fp:
            fp.write(facts.BUDGET_BEGIN)
        self.assertEqual(self.check(), 1)

    def test_unreadable_source_cannot_support_facts(self):
        data, sources, _ = facts.load()
        for status in ("blocked", "shell-only", "invalid"):
            with self.subTest(status=status):
                sources["sources"][0]["read_status"] = status
                self.assertTrue(facts.validate(data, sources))

    def test_invalid_evidence_gives_diagnostic(self):
        data, sources, _ = facts.load()
        data["records"][0]["evidence"] = "typo"
        self.assertTrue(facts.validate(data, sources))

    def test_branch_cannot_be_its_own_baseline(self):
        data, _, budget = facts.load()
        branch = next(c for c in budget["cases"] if c.get("scope") == "branch")
        branch["fallback_case"] = branch["id"]
        self.assertTrue(facts.validate_budget(budget, data))

    def test_cap_and_last_affordable_cent(self):
        for budget in (130000, 354000, 600000):
            with self.subTest(budget=budget):
                price = facts.max_price_for_budget(budget)
                self.assertGreaterEqual(facts.budget_gap(budget, price)["balance"], 0)
                self.assertLess(facts.budget_gap(budget, price + Decimal(".01"))["balance"], 0)
        self.assertEqual(facts.max_price_for_budget(600000), Decimal("565000"))

    def test_cash_paid_after_delivery_to_third_party(self):
        got = facts.cashflow(200000, 60000, deposit_paid=5000, store_fee_today=3000,
                             monthly=4300, months=36, other_future=6800, loan_principal=140000)
        self.assertEqual((got["today"], got["lender_total"], got["total"]), (58000, 154800, 224600))

    def test_invalid_cashflow(self):
        for bad in ({"months": 1.9}, {"months": -1}, {"lender_fee_today": -1},
                    {"balloon": "NaN"}, {"deposit_paid": 101}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                facts.cashflow(200, 100, **bad)

    def test_different_first_leg(self):
        self.assertEqual(facts.charge_stops(730, 150, initial_km=310), 3)
        self.assertEqual(facts.charge_stops(30, 150, initial_km=310), 0)
        self.assertEqual(facts.charge_stops(300, 150, initial_km=0), 2)
        with self.assertRaises(ValueError):
            facts.charge_stops(-1, 150)


if __name__ == "__main__":
    unittest.main()
