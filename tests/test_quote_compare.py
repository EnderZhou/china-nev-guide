from contextlib import redirect_stderr, redirect_stdout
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

    def check_listed(self, *args):
        return self.inline_cli("--check-installments", *args)

    def inline_cli(self, *args):
        output = StringIO()
        with patch("sys.argv", ["quote_compare.py", *args]), patch(
            "quote_compare.Path.read_text", side_effect=AssertionError("file read")
        ), redirect_stdout(output):
            main()
        return output.getvalue()

    def test_term_unknown_cannot_be_inferred_from_count_or_proceeds(self):
        for total, relation in (("40100.01", "高于净放款0.01元"), ("40100", "与净放款相等"),
                                ("40099.99", "低于净放款0.01元")):
            result = self.check_listed("?", "16", total, "40100")
            for phrase in ("已列16期", "合同期数待核", "无法判断是否漏期", relation):
                self.assertIn(phrase, result)
            for phrase in ("合同16期", "少列", "多列", "期数一致", "打平", "优惠", "更省"):
                self.assertNotIn(phrase, result)

    def test_compare_payments_uses_first_difference_and_final_payment_even_at_equal_totals(self):
        result = self.inline_cli("--compare-payments", "11*1800", "3*1800,7*1700.12,1*2499.16")
        for phrase in ("表一已列11笔，合计19,800.00元", "表二已列11笔，合计19,800.00元",
                       "首个金额差异在第4笔", "表二少99.88元", "末笔（第11笔）", "表二多699.16元",
                       "合同期数", "日期", "独立尾款", "实际扣款依据待核"):
            self.assertIn(phrase, result)
        for phrase in ("合同11期", "打平", "优惠", "更省", "已核净支出", "年化"):
            self.assertNotIn(phrase, result)

    def test_compare_payments_matches_runs_without_assuming_dates_or_contract(self):
        result = self.inline_cli("--compare-payments", "1*123.00,3*123", "4*123")
        self.assertIn("所列顺序逐笔金额相同", result)
        self.assertIn("末笔（第4笔）", result)
        self.assertIn("相差0.00元", result)
        result = self.inline_cli("--compare-payments", "1*501,2*502", "1*500,2*502")
        self.assertIn("首个金额差异在第1笔", result)
        self.assertIn("表二少1.00元", result)
        self.assertIn("末笔（第3笔）", result)
        self.assertIn("相差0.00元", result)

    def test_inline_unknown_terms_restrict_every_comparison_to_subtotals(self):
        for result in (self.check_listed("?", "9", "16200", "16200"),
                       self.inline_cli("--compare-payments", "9*1800", "9*1800"),
                       self.inline_cli("--compare-payments", "9*1800", "8*1800")):
            for phrase in ("笔数不能证明合同期数", "只报已列小计", "全期支出和实际节省待核"):
                self.assertIn(phrase, result)
            for phrase in ("合同9期", "全期合计", "实省", "应补偿", "年化"):
                self.assertNotIn(phrase, result)

    def test_listed_cost_separates_repayments_from_spending_and_preserves_unknown_tail(self):
        result = self.inline_cli("--listed-cost", "27400", "13*1800", "?", "51500")
        for phrase in ("分期提车日实付27,400.00元", "已列正常还款小计23,400.00元",
                       "独立尾款待核，未计入", "已列还款小计23,400.00元",
                       "分期已列支出小计50,800.00元", "全款提车日实付51,500.00元",
                       "分期已列小计比全款提车日实付少700.00元", "实际节省待核"):
            self.assertIn(phrase, result)
        for phrase in ("独立尾款0.00", "无另付尾款", "全期合计", "实省", "更省", "打平"):
            self.assertNotIn(phrase, result)
        self.assertNotIn("＝", result)
        self.assertNotIn("=", result)

    def test_cash_flow_check_tracks_direction_including_both_zero_boundaries(self):
        from quote_compare import listed_cost
        for cash, relation, final in [
                ("16250.01", "两项均少付", "少0.01元"),
                ("16250", "已列差额为零", "相差0.00元"),
                ("16249.99", "提车少付，已列小计反而多付", "多0.01元"),
                ("10000", "提车差额为零", "多6,250.00元"),
                ("9999.99", "两项均多付", "多6,250.01元")]:
            with self.subTest(cash=cash):
                lines = listed_cost("10000", "2*1900,1*2250", "200", cash).splitlines()
                self.assertIn(relation, lines[-1])
                self.assertIn(final, lines[0])
                self.assertIn("后续已列6,250.00元", lines[-1])
                self.assertNotRegex(lines[-1], r"打平|实省|扣掉服务费")

    def test_check_uses_actual_delivery_including_fees_and_handles_an_unknown_tail(self):
        from quote_compare import listed_cost
        value = listed_cost("12745.83", "1*1050.09,1*2082.08", "?", "15863.39", same_configuration=True)
        self.assertIn("提车少付3,117.56元", value.splitlines()[-1])
        self.assertIn("后续已列3,132.17元", value.splitlines()[-1])
        self.assertIn("多14.61元", value.splitlines()[-1])
        self.assertIn("独立尾款待核", value)
        self.assertIn("不拆出已含费用", value)
        self.assertNotIn("差额复核", listed_cost("12745.83", "1*1050.09,1*2082.08", "?"))

    def test_zero_repayment_does_not_flip_the_comparison(self):
        from quote_compare import listed_cost
        for cash, expected in (("103", "两项均少付"), ("99", "两项均多付"), ("100", "两项差额均为零")):
            self.assertIn(expected, listed_cost("100", "1*0", "0", cash).splitlines()[-1])

    def test_listed_cost_separates_signed_delivery_and_spending_gaps(self):
        from quote_compare import listed_cost
        for cash, day, subtotal in (("30000", "少10,000.00元", "多1,000.00元"),
                                    ("20000", "相差0.00元", "多11,000.00元"),
                                    ("19500", "多500.00元", "多11,500.00元")):
            lines = listed_cost("20000", "5*2100", "500", cash).splitlines()
            self.assertTrue(any("分期提车日实付" in line and day in line for line in lines))
            self.assertTrue(any("分期已列小计" in line and subtotal in line for line in lines))
            self.assertIn("表内笔数不能证明合同期数", lines[-1])
            self.assertIn("全期支出和实际节省待核", lines[-1])

    def test_declared_zero_is_not_a_missing_balloon_and_variable_final_is_not_duplicated(self):
        for zero in ("0", "0.00"):
            text = self.inline_cli("--listed-cost", "15500.14", "7*1245.27,1*4143.96", zero)
            for phrase in ("已列正常还款小计12,860.85元", "独立尾款0.00元", "无另付尾款",
                           "已列还款小计12,860.85元", "分期已列支出小计28,360.99元"):
                self.assertIn(phrase, text)
            for phrase in ("尾款待核", "尾款未说明", "全款提车日实付"):
                self.assertNotIn(phrase, text)

    def test_listed_cost_uses_the_actual_tail_state_in_next_step(self):
        from quote_compare import listed_cost
        for balloon, marker in (("260", "尾款的收款方和付款日期"), ("0", "各笔扣款日期"),
                                ("?", "是否另付尾款")):
            lines = listed_cost("9200", "4*3700,1*3950", balloon, "28000").splitlines()
            self.assertIn(marker, lines[-1])
            self.assertEqual("是否另付尾款" in lines[-1], balloon == "?")
            self.assertEqual("尾款" in lines[-1], balloon != "0")
            self.assertIn("只问未说明项", lines[-1])
            self.assertNotIn("是否分列", lines[-1])

    def test_two_unconfirmed_quotes_need_matching_vehicles_fees_and_net_proceeds(self):
        for tail in ("?", "0", "570"):
            lines = self.inline_cli("--listed-cost", "13570", "6*2800,1*3250", tail, "34900").splitlines()
            self.assertEqual(len(lines), 10)
            self.assertIn("是否同车同配待核", lines[-1])
            self.assertIn("年款、动力、版型和选装", lines[-1])
            self.assertIn("未说明的已含费用和另付项目", lines[-1])
            self.assertIn("未说明的净放款", lines[-1])
            self.assertIn("全期支出和实际节省待核", lines[-1])
            self.assertNotRegex(lines[0], r"划算|便宜|省|打平|全期")

    def test_confirmed_configuration_changes_only_the_scope_not_the_amounts(self):
        from quote_compare import listed_cost
        args = ("18500", "7*2600,1*3450", "350", "40500")
        unknown = listed_cost(*args)
        confirmed = self.inline_cli("--listed-cost", *args, "--same-configuration").strip()
        self.assertEqual(confirmed, listed_cost(*args, same_configuration=True))
        self.assertEqual(unknown.splitlines()[:-1], confirmed.splitlines()[:-1])
        last = confirmed.splitlines()[-1]
        self.assertIn("已确认同车同配", last)
        self.assertNotIn("是否同车同配", last)
        self.assertNotIn("是否另付尾款", last)
        self.assertIn("明确为零或已含的项目不再追问", last)
        self.assertIn("全期支出和实际节省待核", last)
        self.assertIn("不判断付款优劣", last)

    def test_no_cash_comparison_does_not_invent_a_second_quote(self):
        lines = self.inline_cli("--listed-cost", "2400", "3*220", "0").splitlines()
        self.assertEqual(len(lines), 7)
        self.assertNotIn("同车同配", lines[-1])
        self.assertNotIn("两份报价", lines[-1])
        self.assertIn("未说明的净放款", lines[-1])

    def test_same_configuration_requires_an_explicit_two_quote_comparison(self):
        from quote_compare import listed_cost
        args = ("9700", "5*2300", "0", "21200")
        for invalid in (None, "true", 0, 1):
            with self.assertRaises(ValueError):
                listed_cost(*args, same_configuration=invalid)
        with self.assertRaises(ValueError):
            listed_cost(*args[:-1], same_configuration=True)
        for invalid in (("--listed-cost", *args[:-1]), ("--listed-cost", *args, "--same-configuration"),
                        ("--compare-payments", "3*200", "3*190"), ("--check-installments", "?", "3", "600", "600"),
                        ("quotes.json",)):
            with self.subTest(invalid=invalid), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as ctx:
                self.inline_cli(*invalid, "--same-configuration")
            self.assertEqual(ctx.exception.code, 2)

    def test_listed_cost_first_line_separates_cash_flow_from_price_judgment(self):
        from quote_compare import listed_cost
        for cash, gap in (("28000", "多210.00元"), ("28300", "少90.00元"), ("28210", "相差0.00元")):
            report = listed_cost("9200", "4*3700,1*3950", "260", cash)
            lines = report.splitlines()
            self.assertIn("按已列金额", lines[0])
            self.assertIn(lines[-3], lines[0])
            self.assertIn(lines[-2], lines[0])
            self.assertIn(gap, lines[0])
            self.assertNotRegex(lines[0], r"划算|便宜|省|打平|全期")
        alone = listed_cost("9200", "4*3700,1*3950", "?", None).splitlines()[0]
        self.assertIn("分期已列支出小计27,950.00元", alone)
        self.assertNotIn("全款", alone)

    def test_known_balloon_is_added_once_and_small_differences_keep_their_sign(self):
        from quote_compare import listed_cost
        for cash, expected in (("40000", "相差0.00元"), ("39999.99", "多0.01元"), ("40000.01", "少0.01元")):
            args = ("20000.01", "8*1900,1*3000", "1799.99", cash)
            text = self.inline_cli("--listed-cost", *args)
            self.assertEqual(text, listed_cost(*args) + "\n")
            for phrase in ("已列正常还款小计18,200.00元", "独立尾款1,799.99元",
                           "已列还款小计19,999.99元", "分期已列支出小计40,000.00元", expected):
                self.assertIn(phrase, text)
            for phrase in ("尾款待核", "尾款未说明", "打平", "无另付尾款"):
                self.assertNotIn(phrase, text)

    def test_inline_schedule_checks_respect_stated_balloon_and_do_not_choose_an_execution_table(self):
        for text in (self.check_listed("?", "3", "12200", "12000"),
                     self.inline_cli("--compare-payments", "3*750", "2*700,1*850")):
            self.assertIn("独立尾款按已知条件", text)
            self.assertNotIn("独立尾款、费用和实际扣款依据待核", text)
        self.assertIn("不预设", text)

    def test_checks_preserve_known_terms_and_keep_last_installment_separate(self):
        separate = self.inline_cli("--listed-cost", "10700", "3*215,1*430", "465")
        for text in (separate, self.check_listed("?", "4", "1540", "1400"),
                     self.inline_cli("--compare-payments", "4*270", "3*215,1*430")):
            self.assertIn("定金、费用、补贴", text)
            self.assertIn("明确没有的记零", text)
            self.assertNotIn("须分开核对", text)
        self.assertIn("独立尾款465.00元，另计一次", separate)
        self.assertIn("与表内末期分列", separate)
        self.assertIn("分期已列支出小计12,240.00元", separate)

    def test_listed_cost_requires_one_complete_schedule_and_unambiguous_amounts(self):
        args = ["0", "2*15", "0", "0"]
        self.assertIn("分期已列支出小计30.00元", self.inline_cli("--listed-cost", *args))
        for invalid in (args[:2], args + ["100"], args + ["--listed-cost", *args],
                        args + ["--compare-payments", "1*3", "1*4"],
                        *[args[:i] + [bad] + args[i + 1:] for i in (0, 2, 3)
                          for bad in ("-1", "1.002", "1e3", "", "1,000", "NaN", "0元", "00")],
                        ["?", *args[1:]], [*args[:3], "?"], ["10", "0*18", "?"], ["10", "2*1,000", "0"]):
            with self.subTest(invalid=invalid), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as ctx:
                self.inline_cli("--listed-cost", *invalid)
            self.assertEqual(ctx.exception.code, 2)

    def test_equal_first_last_and_total_do_not_hide_middle_payment_differences(self):
        result = self.inline_cli("--compare-payments", "6*950", "1*950,2*945.12,2*954.88,1*950")
        self.assertEqual(result.count("合计5,700.00元"), 2)
        self.assertIn("首个金额差异在第2笔", result)
        self.assertIn("第2至3笔，表二每笔少4.88元", result)
        self.assertIn("第4至5笔，表二每笔多4.88元", result)
        self.assertIn("末笔（第6笔）", result)
        self.assertIn("相差0.00元", result)
        self.assertNotIn("逐笔金额相同", result)

    def test_payment_segments_merge_equal_gaps_but_never_bridge_an_equal_payment(self):
        result = self.inline_cli("--compare-payments", "2*100,1*200,2*300", "1*100,1*110,1*210,1*300,1*310")
        self.assertIn("第2至3笔，表二每笔多10.00元", result)
        self.assertNotIn("第2至5笔", result)
        self.assertIn("末笔（第5笔）", result)

    def test_payment_segment_limit_preserves_both_ends_and_discloses_omissions(self):
        schedule = ",".join(f"1*{n}" for n in range(501, 531))
        result = self.inline_cli("--compare-payments", "30*500", schedule)
        self.assertIn("首个金额差异在第1笔", result)
        self.assertIn("仅列前6段", result)
        self.assertIn("末笔（第30笔）", result)
        self.assertIn("表二多30.00元", result)
        self.assertNotIn("第12笔", result)
        self.assertNotIn("仅列前6段", self.inline_cli("--compare-payments", "6*500", "3*501,3*499"))

    def test_different_lengths_do_not_align_final_payments_or_supply_an_unlisted_amount(self):
        for first, second, unmatched in (("2*500", "3*500", "表一"), ("1*502,2*500", "2*500", "表二")):
            result = self.inline_cli("--compare-payments", first, second)
            self.assertIn("第3笔起" + unmatched + "无对应记录", result)
            self.assertIn("不比较末笔", result)
            self.assertNotIn("末笔（", result)
            self.assertNotIn("补0", result)
            self.assertNotIn("相差500.00元", result)
            if first == "2*500":
                self.assertNotIn("首个金额差异", result)
            else:
                self.assertIn("首个金额差异在第1笔", result)

    def test_compare_payments_requires_two_unambiguous_ordered_schedules(self):
        option = "--compare-payments"
        good = [option, "2*1550", "2*1500"]
        for args in (good[:2], good + ["file.json"], good + good,
                     good + ["--check-installments", "?", "2", "3000", "2900"],
                     *[[option, bad, good[2]] for bad in (
                         "", "2", "*15", "2*", "0*15", "01*12", "2.0*12", "1*1.235",
                         "1*1e2", "1*0.2,1*3,", "1*1,000", "1*-5", "1*+20", "2*nan",
                         "1*12,,3*15", "1*Infinity", "1*?", "1*12元", "1*12*12", "1*2 1*2")]):
            with self.subTest(args=args), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as ctx:
                self.inline_cli(*args)
            self.assertEqual(ctx.exception.code, 2)

    def test_missing_installments_do_not_imply_a_missing_amount(self):
        result = self.check_listed("17", "15", "40300.01", "43000")
        for phrase in ("合同17期", "已列15期", "少列2期", "已列还款小计40,300.01元",
                       "低于净放款2,699.99元", "不能据此确定未列期款的金额或差额原因"):
            self.assertIn(phrase, result)
        for phrase in ("打平", "优惠", "更省", "已核净支出", "年化", "假设"):
            self.assertNotIn(phrase, result)

    def test_check_installments_counts_and_totals_are_independent(self):
        for count, total, difference, relation in (
                ("16", "43000.01", "少列1期", "高于净放款0.01元"),
                ("18", "43000", "多列1期", "与净放款相等"),
                ("17", "42999.99", "期数一致", "低于净放款0.01元"),
                ("17", "43000", "期数一致", "与净放款相等"),
                ("0", "0", "少列17期", "低于净放款43,000.00元")):
            with self.subTest(count=count, total=total):
                result = self.check_listed("17", count, total, "43000")
                self.assertIn(difference, result)
                self.assertIn(relation, result)
                self.assertIn("全期支出和付款优劣待核", result)

    def test_inline_check_requires_exactly_one_unambiguous_input(self):
        good = ["17", "16", "45000", "43000"]
        for args in (good[:3], good + ["file.json"], good + ["--check-installments"] + good,
                     ["0", *good[1:]], [*good[:3], "0"],
                     *[good[:i] + [bad] + good[i+1:] for i in range(4)
                       for bad in ("-1", "nan", "Infinity", "1_000", "1e3", "1.125", "1,000", "")],
                     ["17.0", *good[1:]], ["17", "16.0", *good[2:]]):
            with self.subTest(args=args), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as ctx:
                self.check_listed(*args)
            self.assertEqual(ctx.exception.code, 2)

    def check_pending(self, reason):
        self.assertIn(reason, compare(**self.quotes)[-1])
        result = self.run_cli()
        self.assertIn(reason, result)
        self.assertIn("总支出（已知小计）", result)
        for label in ("已核净支出", "才打平", "才能追平"):
            self.assertNotIn(label, result)
        return result

    def monthly_offer(self):
        self.quotes = {
            "same_configuration": True,
            "cash": {"lines": [{"bucket": "today", "role": "purchase", "amount": 100000}], "unquoted": []},
            "credit": {"net_proceeds": 57000, "balloon": 0, "repayment_timing": "monthly",
                       "term_months": 24, "lines": [
                {"bucket": "today", "role": "down_payment", "amount": 42400},
                {"bucket": "future", "amount": 2500, "count": 24, "loan_repayment": True},
                {"bucket": "pending_rebate", "amount": 3500},
            ], "unquoted": []},
            "loan_rate_estimate": {"net_proceeds": 57000, "monthly_payments": [2500] * 24},
        }

    def dated_offer(self):
        self.monthly_offer()
        payments = [
            {"date": "2026-02-01", "amount": 20000},
            {"date": "2026-07-01", "amount": 20000},
            {"date": "2026-07-01", "amount": 20000, "balloon": True},
        ]
        credit = self.quotes["credit"]
        credit.pop("repayment_timing")
        credit["term_months"] = 2
        credit["balloon"] = 20000
        credit["lines"][1:2] = [dict(row, bucket="future", loan_repayment=True) for row in payments]
        self.quotes["loan_rate_estimate"] = dict(
            net_proceeds=57000, disbursement_date="2026-01-01", dated_payments=payments)

    def test_same_configuration_must_be_explicit_even_if_both_quotes_are_complete(self):
        self.monthly_offer()
        self.assertIn("才打平", self.run_cli())
        self.quotes.pop("same_configuration")
        self.check_pending("配置不同或尚未确认一致")
        self.quotes["same_configuration"] = False
        self.check_pending("配置不同或尚未确认一致")
        for value in (1, "true", None):
            self.quotes["same_configuration"] = value
            with self.assertRaises(ValueError):
                compare(**self.quotes)

    def test_monthly_payments_alone_cannot_establish_zero_on_delivery(self):
        self.monthly_offer()
        self.quotes["credit"]["lines"] = [
            {"bucket": "future", "amount": 2000, "count": 24, "loan_repayment": True}]
        self.quotes["credit"]["net_proceeds"] = 48000
        del self.quotes["loan_rate_estimate"]
        credit = self.check_pending("首付余款待核").partition("\n分期\n")[2]
        self.assertIn("提车当天金额待核", credit)
        self.assertNotIn("提车当天 ￥0", credit)
        self.assertIn("总支出（已知小计） ￥48,000.00", credit)
        self.quotes["credit"]["lines"].append({"bucket": "today", "amount": 1000})
        self.check_pending("首付余款待核")
        self.quotes["credit"]["lines"].append({"bucket": "today", "role": "down_payment", "amount": 0})
        self.assertIn("提车当天 ￥1,000.00", self.run_cli())

    def test_missing_installment_even_when_both_schedules_agree(self):
        self.monthly_offer()
        credit = self.quotes["credit"]
        plan = self.quotes["loan_rate_estimate"]
        credit["net_proceeds"] = plan["net_proceeds"] = 60000
        self.assertIn("复利年化：0.00%", self.run_cli())
        self.assertIn("现金已核净支出较低", self.run_cli())
        credit["lines"][1]["count"] = 23
        plan["monthly_payments"].pop()
        self.assertEqual(compare(**self.quotes)[2], -100)
        result = self.check_pending("还款合计比净放款少 ￥2,500.00")
        self.assertIn("漏期", result)
        self.assertIn("本金减免", result)
        self.assertIn("年化待核", result)
        self.assertNotIn("复利年化", result)
        del credit["net_proceeds"]
        self.check_pending("还款合计比净放款少 ￥2,500.00")
        credit["net_proceeds"] = 60000
        del self.quotes["loan_rate_estimate"]
        credit["lines"].append({"bucket": "future", "amount": 2500, "label": "其他费用"})
        self.check_pending("还款合计比净放款少 ￥2,500.00")

    def test_short_rate_schedule_keeps_mismatch_but_withholds_rate(self):
        self.monthly_offer()
        plan = self.quotes["loan_rate_estimate"]
        plan["monthly_payments"] = [2500] * 22
        result = self.check_pending("还款表合计比净放款少 ￥2,000.00")
        self.assertIn("贷款还款笔数与报价不一致", result)
        self.assertIn("报价已列金额比还款表多 ￥5,000.00", result)
        self.assertNotIn("复利年化", result)
        self.assertNotIn("年化仅对应", result)

    def test_omitted_installment_can_still_cover_proceeds(self):
        self.monthly_offer()
        self.quotes["credit"]["lines"][1]["count"] = 23
        self.quotes["loan_rate_estimate"]["monthly_payments"].pop()
        result = self.check_pending("月供笔数与合同期数不一致")
        self.assertIn("年化待核", result)
        self.assertNotIn("复利年化", result)

    def test_matching_tables_cannot_establish_the_contract_term(self):
        self.monthly_offer()
        credit = self.quotes["credit"]
        del credit["term_months"]
        credit["lines"][1]["count"] = 23
        self.quotes["loan_rate_estimate"]["monthly_payments"].pop()
        result = self.check_pending("合同期数待核")
        self.assertIn("总支出（已知小计） ￥99,900.00", result)
        self.assertIn("复利年化：0.88%", result)
        self.assertIn("仅按已填现金流试算，最终融资成本待核", result)
        self.assertNotIn("核净支出较低", result)
        credit["net_proceeds"] = self.quotes["loan_rate_estimate"]["net_proceeds"] = 60000
        result = self.check_pending("合同期数待核")
        self.assertIn("还款合计比净放款少 ￥2,500.00", result)
        self.assertNotIn("复利年化", result)

    def test_dated_repayments_do_not_replace_an_independent_term(self):
        self.dated_offer()
        del self.quotes["credit"]["term_months"]
        result = self.check_pending("合同期数待核")
        self.assertIn("复利年化", result)
        self.assertIn("最终融资成本待核", result)
        del self.quotes["loan_rate_estimate"]
        self.assertNotIn("复利年化", self.check_pending("合同期数待核"))

    def test_dated_tables_may_omit_the_same_payment_and_reverse_the_comparison(self):
        self.monthly_offer()
        credit = self.quotes["credit"]
        credit["lines"][0]["amount"] = 41400
        credit.pop("repayment_timing")
        payments = [{"date": f"{2026 + i // 12}-{i % 12 + 1:02d}-01", "amount": 2500} for i in range(24)]
        credit["lines"][1:2] = [dict(row, bucket="future", loan_repayment=True) for row in payments[:-1]]
        self.quotes["loan_rate_estimate"] = dict(
            net_proceeds=57000, disbursement_date="2025-12-01", dated_payments=payments[:-1])
        for mode in ("implicit", "dated"):
            with self.subTest(mode=mode):
                if mode == "dated":
                    credit["repayment_timing"] = mode
                self.assertEqual(compare(**self.quotes)[2], -1100)
                result = self.check_pending("月供笔数与合同期数不一致")
                self.assertIn("年化待核", result)
                self.assertNotIn("复利年化", result)
        self.quotes["loan_rate_estimate"]["dated_payments"].append(payments[-1])
        result = self.check_pending("月供笔数与合同期数不一致")
        self.assertIn("复利年化", result)
        self.assertIn("最终融资成本待核", result)
        credit["lines"].append(dict(payments[-1], bucket="future", loan_repayment=True))
        self.assertEqual(compare(**self.quotes)[2:], (1400, "现金已核净支出较低"))

    def test_contract_counts_regular_payments_independently_of_balloon(self):
        self.dated_offer()
        credit = self.quotes["credit"]
        self.assertIn("现金已核净支出较低", self.run_cli())
        plan = self.quotes["loan_rate_estimate"]["dated_payments"]
        plan[-1].pop("balloon")
        result = self.check_pending("还款表月供笔数与合同期数不一致")
        self.assertNotIn("复利年化", result)
        plan[-1]["balloon"] = True
        credit["term_months"] = 3
        self.assertNotIn("复利年化", self.check_pending("月供笔数与合同期数不一致"))
        del self.quotes["loan_rate_estimate"]
        self.check_pending("月供笔数与合同期数不一致")
        for invalid in (0, True, None, 2.0):
            credit["term_months"] = invalid
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "合同月供期数"):
                compare(**self.quotes)

    def test_multiple_months_cannot_all_be_due_on_delivery(self):
        self.monthly_offer()
        credit = self.quotes["credit"]
        payment = credit["lines"][1]
        payment["bucket"] = "today"
        result = self.check_pending("还款与提车日的先后矛盾")
        self.assertIn("提车当天（已知小计） ￥42,400.00", result)
        self.assertIn("与提车日的先后待核 ￥60,000.00", result)
        self.assertNotIn("提车当天（已知小计） ￥102,400.00", result)
        self.assertEqual(compare(**self.quotes)[1]["gross"], 102400)
        self.assertEqual(payment["bucket"], "today")
        credit["lines"][1:2] = [dict(payment, count=1), dict(payment, count=23, bucket="future")]
        self.assertIn("提车当天 ￥44,900.00", self.run_cli())
        credit["lines"][1:3] = [dict(payment, count=1), dict(payment, count=1),
                               dict(payment, count=22, bucket="future")]
        self.check_pending("还款与提车日的先后矛盾")

    def test_dated_delivery_buckets_must_be_monotonic_and_agree_on_the_same_day(self):
        self.dated_offer()
        lines = self.quotes["credit"]["lines"]
        for first, second, last in (("future", "today", "today"), ("today", "today", "today"),
                                    ("paid_before", "today", "future"),
                                    ("future", "delivery_timing_unknown", "paid_before")):
            with self.subTest(buckets=(first, second, last)):
                lines[1]["bucket"], lines[2]["bucket"], lines[3]["bucket"] = first, second, last
                result = self.check_pending("还款与提车日的先后矛盾")
                self.assertIn("提车当天（已知小计） ￥42,400.00", result)
        lines[1]["bucket"], lines[2]["bucket"], lines[3]["bucket"] = "paid_before", "today", "today"
        self.assertIn("提车当天 ￥82,400.00", self.run_cli())

    def test_monthly_balloon_shares_its_final_installments_delivery_bucket(self):
        lines = self.quotes["credit"]["lines"]
        lines[5]["bucket"] = "today"
        self.check_pending("还款与提车日的先后矛盾")
        lines[4:5] = [dict(lines[4], count=23, bucket="paid_before"),
                      dict(lines[4], count=1, bucket="today")]
        self.assertIn("提车当天 ￥53,500.00", self.run_cli())

    def test_dated_down_payment_conflicts_only_with_same_day_future_installment(self):
        self.dated_offer()
        lines = self.quotes["credit"]["lines"]
        lines[0]["date"] = "2026-02-01"
        lines.append(dict(bucket="today", amount=200, date="2026-02-01"))
        lines.append(dict(bucket="delivery_timing_unknown", amount=300, date="2026-02-01"))
        result = self.check_pending("还款与提车日的先后矛盾")
        credit = compare(**self.quotes)[1]
        self.assertEqual((credit["today"], credit["future"], credit["delivery_timing_unknown"],
                          credit["gross"], credit["marked_repayments"]), (42600, 40000, 20300, 102900, 60000))
        self.assertIn("提车当天（已知小计） ￥42,600.00", result)
        self.assertIn("提车后（已知小计） ￥40,000.00", result)
        self.assertIn("与提车日的先后待核 ￥20,300.00", result)
        lines[1]["bucket"] = "today"
        credit = compare(**self.quotes)[1]
        self.assertFalse(credit["delivery_conflict"])
        self.assertEqual((credit["today"], credit["future"], credit["delivery_timing_unknown"],
                          credit["gross"]), (62600, 40000, 300, 102900))

    def test_cash_flow_dates_do_not_depend_on_fee_order_or_rebate_dates(self):
        self.dated_offer()
        lines = self.quotes["credit"]["lines"]
        lines[0]["date"] = "2026-01-15"
        lines.extend([dict(bucket="future", amount=200, date="2026-02-01"),
                      dict(bucket="paid_before", amount=100, date="2026-01-14"),
                      dict(bucket="today", amount=10, count=2, date="2026-01-15"),
                      dict(bucket="pending_trade_in", amount=500, date="2026-01-13"),
                      dict(bucket="received_rebate", amount=50, date="2026-01-14")])
        credit = compare(**self.quotes)[1]
        self.assertFalse(credit["delivery_conflict"])
        self.assertEqual((credit["paid_before"], credit["today"], credit["future"],
                          credit["gross"], credit["net_received"]), (100, 42420, 60200, 102720, 102670))
        self.assertIn("现金已核净支出较低", self.run_cli())

    def test_nonloan_dates_in_both_quotes_and_delivery_day_uniqueness(self):
        for side, prefix in (("cash", "全款"), ("credit", "分期")):
            for bucket, when in (("paid_before", "2026-01-04"), ("future", "2026-01-02"),
                                 ("today", "2026-01-04"), ("future", "2026-01-03")):
                with self.subTest(side=side, bucket=bucket, when=when):
                    self.monthly_offer()
                    lines = self.quotes[side]["lines"]
                    lines[0]["date"] = "2026-01-03"
                    lines.extend([dict(bucket=bucket, amount=700, date=when),
                                  dict(bucket="paid_before", amount=100, date="2025-12-20"),
                                  dict(bucket="today", amount=20)])
                    self.check_pending(prefix + "实付日期与提车日分栏矛盾")
                    result = summarize(self.quotes[side])
                    self.assertTrue(result["delivery_conflict"])
                    self.assertEqual((result["paid_before"], result["today"]), (100, 20))
                    self.assertEqual(result["delivery_timing_unknown"], lines[0]["amount"] + 700)
                    self.assertEqual(result["future"], 60000 if side == "credit" else 0)

    def test_payment_before_delivery_cannot_follow_a_later_payment_after_delivery(self):
        self.dated_offer()
        self.quotes["credit"]["lines"].append(dict(bucket="paid_before", amount=900, date="2026-02-02"))
        self.check_pending("还款与提车日的先后矛盾")
        credit = compare(**self.quotes)[1]
        self.assertEqual((credit["paid_before"], credit["today"], credit["future"],
                          credit["delivery_timing_unknown"]), (900, 42400, 40000, 20000))

    def test_dated_shortfall_checks_cents_after_including_balloon(self):
        self.dated_offer()
        self.quotes["credit"]["net_proceeds"] = "60000.01"
        self.quotes["loan_rate_estimate"]["net_proceeds"] = "60000.01"
        result = self.check_pending("还款合计比净放款少 ￥0.01")
        self.assertNotIn("复利年化", result)
        self.assertNotIn("独立尾款与单列还款不一致", result)

    def test_equal_totals_different_schedule_or_inverted_order(self):
        self.monthly_offer()
        self.assertIn("复利年化：5.09%", self.run_cli())
        self.quotes["loan_rate_estimate"]["monthly_payments"] = [2000] * 23 + [14000]
        result = self.check_pending("第1笔还款金额与报价不一致")
        self.assertIn("复利年化：4.28%", result)
        self.assertIn("最终融资成本待核", result)
        self.quotes["credit"]["lines"][1:2] = [
            {"bucket": "future", "amount": 14000, "loan_repayment": True},
            {"bucket": "future", "amount": 2000, "count": 23, "loan_repayment": True},
        ]
        self.check_pending("第1笔还款金额与报价不一致")
        self.quotes["loan_rate_estimate"]["monthly_payments"] = [3000] * 20
        self.check_pending("笔数与报价不一致")

    def test_equal_totals_different_dates_and_balloon_tags(self):
        self.dated_offer()
        result = self.run_cli()
        self.assertIn("现金已核净支出较低", result)
        self.assertNotIn("最终融资成本待核", result)
        plan = self.quotes["loan_rate_estimate"]["dated_payments"]
        plan[1]["date"] = "2026-06-01"
        self.check_pending("第2笔还款日期与报价不一致")
        plan[1]["date"] = "2026-07-01"
        del plan[2]["balloon"]
        self.check_pending("第3笔独立尾款标记与报价不一致")
        self.quotes["credit"]["balloon"] = 0
        self.check_pending("独立尾款与单列还款不一致")

    def test_missing_dates_or_loan_proceeds_do_not_create_a_final_rate(self):
        self.dated_offer()
        del self.quotes["credit"]["lines"][1]["date"]
        self.assertIn("最终融资成本待核", self.check_pending("还款日期待核"))
        del self.quotes["loan_rate_estimate"]["dated_payments"][0]["date"]
        self.assertNotIn("复利年化", self.check_pending("年化待核"))
        self.monthly_offer()
        del self.quotes["loan_rate_estimate"]["net_proceeds"]
        self.assertNotIn("复利年化", self.check_pending("年化待核"))
        self.quotes["loan_rate_estimate"]["net_proceeds"] = 57001
        self.check_pending("净放款与报价不一致")
        del self.quotes["loan_rate_estimate"]
        del self.quotes["credit"]["net_proceeds"]
        self.check_pending("净放款待核")

    def test_aggregate_unmarked_future_is_not_a_repayment_schedule(self):
        self.monthly_offer()
        credit = self.quotes["credit"]
        credit["lines"].append({"bucket": "future", "amount": 500})
        self.assertIn("现金已核净支出较低", self.run_cli())
        credit["lines"][1:3] = [{"bucket": "future", "amount": 60000}]
        result = self.check_pending("逐期还款尚未标记")
        self.assertIn("最终融资成本待核", result)

    def test_missing_balloon_terms_and_missing_purchase_hold_back_comparison(self):
        self.quotes["credit"]["lines"][5].pop("due_month")
        self.check_pending("付款时间待核")
        del self.quotes["credit"]["balloon"]
        self.check_pending("独立尾款是否另付待核")
        self.monthly_offer()
        self.quotes["cash"]["lines"][0].pop("role")
        self.check_pending("全款车款待核")

    def test_examples_stay_in_sync_and_handle_a_separate_balloon_once(self):
        sample = Path(__file__).resolve().parents[1] / "source/china-nev-guide/references/quote-comparison-example.json"
        self.assertEqual(json.loads(sample.read_text(encoding="utf-8")), self.quotes)
        credit = summarize(self.quotes["credit"])
        self.assertEqual((credit["marked_repayments"], credit["balloon_total"]), (77000, 17000))
        self.assertIn("现金已核净支出较低", self.run_cli())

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
        # Move the pending refund, not the financing schedule, to the cash offer.
        self.quotes["cash"]["lines"].append(self.quotes["credit"]["lines"].pop())
        self.quotes["cash"]["lines"][2]["amount"] = 111000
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
        self.assertIn("存在待报价金额，仅比较已知小计", result[-1])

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
        doc = (root / "source/china-nev-guide/references/quote-comparison.md").read_text(encoding="utf-8")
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
        doc = (root / "source/china-nev-guide/references/quote-comparison.md").read_text(encoding="utf-8")
        section = doc.split("## 五年分期", 1)[1].split("## 计划提前结清", 1)[0]
        for value in (result["future"], result["future"] - 150000, 150000 - 24 * 2500):
            self.assertIn(f"**{value:,.0f} 元**", section)

    def test_equal_repayment_totals_have_distinct_compounded_rates_when_the_last_payment_changes(self):
        for regular, last, expected, nominal in ((1900, 3100, "6.22%", "6.05%"),
                                                (2100, 900, "6.79%", "6.58%")):
            payments = [regular] * 11 + [last]
            self.assertEqual(sum(payments), 24000)
            self.monthly_offer()
            credit = self.quotes["credit"]
            credit.update(term_months=12, net_proceeds=23200)
            credit["lines"][1:2] = [
                dict(bucket="future", amount=regular, count=11, loan_repayment=True),
                dict(bucket="future", amount=last, loan_repayment=True),
            ]
            self.quotes["loan_rate_estimate"] = dict(net_proceeds=23200, monthly_payments=payments)
            result = self.run_cli()
            self.assertIn("复利年化：" + expected, result)
            self.assertNotIn(nominal, result)
            rate = effective_annual_rate(23200, payments)
            present = sum(payment / (1 + float(rate)) ** (i / 12)
                          for i, payment in enumerate(payments, 1))
            self.assertAlmostEqual(present, 23200, places=7)

    def test_packaged_effective_annual_rate_examples(self):
        root = Path(__file__).resolve().parents[1]
        doc = (root / "source/china-nev-guide/references/quote-comparison.md").read_text(encoding="utf-8")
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
        doc = (root / "source/china-nev-guide/references/quote-comparison.md").read_text(encoding="utf-8")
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
            "same_configuration": True,
            "cash": {"lines": [{"bucket": "today", "role": "purchase", "amount": 100000}], "unquoted": []},
            "credit": {"repayment_timing": "monthly", "term_months": 24, "balloon": 0, "lines": [
                {"bucket": "delivery_timing_unknown", "role": "down_payment", "amount": 52000},
                {"bucket": "delivery_timing_unknown", "amount": 2000},
                {"bucket": "future", "amount": 2000, "count": 24, "loan_repayment": True},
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
        self.quotes["credit"].pop("term_months", None)  # Independent 60-payment illustration.
        payments = [2500] * 24 + [2700] * 36
        self.quotes["loan_rate_estimate"] = {"net_proceeds": 148000, "monthly_payments": payments}
        result = self.run_cli()
        self.assertIn("复利年化：2.38%", result)
        self.assertIn("最终融资成本待核", next(line for line in result.splitlines() if "复利年化" in line))
        self.assertIn("贷款还款表合计 ￥157,200.00，分期报价的已标记贷款还款 ￥77,000.00", result)
        self.quotes["credit"]["lines"] = [{"bucket": "future", "amount": 157200}]
        self.assertNotIn("请核对独立尾款", self.run_cli())
        self.assertEqual(f"{effective_annual_rate(150000, payments):.2%}", "1.84%")
        self.assertEqual(effective_annual_rate(1200, [100] * 12), 0)
        self.assertLess(effective_annual_rate(1200, [90] * 12), 0)
        for proceeds, schedule in ((0, [100]), (100, []), (100, [0]), (100, [-1])):
            with self.subTest(proceeds=proceeds, schedule=schedule), self.assertRaises(ValueError):
                effective_annual_rate(proceeds, schedule)

    def test_dated_rate_uses_actual_days_and_rejects_ambiguous_input(self):
        self.quotes["credit"].pop("term_months", None)  # Independent two-payment illustration.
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
        doc = (root / "source/china-nev-guide/references/quote-comparison.md").read_text(encoding="utf-8")
        section = doc.split("### 首期延期或尾款另有日期", 1)[1].split("## 计划提前结清", 1)[0]
        schedule = [{"date": "2027-02-01", "amount": 30000},
                    {"date": "2027-06-01", "amount": 30000},
                    {"date": "2027-12-01", "amount": 45000}]
        rate = effective_annual_rate(100000, disbursement_date="2026-12-01", dated_payments=schedule)
        self.assertIn(f"**{rate:.2%}**", section)
        self.assertIn(f"**{sum(item['amount'] for item in schedule):,} 元**", section)
