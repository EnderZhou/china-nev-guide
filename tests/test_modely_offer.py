"""Offline tests using synthetic prices, dates and model codes."""

from contextlib import redirect_stdout
from datetime import datetime
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import modely_offer as my


def terms(down):
    return [f"首付￥{down} 起，可申请 1 至 5 年 0 息方案",
            f"首付￥{down} 起，可申请 5 年 0 息弹性方案，尾款金额￥38,700"]


def reward(comparator, amount):
    return {"condition_sets": [[dict(key="order_placed_date", comparator=comparator,
                                     value="11-nov-2030 00:00:00")],
                               [dict(key="model", comparator="CONTAINS_ANY", value="my")],
                               [dict(key="order_option_codes", comparator="DOES_NOT_CONTAIN_ALL", value="variant0")]],
            "outcome_sets": [dict(outcome_description="限时尾款立减", outcome_unit="cny", outcome=amount)]}


def design():
    options = {"seat5": dict(group="REAR_SEATS", name="五座版"),
               "seat6": dict(group="REAR_SEATS", name="六座版")}
    trims = {}
    for i, name in enumerate(reversed(my.NAMES)):
        code, price = f"variant{i}", 300100 + i
        options[code] = dict(code=code, name=name, group="TRIM", price=price, context=["configurator"],
                             pricing=[dict(type="base_plus_trim", context="CNY", value=price)])
        trims[code] = {"configurator": [dict(base_options=[code, "seat6" if name == my.L else "seat5"])]}
    rules = [reward("LESS_THAN", "7000"), reward("GREATER_THAN_OR_EQUAL_TO", "4500")]
    lex = dict(market="CN", product="my", active=True, options=options, sku=dict(trims=trims),
               rewards={"b2c": rules})
    loan = [dict(title="Model Y L：", details=terms("60,100")),
            dict(title="Model Y后轮驱动版、长续航后轮驱动版/全轮驱动版：", details=terms("39,100"))]
    return dict(DSServices={"Lexicon.my": lex}, financeProductDisclaimer={"loan": loan},
                unrelated="DO_NOT_EMIT")


WINDOW = ("活动条件：2030 年 11 月 11 日（含）至 2030 年 12 月 24 日（含）期间下单指定版本，"
          "并按订单中条款和条件于 12 月 24 日（含）前提车。")
FIVE = "<br />".join(my.FIVE)
DISCOUNT = f"""
<h2>Model 3, Model Y<br>限时尾款立减</h2>{WINDOW}计入订单总价
<h4>Model 3 限时尾款立减：¥10,000</h4><table><tr><td>Model 3</td></tr></table>
<h4>Model Y 限时尾款立减：¥4,500</h4><table><tr><td>{FIVE}<br>Model Y L</td></tr>
<tr><td>Model Y L 2025-09</td></tr></table>包括全新车、准新车、展车和试驾车。不包括认证二手车。
"""
FINANCE = f"""
<h2>Model 3, Model Y<br>限时金融特惠方案</h2>{WINDOW}符合申请资质的客户
<h4>Model Y 金融特惠方案</h4><table>
<tr><td>{FIVE}</td><td>① {'<br>② '.join(terms('39,100'))}</td></tr>
<tr><td>Model Y 后轮驱动版 2025-02</td><td>同上</td></tr>
<tr><td>Model Y L<br />Model Y L 2025-09</td><td>③ {'<br>④ '.join(terms('60,100'))}</td></tr>
</table>包括全新车、准新车和展车。不包括试驾车、认证二手车等已上牌车辆。实际审核结果为准。
<h2>其他活动</h2><h5>往期活动</h5><h4>Model Y 限时尾款立减：¥7,000</h4>
"""


