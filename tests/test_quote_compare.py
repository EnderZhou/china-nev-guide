from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from quote_compare import compare, conditional_difference, effective_annual_rate, main, summarize


class QuoteCompareTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).with_name("quote-comparison-example.json")
        self.quotes = json.loads(path.read_text(encoding="utf-8"))

    def test_pending_rebate_does_not_reverse_verified_comparison(self):
        cash, credit, difference, verdict = compare(**self.quotes)
        self.assertEqual((cash["gross"], credit["gross"]), (110000, 115000))
        self.assertEqual((credit["paid_before"], credit["today"], credit["future"]),
                         (4000, 34000, 77000))
        self.assertEqual(difference, Decimal("5000"))
        self.assertEqual(credit["net_if_pending_arrives"], Decimal("109000"))
        self.assertEqual(verdict, "现金已核净支出较低")

    def test_pending_cash_and_credit_rebates_both_enter_conditional_comparison(self):
        self.quotes["cash"]["lines"].append({"bucket": "pending_rebate", "amount": "1000"})
        cash, credit, difference, verdict = compare(**self.quotes)
        self.assertEqual(difference, Decimal("5000"))
        self.assertEqual(verdict, "现金已核净支出较低")
        self.assertEqual(conditional_difference(cash, credit), Decimal("0"))

    def test_trade_in_and_subsidy_preserve_contract_payments(self):
        quote = {"lines": [
            {"bucket": "today", "amount": 50000},
            {"bucket": "future", "amount": 2500, "count": 20},
            {"bucket": "pending_trade_in", "amount": 20000},
            {"bucket": "pending_rebate", "amount": 8000},
        ], "unquoted": []}
        result = summarize(quote)
        self.assertEqual((result["today"], result["future"]), (50000, 50000))
        self.assertEqual((result["gross"], result["net_received"], result["net_if_pending_arrives"]),
                         (100000, 100000, 72000))
        quote["lines"][2]["bucket"] = "received_trade_in"
        result = summarize(quote)
        self.assertEqual((result["today"], result["net_received"], result["net_if_pending_arrives"]),
                         (50000, 80000, 72000))

    def test_loan_repayments_can_cross_delivery_date(self):
        quote = {"lines": [
            {"bucket": "paid_before", "amount": 2000, "loan_repayment": True},
            {"bucket": "today", "amount": 50000},
            {"bucket": "future", "amount": 2000, "count": 23, "loan_repayment": True},
            {"bucket": "future", "amount": 1000},
        ], "unquoted": []}
        result = summarize(quote)
        self.assertEqual((result["gross"], result["future"], result["marked_repayments"]),
                         (99000, 47000, 48000))

    def test_final_installment_and_separate_balloon(self):
        quote = {"lines": [
            {"bucket": "future", "amount": "2500", "count": 23},
            {"bucket": "future", "amount": "19500"},
        ], "unquoted": []}
        self.assertEqual(summarize(quote)["future"], Decimal("77000"))
        quote["lines"].append({"bucket": "future", "amount": "17000"})
        self.assertEqual(summarize(quote)["future"], Decimal("94000"))

    def test_c11_ambiguous_final_payment_scenarios(self):
        cash = {"lines": [{"bucket": "today", "amount": "100000"}], "unquoted": []}
        upfront = [
            {"bucket": "today", "amount": "20000"},
            {"bucket": "today", "amount": "2000"},
        ]
        scenarios = (
            ("included in confirmed schedule", 36, [], 104800),
            ("paid in addition", 36, ["18000"], 122800),
            ("replaces month 36", 35, ["18000"], 120500),
        )
        for label, months, separate_payments, total in scenarios:
            with self.subTest(scenario=label):
                payments = [{"bucket": "future", "amount": "2300", "count": months}]
                payments.extend({"bucket": "future", "amount": amount} for amount in separate_payments)
                _, credit, difference, _ = compare(cash, {"lines": upfront + payments, "unquoted": []})
                self.assertEqual(credit["gross"], total)
                self.assertEqual(difference, total - 100000)

    def test_settlement_rebate_clawback_reverses_savings(self):
        remaining = {"lines": [{"bucket": "future", "amount": "42000"}], "unquoted": []}
        settlement = {"lines": [
            {"bucket": "today", "amount": "40000"},
            {"bucket": "today", "amount": "800"},
        ], "unquoted": []}
        self.assertEqual(compare(remaining, settlement)[2], Decimal("-1200"))
        settlement["lines"].append({"bucket": "today", "amount": "1500"})
        self.assertEqual(compare(remaining, settlement)[2], Decimal("300"))

    def test_unquoted_cost_prevents_lowest_price_verdict(self):
        self.quotes["credit"]["unquoted"] = ["提前结清违约金"]
        self.assertEqual(compare(**self.quotes)[-1], "存在待报价金额，仅比较已知小计")

    def test_missing_amount_and_invalid_installment_count_rejected(self):
        quote = self.quotes["credit"]
        quote["lines"][0]["count"] = True
        with self.assertRaises(ValueError):
            summarize(quote)
        quote["lines"][0]["count"] = 1
        del quote["lines"][0]["amount"]
        with self.assertRaises(KeyError):
            summarize(quote)

    def test_invalid_unquoted_list_cannot_imply_a_complete_quote(self):
        for invalid in (None, "", [" "], [0]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                summarize({"lines": [], "unquoted": invalid})

    def run_cli(self):
        output = StringIO()
        with patch("sys.argv", ["quote_compare.py", "quotes.json"]), patch(
            "quote_compare.Path.read_text", return_value=json.dumps(self.quotes)
        ), redirect_stdout(output):
            main()
        return output.getvalue()

    def test_cli_labels_subtotals_and_skips_break_even_with_unknown_fee(self):
        self.quotes["credit"]["unquoted"] = ["尾款是否另付"]
        result = self.run_cli()
        self.assertIn("总支出（已知小计） ￥115,000.00", result)
        self.assertIn("待报价 尾款是否另付", result)
        self.assertNotIn("才打平", result)

    def test_mixed_delivery_timing_and_unquoted_cost(self):
        self.quotes["credit"]["lines"].append({
            "bucket": "delivery_timing_unknown", "amount": 2000,
        })
        self.quotes["credit"]["unquoted"] = ["选装服务费"]
        result = self.run_cli()
        self.assertIn("提车当天（已知小计） ￥34,000.00", result)
        self.assertIn("提车后（已知小计） ￥77,000.00", result)
        self.assertIn("与提车日的先后待核 ￥2,000.00", result)
        self.assertIn("总支出（已知小计） ￥117,000.00", result)
        self.assertIn("待报价 选装服务费", result)
        self.assertIn("仅比较已知小计", result)
        self.assertNotIn("才打平", result)
        self.assertNotIn("净支出较低", result)

    def test_cli_reports_break_even_when_finance_is_cheaper(self):
        self.quotes["cash"], self.quotes["credit"] = self.quotes["credit"], self.quotes["cash"]
        result = self.run_cli()
        self.assertIn("现金待到账补贴需比分期多到账 ￥5,000.00 才打平", result)

    def test_cli_reports_when_listed_rebate_cannot_close_gap(self):
        rebate = next(row for row in self.quotes["credit"]["lines"] if row["bucket"] == "pending_rebate")
        rebate["amount"] = 3000
        result = self.run_cli()
        self.assertIn("分期已列待到账补贴最多 ￥3,000.00，仍差 ￥2,000.00", result)

    def test_empty_offer_cannot_be_compared_as_free(self):
        with self.assertRaisesRegex(ValueError, "缺少购车付款金额"):
            compare({"lines": [], "unquoted": []}, self.quotes["credit"])
        result = compare({"lines": [], "unquoted": ["现金车价"]}, self.quotes["credit"])
        self.assertEqual(result[-1], "存在待报价金额，仅比较已知小计")

    def test_same_rebate_cannot_be_both_received_and_pending(self):
        quote = self.quotes["credit"]
        rebate = next(item for item in quote["lines"] if item["bucket"] == "pending_rebate")
        rebate["id"] = "rebate-1"
        quote["lines"].append(dict(rebate, bucket="received_rebate"))
        with self.assertRaisesRegex(ValueError, "重复流水编号"):
            summarize(quote)
        quote["lines"].remove(rebate)
        self.assertEqual(summarize(quote)["received_rebate"], Decimal("6000"))

    def test_packaged_rebate_example_matches_payment_state_transition(self):
        root = Path(__file__).resolve().parents[1]
        doc = (root / "source/leapmotor-car-expert/references/quote-comparison.md").read_text(encoding="utf-8")
        example = doc.split("## 销售和订单都提到同一笔补贴", 1)[1].split("## 两份报价", 1)[0]
        rebate = {"id": "refund", "amount": 4000, "bucket": "pending_rebate"}
        quote = {"lines": [{"bucket": "today", "amount": 115000 - 5000}, rebate], "unquoted": []}
        pending = summarize(quote)
        rebate["bucket"] = "received_rebate"
        received = summarize(quote)
        self.assertEqual(pending["net_received"], 110000)
        self.assertEqual(pending["net_if_pending_arrives"], received["net_received"])
        self.assertIn(f"**{received['net_received']:,.0f} 元**", example)

    def test_partially_interest_free_schedule_counts_both_phases(self):
        quote = {"lines": [
            {"bucket": "future", "amount": 2500, "count": 24},
            {"bucket": "future", "amount": 2700, "count": 36},
        ], "unquoted": []}
        result = summarize(quote)
        self.assertEqual(result["future"], 157200)
        self.assertEqual(result["future"] - 150000, 7200)
        root = Path(__file__).resolve().parents[1]
        doc = (root / "source/leapmotor-car-expert/references/quote-comparison.md").read_text(encoding="utf-8")
        section = doc.split("## 五年分期", 1)[1].split("## 计划提前结清", 1)[0]
        for value in (result["future"], result["future"] - 150000, 150000 - 24 * 2500):
            self.assertIn(f"**{value:,.0f} 元**", section)

    def test_packaged_effective_annual_rate_examples(self):
        root = Path(__file__).resolve().parents[1]
        doc = (root / "source/leapmotor-car-expert/references/quote-comparison.md").read_text(encoding="utf-8")
        section = doc.split("### 总共多付 7,200 元", 1)[1].split("## 计划提前结清", 1)[0]
        payments = [2500] * 24 + [2700] * 36
        for net_proceeds, rounded_rate in ((150000, 1.84), (148000, 2.38)):
            self.assertIn(f"**{rounded_rate:.2f}%**", section)
            def present_value(annual_rate):
                return sum(payment / (1 + annual_rate / 100) ** (month / 12)
                           for month, payment in enumerate(payments, start=1))
            self.assertGreater(present_value(rounded_rate - 0.005), net_proceeds)
            self.assertLess(present_value(rounded_rate + 0.005), net_proceeds)

    def test_zero_interest_short_answer_preserves_timing_within_length(self):
        import re

        root = Path(__file__).resolve().parents[1]
        doc = (root / "source/leapmotor-car-expert/references/quote-comparison.md").read_text(encoding="utf-8")
        answer = doc.split("### 零息另收费的短答示例", 1)[1].strip()
        visible = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", answer)
        count = len("".join(visible.split()))
        self.assertGreaterEqual(count, 160)
        self.assertLessEqual(count, 240)
        for phrase in ("10.2 万元", "多 2,000 元", "放款日另付服务费", "首付支付日及放款与提车是否同日待核",
                       "放款满一个月", "4.20%", "综合融资成本明示表"):
            self.assertIn(phrase, visible)

    def test_zero_interest_with_upfront_credit_fee(self):
        self.quotes = {
            "cash": {"lines": [{"bucket": "today", "amount": 100000}], "unquoted": []},
            "credit": {"lines": [
                {"bucket": "delivery_timing_unknown", "amount": 52000},
                {"bucket": "delivery_timing_unknown", "amount": 2000},
                {"bucket": "future", "amount": 2000, "count": 24},
            ], "unquoted": []},
            "loan_rate_estimate": {"net_proceeds": 46000, "monthly_payments": [2000] * 24},
        }
        result = self.run_cli()
        self.assertIn("总支出 ￥102,000.00", result)
        self.assertIn("提车当天金额待核", result)
        self.assertIn("提车后（已知小计） ￥48,000.00", result)
        self.assertIn("与提车日的先后待核 ￥54,000.00", result)
        self.assertIn("分期减现金（已知） ￥2,000.00", result)
        self.assertIn("复利年化：4.20%", result)
        self.assertNotIn("请核对独立尾款", result)

    def test_rate_estimate_cli_and_input_checks(self):
        payments = [2500] * 24 + [2700] * 36
        self.quotes["loan_rate_estimate"] = {"net_proceeds": 148000, "monthly_payments": payments}
        result = self.run_cli()
        self.assertIn("复利年化：2.38%", result)
        self.assertIn("最终融资成本待核", next(line for line in result.splitlines() if "复利年化" in line))
        self.assertIn("贷款还款表合计 ￥157,200.00，分期报价的提车后已列款项 ￥77,000.00", result)
        self.quotes["credit"]["lines"] = [{"bucket": "future", "amount": 157200}]
        self.assertNotIn("请核对独立尾款", self.run_cli())
        self.assertEqual(f"{effective_annual_rate(150000, payments):.2%}", "1.84%")
        self.assertEqual(effective_annual_rate(1200, [100] * 12), 0)
        self.assertLess(effective_annual_rate(1200, [90] * 12), 0)
        for proceeds, schedule in ((0, [100]), (100, []), (100, [0]), (100, [-1])):
            with self.subTest(proceeds=proceeds, schedule=schedule), self.assertRaises(ValueError):
                effective_annual_rate(proceeds, schedule)

    def test_dated_rate_uses_actual_days_and_rejects_ambiguous_input(self):
        dated = [{"date": "2026-07-02", "amount": 500}, {"date": "2027-01-01", "amount": 550}]
        options = {"disbursement_date": "2026-01-01", "dated_payments": dated}
        rate = effective_annual_rate(1000, **options)
        self.assertAlmostEqual(500 / float(1 + rate) ** (182 / 365) + 550 / float(1 + rate), 1000)
        with self.assertRaisesRegex(ValueError, "只选一种"):
            effective_annual_rate(1000, [1050], **options)
        self.quotes["loan_rate_estimate"] = {"net_proceeds": 1000, **options}
        self.assertIn("实际日期，按 365 天折算", self.run_cli())
        dated[0]["date"] = "2026-01-01"
        with self.assertRaisesRegex(ValueError, "晚于放款日"):
            effective_annual_rate(1000, **options)

    def test_installed_dated_cash_flow_example_matches_calculator(self):
        root = Path(__file__).resolve().parents[1]
        doc = (root / "source/leapmotor-car-expert/references/quote-comparison.md").read_text(encoding="utf-8")
        section = doc.split("### 首期延期或尾款另有日期", 1)[1].split("## 计划提前结清", 1)[0]
        schedule = [{"date": "2027-02-01", "amount": 30000},
                    {"date": "2027-06-01", "amount": 30000},
                    {"date": "2027-12-01", "amount": 45000}]
        rate = effective_annual_rate(100000, disbursement_date="2026-12-01", dated_payments=schedule)
        self.assertIn(f"**{rate:.2%}**", section)
        self.assertIn(f"**{sum(item['amount'] for item in schedule):,} 元**", section)
