"""Synthetic purchase quotes. No live campaigns or customer records."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import quote_compare as q
from session_review import installment_observation


class AdjustmentTests(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, "-X", "utf8", q.__file__, *args],
                              encoding="utf8", capture_output=True)

    def test_unequal_deposits_can_reverse_the_day_plus_payment_difference(self):
        result = self.cli("--listed-cost", "40000", "20*3000", "0", "102000",
                          "--paid-before", "1000", "5000", "--same-configuration")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("提车日分期少付62,000.00元", result.stdout.splitlines()[0])
        self.assertIn("分期已列支出多2,000.00元", result.stdout.splitlines()[0])
        self.assertIn("全款已列支出103,000.00元", result.stdout)
        self.assertIn("分期已列支出105,000.00元", result.stdout)
        self.assertNotIn("待到账款全部到账后", result.stdout)

    def test_received_and_pending_are_independent_including_nonzero_cash_rebate(self):
        msg = q.listed_cost("40000", "20*3000", "0", "102000", same_configuration=True,
                            paid_before=["1000", "5000"], received_rebate=["500", "1000"],
                            pending_rebate=["800", "3000"])
        self.assertIn("分期已列净支出多1,500.00元", msg.splitlines()[0])
        self.assertIn("全款已列净支出102,500.00元", msg)
        self.assertIn("分期已列净支出104,000.00元", msg)
        self.assertIn("仅假设所列待到账款全部到账后", msg)
        self.assertIn("分期已列净支出少700.00元", msg)
        self.assertNotIn("分期已列净支出少700.00元", msg.splitlines()[0])
        self.assertIn("实际节省待核", msg)

    def test_exact_cents_unknowns_and_independent_balloon(self):
        result = q.listed_cost("100.01", "2*20,1*30", "9.99", "190",
                               paid_before=["?", "10"], received_rebate=["0", "?"])
        self.assertIn("全款此前已付待核", result)
        self.assertIn("分期已到账返款待核", result)
        self.assertIn("分期已列支出190.00元", result)
        self.assertIn("已列净支出相差0.00元", result)
        self.assertIn("同车同配待核", result)
        self.assertIn("独立尾款9.99元", result)
        self.assertIn("独立尾款待核", q.listed_cost("1", "1*2", "?", "3", paid_before=["0", "0"]))

    def test_pending_alone_never_becomes_received_and_no_negative_yuan_rounding(self):
        result = q.listed_cost("5", "1*5", "0", "10", pending_rebate=["0", "0.01"])
        self.assertIn("分期已列支出相差0.00元", result.splitlines()[0])
        self.assertIn("分期已列净支出少0.01元", result)
        result = q.listed_cost("5", "1*5", "0", "10", received_rebate=["10.01", "0"])
        self.assertIn("全款已列净支出-0.01元", result)
        self.assertIn("分期已列净支出多10.01元", result)

    def test_bad_pairs_are_not_paid_amounts(self):
        for bad in [[], ["10"], ["1", "2", "3"], [1, 2], ["-1", "2"], ["1", "1.002"], "12"]:
            with self.assertRaises(ValueError):
                q.listed_cost("5", "1*5", "0", "10", paid_before=bad)
        for args in [("--listed-cost", "1", "1*2", "0"),
                     ("--compare-payments", "1*1", "1*2"),
                     ("--listed-cost", "1", "1*2", "0", "3", "--paid-before", "1", "2")]:
            self.assertNotEqual(self.cli(*args, "--paid-before", "1", "2").returncode, 0)

    def test_receipt_cannot_hide_adjusted_amounts_or_reuse_an_old_output(self):
        base = "python /.workbuddy/skills/china-nev-guide/scripts/quote_compare.py --listed-cost 100 1*2 0 102"
        cmd = base + " --received-rebate 0 7 --paid-before 3 641 --same-configuration"
        result = q.listed_cost("100", "1*2", "0", "102", paid_before=["3", "641"],
                               received_rebate=["0", "7"], same_configuration=True)
        def read(command, text):
            return installment_observation(command, "Stdout: " + text + "\nExit Code: 0", "模拟")
        verified = read(cmd, result)
        self.assertEqual(verified["adjustments"], ["paid_before", "received_rebate"])
        self.assertTrue(verified["same_configuration"])
        self.assertNotIn("641", json.dumps(verified))
        for command in (base, cmd.replace("641", "642"), cmd + " --paid-before 3 641", cmd + " | head"):
            self.assertIsNone(read(command, result))
        self.assertIsNone(read(cmd, q.listed_cost("100", "1*2", "0", "102", same_configuration=True)))
        self.assertIsNone(read(cmd, result.split(q.DELTA_CHECK)[0]))