def components():
    """Model Y portions of the two activities, with synthetic IDs, terms and amounts."""
    def block(tag, data):
        return (f'<script type="application/json" data-info="react-data-tesla{tag}">'
                + json.dumps({"data": data}, ensure_ascii=False) + '</script>')

    def rich(i, text):
        return block(f"-rich-text-{i}", {"text": text})

    def table(i, headers, rows):
        return block(f"_simple_table_{i}_{i}", dict(
            element_id=f"tesla-simple-table-{i}", number_of_columns=len(headers),
            headers=[dict(header=x) for x in headers],
            rows=[dict(cells=[dict(text=f"<span>{x}</span>") for x in row]) for row in rows],
            footnote={"footer": "* 包括全新车、准新车和展车。不包括试驾车、认证二手车等已上牌车辆或任何其他未明确纳入本活动的车辆。"}))

    return "".join([
        rich(1001, "<h2>Model 3, Model Y<br />限时尾款立减</h2><p>" + WINDOW + "计入订单总价</p>"),
        rich(1002, "<h4>Model Y 限时尾款立减：¥4,500</h4>"),
        table(1003, ["适用车型*"], [[FIVE + "<br /> Model Y L"], ["Model Y L 2025-09"]]),
        rich(1004, "<h2>Model 3, Model Y<br />限时金融特惠方案</h2><p>" + WINDOW + "符合申请资质的客户</p>"),
        rich(1005, "<h4>Model Y 金融特惠方案</h4>"),
        table(1006, ["Model Y 适用车型<sup>*</sup>", "金融特惠方案"],
              [[FIVE, "①" + "<br />②".join(terms("39,100"))],
               ["Model Y 后轮驱动版 2025-02", "同上"],
               ["Model Y L<br />Model Y L 2025-09", "③" + "<br />④".join(terms("60,100"))]]),
        rich(1007, "<p>实际审核结果为准。</p>"),
        rich(1008, "<h2>其他活动</h2><h4>Model Y 限时尾款立减：¥7,000</h4>"),
    ])


class ModelYTests(unittest.TestCase):
    def setUp(self):
        self.data = design()
        self.lex = self.data["DSServices"]["Lexicon.my"]
        self.promo = DISCOUNT + FINANCE
        self.time = datetime.fromisoformat("2030-11-11T00:00:00+08:00")
        clock = patch.object(my, "now_cn", side_effect=lambda: self.time)
        client = patch.object(my, "urlopen", side_effect=self.respond)
        clock.start()
        self.mock = client.start()
        self.addCleanup(client.stop)
        self.addCleanup(clock.stop)

    def respond(self, request, timeout):
        self.assertEqual(request.get_header("Cache-control"), "no-cache")
        address = request.full_url
        if address == my.DESIGN:
            html = "<script>const state = " + json.dumps(self.data) + ";</script>"
        else:
            self.assertEqual(address, my.PROMO)
            html = self.promo
        if isinstance(html, Exception):
            raise html
        response = BytesIO(html.encode())
        response.geturl = lambda: address
        return response

    def run_cli(self, down=None, status=0, *, order=None, delivery=None):
        args = [] if down is None else ["--down", str(down)]
        for option, value in (("--order", order), ("--delivery", delivery)):
            if value is not None:
                args.extend((option, value))
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(my.main(args), status)
        line = out.getvalue()
        self.assertEqual(len(line.splitlines()), 1)
        self.assertEqual(line.count('"checked_at"'), 1)
        self.assertNotIn("DO_NOT_EMIT", line)
        return json.loads(line)

    def test_fresh_both_pages_seat_matching_and_conditional_down_payment(self):
        first = self.run_cli()
        self.assertNotIn("estimate", first)
        self.assertEqual(first["source"], my.DESIGN)
        self.assertEqual(first["promo"]["source"], my.PROMO)
        self.assertIsNotNone(datetime.fromisoformat(first["checked_at"]).tzinfo)
        self.assertEqual(first["trims"][my.L], {"seats": 6, "price_yuan": 300101})
        self.assertEqual(first["trims"][my.PERFORMANCE]["seats"], 5)
        finance = first["promo"]["finance"]
        self.assertEqual(finance["order_start"], "2030-11-11")
        self.assertEqual(finance["delivery_by"], "2030-12-24")
        self.assertEqual(finance["five_seat"]["min_down_yuan"], 39100)
        self.assertEqual(finance["model_y_l"]["flexible_balloon_yuan"], 38700)
        self.assertEqual(finance["not_listed"], [my.PERFORMANCE])
        self.assertEqual(first["promo"]["discount"]["amount_yuan"], 4500)
        self.assertEqual(self.run_cli(40000)["estimate"]["shortfall_yuan"], 20100)
        self.assertEqual(self.run_cli(70000)["estimate"]["shortfall_yuan"], 0)
        self.assertCountEqual([call.args[0].full_url for call in self.mock.call_args_list],
                              [my.DESIGN, my.PROMO] * 3)

    def test_down_payment_and_balloon_are_separate_even_below_minimum(self):
        terms = self.run_cli(40000)["estimate"]
        self.assertEqual(terms["margin_yuan"], -20100)
        for fact in ("差 20,100 元", "39,100 元是首付", "38,700 元是到期尾款", "4,500 元立减计入订单总价"):
            self.assertIn(fact, terms["explanation"])
        self.assertIn("刚好达到门槛", self.run_cli(60100)["estimate"]["explanation"])
        report = self.run_cli(60200)
        self.assertIn("比门槛多 100 元", report["estimate"]["explanation"])
        self.assertIn("只写月份", report["interpretation"])

    def test_readable_trims_are_not_all_discount_eligible(self):
        ok = self.run_cli(40000)
        self.assertIn(my.PERFORMANCE, ok["trims"])
        self.assertNotIn(my.PERFORMANCE, ok["promo"]["discount"]["trims"])
        self.assertIn("立减表未列" + my.PERFORMANCE, ok["interpretation"])
        self.promo = my.HTTPError(my.PROMO, 403, "DO_NOT_EMIT", {}, None)
        unknown = self.run_cli(40000, 1)
        self.assertIn("另有" + my.PERFORMANCE, unknown["interpretation"])
        self.assertNotIn("立减表未列", unknown["interpretation"])
        self.assertNotIn("estimate", unknown)

    def test_component_tables_use_their_own_current_footnotes_and_loan(self):
        before = self.run_cli(40000)
        self.assertIn("展车和试驾车", before["promo"]["discount"]["scope"])
        self.promo = components()
        now = self.run_cli(40000)
        self.assertEqual(now["estimate"]["shortfall_yuan"], 20100)
        self.assertEqual(now["promo"]["discount"]["amount_yuan"], 4500)
        self.assertEqual(now["promo"]["finance"], before["promo"]["finance"])
        self.assertRegex(now["promo"]["discount"]["scope"], "不(?:包括|含)试驾车")
        self.assertNotIn("展车和试驾车", now["promo"]["discount"]["scope"])

    def test_component_tables_reject_mismatches_and_incomplete_or_ambiguous_sources(self):
        source = components()
        for bad in (source * 2, source + DISCOUNT + FINANCE,
                    source.replace('data-info="react-data-tesla_simple_table_1003_', 'data-info="unknown_1003_'),
                    source.replace("Model Y 适用车型<sup>*</sup>", "Model 3 适用车型"),
                    source.replace('"number_of_columns": 2', '"number_of_columns": 1'),
                    source.replace("不包括试驾车", "包括试驾车", 1),
                    source.replace("60,100", "49,900"), source.replace("¥4,500", "¥7,500"),
                    source.replace("（含）前提车", "前提车"), source.replace("实际审核结果为准", "")):
            with self.subTest(start=bad[:50]):
                self.promo = bad
                result = self.run_cli(40000, 1)
                self.assertNotIn("estimate", result)
                self.assertNotIn("design_only", result)

    def test_negative_or_restricted_discount_cannot_authorize_an_estimate(self):
        for phrase in ("不计入订单总价", "不再计入订单总价", "计入订单总价。活动已提前终止。",
                       "计入订单总价。Model Y L 不参与本活动。", "计入订单总价。仅限通过银行审批的贷款购车客户。"):
            with self.subTest(phrase=phrase):
                self.promo = components().replace("计入订单总价", phrase)
                result = self.run_cli(70000, 1)
                self.assertNotIn("estimate", result)
                self.assertEqual(result["promo"]["discount"]["status"], "unverified")
                self.assertEqual(result["promo"]["finance"]["status"], "ok")

    def test_positive_order_action_required_in_each_window(self):
        for phrase in ("期间暂停下单", "期间仅接受预约", "期间暂不接受下单", "期间取消下单"):
            with self.subTest(phrase=phrase):
                self.promo = DISCOUNT + FINANCE.replace("期间下单", phrase).replace("符合申请", "下单后符合申请")
                result = self.run_cli(70000, 1)
                self.assertNotIn("estimate", result)
                self.assertEqual(result["promo"]["finance"]["status"], "unverified")
                self.assertEqual(result["promo"]["discount"]["status"], "ok")

    def test_separate_participation_instructions_must_specify_how_to_order(self):
        source = components().replace("期间下单指定版本", "期间指定版本", 1).replace(
            "计入订单总价", "参与方式：在官网定制车或现车购买页面下单，符合条件则「限时尾款立减」金额会直接体现并计入订单总价。")
        self.promo = source
        self.assertIn("estimate", self.run_cli(70000))
        self.promo = source.replace("购买页面下单", "购买页面暂缓下单")
        self.assertNotIn("estimate", self.run_cli(70000, 1))

    def test_separate_model3_note_does_not_change_modely_eligibility(self):
        self.promo = DISCOUNT.replace("<td>Model 3</td>", "<td>Model 3 不参与本活动。仅限置换。 </td>") + FINANCE
        self.assertIn("estimate", self.run_cli(70000))

    def test_reward_scope_rejects_extra_or_contradictory_eligibility(self):
        groups = self.lex["rewards"]["b2c"][1]["condition_sets"]
        for key, op, value in (("model", "DOES_NOT_CONTAIN_ANY", "my"), ("is_enterprise", "EQUAL_TO", "true"),
                               ("requires_loan", "EQUAL_TO", "true"), ("license_status", "EQUAL_TO", "true"),
                               ("version_date", "GREATER_THAN_OR_EQUAL_TO", "2031-03-01T00:00:00Z")):
            with self.subTest(key=key):
                groups.append([dict(key=key, comparator=op, value=value)])
                result = self.run_cli(70000, 1)
                self.assertEqual(result["promo"]["finance"]["status"], "ok")
                self.assertNotIn("estimate", result)
                groups.pop()

    def test_reward_version_range_and_group_structure(self):
        groups = self.lex["rewards"]["b2c"][1]["condition_sets"]
        groups.append([dict(key="is_enterprise", comparator="EQUAL_TO", value="false")])
        groups.append([dict(key="version_date", comparator="GREATER_THAN_OR_EQUAL_TO", value="2030-10-01T00:00:00Z"),
                       dict(key="version_date", comparator="LESS_THAN", value="2030-12-03T00:00:00Z")])
        self.assertIn("estimate", self.run_cli(70000))
        groups[-1][1]["value"] = "2030-11-10T00:00:00Z"
        self.assertNotIn("estimate", self.run_cli(70000, 1))
        groups.pop()
        groups[1].extend(groups.pop())
        self.assertNotIn("estimate", self.run_cli(70000, 1))

    def test_components_do_not_consume_hidden_prior_or_unrelated_scripts(self):
        self.promo = ('<!--' + components().replace("¥4,500", "¥2,500") + '-->'
                      + '<script type="application/json">{"data":{"text":"<h2>other</h2>"}}</script>'
                      + components())
        self.assertEqual(self.run_cli()["promo"]["discount"]["amount_yuan"], 4500)
        self.time = datetime.fromisoformat("2030-12-25T00:00:00+08:00")
        self.assertNotIn("estimate", self.run_cli(40000, 1))

    def test_inventory_switch_requires_current_amount_and_excludes_registered_vehicles(self):
        self.promo = components()
        self.time = datetime.fromisoformat("2030-12-19T10:00:00+08:00")
        rules = self.lex["rewards"]["b2c"]
        def add(rule, key, comparator, value):
            rule["condition_sets"].append([dict(key=key, comparator=comparator, value=value)])

        add(rules[-1], "order_sale_type", "EQUAL_TO", "order")
        pivot = "16-dec-2030 04:00:00"
        old = reward("GREATER_THAN_OR_EQUAL_TO", "4500")
        current = reward("GREATER_THAN_OR_EQUAL_TO", "4500")
        current["condition_sets"][0][0]["value"] = pivot
        for r in old, current:
            r["condition_sets"][2][0].update(comparator="DOES_NOT_CONTAIN_ANY", value="variant0,legacy")
            add(r, "order_sale_type", "EQUAL_TO", "inventory")
        add(old, "order_placed_date", "LESS_THAN", pivot)
        add(current, "license_status", "NOT_EQUAL_TO", "true")
        rules.extend([old, current])
        self.assertEqual(self.run_cli()["promo"]["discount"]["amount_yuan"], 4500)
        for key, target, changed in [
                ("outcome", current["outcome_sets"][0], "7500"),
                ("value", current["condition_sets"][0][0], "16-dec-2030 04:00:01"),
                ("value", old["condition_sets"][-1][0], "16-dec-2030 04:00:01"),
                ("value", current["condition_sets"][2][0], "variant0,variant1"),
                ("value", current["condition_sets"][2][0], "legacy"),
                ("value", current["condition_sets"][-1][0], "false")]:
            with self.subTest(value=changed), patch.dict(target, {key: changed}):
                result = self.run_cli(40000, 1)
                self.assertEqual(result["promo"]["discount"]["status"], "unverified")
                self.assertNotIn("estimate", result)

    def test_month_precision_and_next_period_are_separate(self):
        result = self.run_cli(40000, order="2030-11", delivery="2031-01")
        timing = result["answer_checks"]["timing"]
        self.assertEqual(timing["order"], "2030-11")
        self.assertEqual(timing["delivery"], "2031-01")
        for key in ("discount", "finance"):
            self.assertEqual(timing[key]["order"], "partial")
            self.assertEqual(timing[key]["delivery"], "outside")
            self.assertEqual(timing[key]["result"], "excluded")
            self.assertIn("本期不适用", timing[key]["message"])
            self.assertNotIn("本期待核", timing[key]["message"])
        self.assertIn("同享", result["answer_checks"]["payment"])

    def test_exact_delivery_boundary_partial_month_and_leap_day(self):
        for delivery, expected in [("2030-12-24", "within"), ("2030-12-25", "excluded"),
                                   ("2030-12", "clarify"), (None, "clarify")]:
            timing = self.run_cli(order="2030-12-02", delivery=delivery)["answer_checks"]["timing"]
            self.assertEqual(timing["discount"]["result"], expected)
        self.assertEqual(my.date_range("2032-02")[1].day, 29)
        self.assertEqual(my.date_range("2031-02")[1].day, 28)
        for invalid in ("2030-02-29", "2030-13", "20300201", "2030-1", "2030-07-01Z"):
            with self.assertRaises(ValueError):
                my.date_range(invalid)

    def test_different_component_windows_and_irreconcilable_dates(self):
        self.promo = DISCOUNT + FINANCE.replace("12 月 24 日（含）前提车", "12 月 19 日（含）前提车")
        timing = self.run_cli(order="2030-11-26", delivery="2030-12-20")["answer_checks"]["timing"]
        self.assertEqual(timing["discount"]["result"], "within")
        self.assertEqual(timing["finance"]["result"], "excluded")
        reversed_dates = self.run_cli(order="2030-12", delivery="2030-11")["answer_checks"]["timing"]
        self.assertEqual(reversed_dates["finance"]["result"], "conflict")
        self.assertEqual(reversed_dates["discount"]["result"], "conflict")

    def test_no_new_dates_when_original_is_missing_or_disputed(self):
        self.promo = DISCOUNT.replace("计入订单总价", "不计入订单总价") + FINANCE
        timing = self.run_cli(status=1, order="2030-12-02", delivery="2030-12-19")["answer_checks"]["timing"]
        self.assertEqual(timing["finance"]["result"], "within")
        self.assertEqual(timing["discount"]["result"], "unverified")
        self.promo = my.HTTPError(my.PROMO, 403, "DO_NOT_EMIT", {}, None)
        fallback = self.run_cli(status=1, delivery="2031-01")["answer_checks"]
        self.assertEqual(fallback["timing"]["finance"]["result"], "unverified")
        self.assertNotIn("2030-12-24", str(fallback))
        self.assertIn("搜索摘要", fallback["dates"])

    def test_order_discount_cannot_establish_loan_amount(self):
        for down in (60099, 60100, 60101):
            result = self.run_cli(down)
            self.assertIn("贷款本金", result["answer_checks"]["payment"])
            self.assertIn("同一订单", result["answer_checks"]["payment"])
            self.assertEqual(result["estimate"]["margin_yuan"], down - 60100)
            self.assertEqual(result["estimate"]["shortfall_yuan"], max(0, 60100 - down))
            self.assertEqual(result["estimate"]["minimum_met"], down >= 60100)
            self.assertIn("不抵首付", result["estimate"]["explanation"])
        self.promo = my.HTTPError(my.PROMO, 403, "DO_NOT_EMIT", {}, None)
        partial = self.run_cli(60099, 1)
        self.assertNotIn("estimate", partial)
        self.assertIn("贷款本金", partial["answer_checks"]["payment"])
        self.assertIn("净放款", partial["design_only"]["comparison"])
        self.assertNotIn("minimum_met", partial["design_only"])

    def test_next_step_preserves_the_actual_cash_limit(self):
        for amount in (0, 52700, 60099, 60100, 60300):
            notes = self.run_cli(amount, order="2030-11-20", delivery="2030-12-18")["answer_checks"]
            step = notes["next_step"]
            if amount < 60100:
                self.assertEqual(step["state"], "short")
                self.assertIn("补足", step["advice"])
                self.assertIn("其他方案", step["advice"])
                self.assertIn("60,100", step["advice"])
                self.assertNotIn(f"按{amount:,}元", step["advice"].replace(" ", ""))
            else:
                self.assertEqual(step["state"], "verify_order")
                self.assertIn("审批", step["advice"])
        self.assertNotIn("next_step", self.run_cli()["answer_checks"])

    def test_excluded_loan_dates_take_precedence_over_correcting_cash(self):
        self.promo = DISCOUNT + FINANCE.replace("12 月 24 日（含）前提车", "12 月 19 日（含）前提车")
        def state(order, delivery):
            return self.run_cli(50000, order=order, delivery=delivery)["answer_checks"]["next_step"]["state"]
        self.assertEqual(state("2030-11-22", "2030-12-20"), "excluded")
        self.assertEqual(state("2030-12-20", "2030-12-19"), "conflict")
        self.assertEqual(state("2030-11-22", "2030-12-19"), "short")
        self.assertEqual(self.run_cli(60100)["answer_checks"]["next_step"]["state"], "clarify")

    def test_financing_advice_does_not_authorize_a_plan_from_design_only(self):
        self.promo = my.HTTPError(my.PROMO, 403, "DO_NOT_EMIT", {}, None)
        for amount in (50000, 70100):
            step = self.run_cli(amount, 1)["answer_checks"]["next_step"]
            self.assertEqual(step["state"], "unverified")
            self.assertNotIn("60,100", step["advice"])
            for phrase in ("当轮", "原文", "不足", "其他方案"):
                self.assertIn(phrase, step["advice"])

    def test_answer_checks_survive_missing_page_without_reusing_dates(self):
        notes = self.run_cli(40000)["answer_checks"]
        for key in ("finance", "discount"):
            self.assertIn("2030-12-24，均含当天", notes[key])
        self.promo = my.HTTPError(my.PROMO, 403, "DO_NOT_EMIT", {}, None)
        checks = self.run_cli(60000, 1)["answer_checks"]
        self.assertEqual(set(checks), {"payment", "dates", "next_step"})
        self.assertIn("末期金额须看书面还款表", checks["payment"])
        self.assertNotIn("2030", str(checks))

    def test_unreachable_promo_keeps_only_this_designs_matching_loan_rows(self):
        self.promo = my.HTTPError(my.PROMO, 403, "DO_NOT_EMIT", {}, None)
        self.data["financeProductDisclaimer"]["loan"].reverse()
        result = self.run_cli(40000, 1)
        self.assertEqual(result["status"], "unverified")
        self.assertNotIn("estimate", result)
        single = result["design_only"]
        self.assertEqual(single["source"], my.DESIGN)
        self.assertEqual(single["status"], "unverified")
        for phrase in ("六座 Model Y L 首付 60,100", "六座 5年弹性零息列尾款 38,700",
                       "六座常规 1至5年零息未列", "五座三款的 39,100 元是首付"):
            self.assertIn(phrase, single["comparison"])
        self.assertNotIn("delivery_by", single)
        self.data["financeProductDisclaimer"]["loan"][1]["title"] = "Model Y L 旧版："
        self.assertNotIn("design_only", self.run_cli(40000, 1))

    def test_readable_but_inconsistent_promo_cannot_use_design_fallback(self):
        for bad in (FINANCE.replace("60,100", "50,100"), FINANCE * 2,
                    FINANCE.replace("12 月 24 日", "11 月 10 日"), "<p>暂不可用</p>"):
            self.promo = DISCOUNT + bad
            result = self.run_cli(40000, 1)
            self.assertNotIn("estimate", result)
            self.assertNotIn("design_only", result)

    def test_date_boundaries_and_missing_delivery(self):
        self.time = datetime.fromisoformat("2030-12-24T23:59:59+08:00")
        self.run_cli()
        self.promo = DISCOUNT + FINANCE.replace("（含）前提车", "前提车")
        self.assertEqual(self.run_cli(status=1)["promo"]["finance"]["status"], "unverified")
        self.promo = DISCOUNT + FINANCE
        for day in ("2030-11-10", "2030-12-25"):
            self.time = datetime.fromisoformat(day + "T12:00:00+08:00")
            self.assertNotIn("estimate", self.run_cli(40000, 1))

    def test_discount_mismatch_legacy_amount_and_duplicate_campaign(self):
        for changed in (DISCOUNT.replace("4,500", "7,000"), DISCOUNT * 2,
                        DISCOUNT.replace("<br>Model Y L", ""), DISCOUNT.replace("不包括", "包括"),
                        DISCOUNT.replace("包括全新车", "不包括全新车")):
            self.promo = changed + FINANCE
            result = self.run_cli(40000, 1)
            self.assertEqual(result["promo"]["finance"]["status"], "ok")
            self.assertEqual(result["promo"]["discount"]["status"], "unverified")
            self.assertNotIn("estimate", result)
        self.promo = DISCOUNT + FINANCE
        self.lex["rewards"]["b2c"].append(reward("GREATER_THAN_OR_EQUAL_TO", "7000"))
        self.assertNotIn("amount_yuan", self.run_cli(status=1)["promo"]["discount"])

    def test_design_conflicting_exclusion_or_repeated_key(self):
        self.lex["rewards"]["b2c"][1]["condition_sets"][2][0]["value"] = "variant1"
        self.assertEqual(self.run_cli(status=1)["promo"]["discount"]["status"], "unverified")
        with self.assertRaises(ValueError):
            my.field('{"DSServices": {"price": 30, "price": 31}}', "DSServices")

    def test_finance_disagreement_or_only_older_l_listing(self):
        for changed in (FINANCE.replace("60,100", "39,100"), FINANCE.replace("38,700", "39,100"),
                        FINANCE.replace("Model Y L<br />", ""), FINANCE.replace("不包括试驾车", "包括试驾车"),
                        FINANCE.replace(my.FIVE[0], my.PERFORMANCE)):
            self.promo = DISCOUNT + changed
            result = self.run_cli(40000, 1)
            self.assertEqual(result["promo"]["finance"]["status"], "unverified")
            self.assertEqual(result["promo"]["discount"]["status"], "ok")
            self.assertNotIn("estimate", result)

    def test_once_only_retry_does_not_refetch_successful_or_conflicting_page(self):
        attempted = []

        def interrupted(request, timeout):
            attempted.append(request.full_url)
            if request.full_url == my.PROMO and attempted.count(my.PROMO) == 1:
                raise TimeoutError
            return self.respond(request, timeout)

        self.mock.side_effect = interrupted
        self.assertEqual(self.run_cli(40000)["promo"]["status"], "ok")
        self.assertCountEqual(attempted, [my.DESIGN, my.PROMO, my.PROMO])
        self.promo = DISCOUNT.replace("4,500", "7,000") + FINANCE
        self.assertEqual(self.run_cli(status=1)["promo"]["discount"]["status"], "unverified")
        self.assertEqual(attempted.count(my.PROMO), 3)

    def test_http_refusal_is_not_a_conflicting_offer_or_a_reason_to_retry(self):
        self.promo = my.HTTPError(my.PROMO, 403, "DO_NOT_EMIT", {}, None)
        report = self.run_cli(40000, 1)
        self.assertIn("HTTP 403", report["reason"])
        self.assertEqual(report["promo"]["reason"], report["reason"])
        self.assertEqual(report["trims"][my.L]["seats"], 6)
        self.assertNotIn("estimate", report)
        self.assertCountEqual([c.args[0].full_url for c in self.mock.call_args_list], [my.DESIGN, my.PROMO])
        self.assertIn("追问", report["interpretation"])

    def test_design_failure_does_not_infer_price_from_promo(self):
        respond = self.respond

        def restricted(request, timeout):
            if request.full_url == my.DESIGN:
                raise my.HTTPError(my.DESIGN, 403, "DO_NOT_EMIT", {}, None)
            return respond(request, timeout)

        self.mock.side_effect = restricted
        report = self.run_cli(60000, 1)
        self.assertIn("选配页读取失败（HTTP 403）", report["reason"])
        self.assertFalse(report["trims"])
        self.assertNotIn("estimate", report)

    def test_missing_promotions_preserve_verified_trims(self):
        for body in (TimeoutError(), "", f"<!-- {DISCOUNT + FINANCE} -->"):
            self.promo = body
            result = self.run_cli(40000, 1)
            self.assertEqual(result["trims"][my.L]["seats"], 6)
            self.assertEqual(result["promo"]["status"], "unverified")
            self.assertNotIn("estimate", result)

    def test_wrong_market_ambiguity_or_seat_mismatch(self):
        option = self.lex["options"]["variant1"]
        for obj, key, value in ((self.lex, "market", "US"), (option, "price", 1),
                                (option, "name", my.FIVE[0]), (self.lex["options"]["seat6"], "name", "五座版")):
            original = obj[key]
            obj[key] = value
            self.assertEqual(self.run_cli(status=1)["trims"], {})
            obj[key] = original
