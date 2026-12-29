import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from session_review import DESIGN, HOMES, L, NAMES, PAGES, PROMO, T1_URL, inspect_turns


class SessionReviewTests(unittest.TestCase):
    def market_turn(self, data, options, *, context=None, inputs=None, start=900, code=0, answer_text=""):
        user, call, result, answer, end = self.events
        command = "cd /china-nev-guide-workbuddy/skills/china-nev-guide && python -X utf8 scripts/market_seats.py "
        call = dict(call, timestamp=start, arguments=dict(command=command + options))
        output = "Stdout: " + json.dumps(data) + "\nExit Code: " + str(code)
        result = dict(result, output=dict(text=output))
        answer = dict(answer, content=[dict(type="output_text", text=answer_text)])
        cases = [dict(self.cases[0], context=context or dict(budget_yuan=90001, allowed_seats=[6, 7]))]
        return inspect_turns([user, call, result, answer, end], cases, inputs=inputs)[0]

    def test_market_minimum_does_not_replace_an_explicit_seat_set(self):
        from test_market_seats import check, hua, jet
        report = check({**hua(), **jet()}, min_seats=6)
        report["checked_at"] = "1970-01-01T00:00:01+00:00"
        options = "--budget 90001 --min-seats 6"
        turn = self.market_turn(report, options, answer_text="按表列价初筛。")
        self.assertFalse(turn["readers"] or turn.get("partial_readers"))
        self.assertIn("minimum_instead_of_set", turn["family_hints"])
        def inspect(data=report, flags=options, **kwargs):
            return self.market_turn(data, flags, answer_text="按表列价初筛。", **kwargs)

        right = inspect(context=dict(budget_yuan=90001, min_seats=6))
        self.assertTrue(right["readers"])
        for other in (right, inspect(code=1), inspect(flags=options.replace("90001", "90000")),
                      inspect(dict(report, checked_at="1970-01-01T00:00:04+00:00"))):
            self.assertNotIn("minimum_instead_of_set", other.get("family_hints", []))

    def test_market_decision_cannot_disagree_with_its_columns(self):
        from test_market_seats import check, hua, jet
        report = check({**hua(), **jet()}, allowed_seats=[6, 7])
        report["checked_at"] = "1970-01-01T00:00:01+00:00"
        options = "--budget 90001 --allowed-seats 6 7"
        row, = self.market_turn(report, options)["readers"]
        self.assertTrue(row["decision_checked"])
        self.assertFalse(self.market_turn(dict(report, seat_scope="至少6座"), options)["readers"])
        report["verified"]["山海L7 PLUS"]["decision"]["conclusion"] = "全部超预算"
        self.assertFalse(self.market_turn(report, options)["readers"])
        for item in report["verified"].values():
            item.pop("decision")
        self.assertFalse(self.market_turn(report, options)["readers"][0]["decision_checked"])

    def test_haishi_config_receipt_requires_current_price_source_and_matching_rows(self):
        from test_review_byd_config import fixture, inspect, order, order_rows
        from review_byd_config import compare
        from review_batch import haishi_summary
        from plan_checks import digest
        config, fields = inspect(fixture()), order(order_rows())
        for obj in (config, fields["model"], fields["price"]):
            obj["checked_at"] = "1970-01-01T00:00:01+00:00"
        doc = compare(config, fields)
        inputs = {"haishi.config": digest([config["source"], haishi_summary(config, fields)["sha256"]])}

        def observe(extra=""):
            user, call, result, answer, end = self.events
            command = "python -X utf8 /.workbuddy/skills/china-nev-guide/scripts/review_byd_config.py" + extra
            call = dict(call, arguments=dict(command=command))
            output = "Stdout: " + json.dumps(doc) + chr(10) + "Exit Code: 0"
            result = dict(result, output=dict(text=output))
            return inspect_turns([user, call, result, answer, end], self.cases, inputs=inputs)[0]["readers"]

        row, = observe()
        self.assertTrue(row["matches_input"])
        self.assertEqual(row["surcharge_yuan"], 8300)
        self.assertFalse(observe(" | head"))
        doc["comparison"]["605领航版"]["option"]["attrId"] = "changed"
        self.assertFalse(observe())
        doc = compare(config, fields)
        doc["order"]["model"]["checked_at"] = "2000-01-01T00:00:01+00:00"
        self.assertFalse(observe())

    def test_visible_budget_uses_current_product_and_compares_each_quoted_price(self):
        from session_review import visible_budget_hints
        context = dict(budget_yuan=155000, order_rows={"8": ["A", "B"]})
        rows = {"8": [dict(attrId="A", yuan=145500, starting_price=False),
                      dict(attrId="B", yuan=155001, starting_price=True)]}
        a = "普通 14.55 万元，余 9500 元。"
        b = "选装 155,001 元起，至少差 1 元。"
        self.assertFalse(visible_budget_hints(a + b, context, rows))
        self.assertEqual(visible_budget_hints(a + b, context, {"9": rows["8"]}), ["comparison_row_missing"])
        for bad in ("普通 145500 元。", "普通 145500 元，差 9500 元。", "普通 145500 元，余 9501 元。",
                    "普通 145500 元。[确认](https://example.com/余9500元)"):
            self.assertIn("visible_balance_missing", visible_budget_hints(bad + b, context, rows))
        self.assertEqual(visible_budget_hints(b, context, rows), ["visible_price_missing"])
        self.assertEqual(visible_budget_hints(a + b.replace("至少", ""), context, rows),
                         ["visible_starting_qualifier_missing"])

    def test_visible_price_equality_and_unknown_context(self):
        from session_review import visible_budget_hints
        context = dict(budget_yuan=169900, order_rows={"A": ["ID"]})
        rows = {"A": [dict(attrId="ID", yuan=169900, starting_price=True)]}
        self.assertFalse(visible_budget_hints("16.99万起，刚到起价。", context, rows))
        self.assertIn("visible_balance_missing", visible_budget_hints("16.99万起。", context, rows))
        self.assertFalse(visible_budget_hints("", {}, rows))

    def test_selected_g50_scope_also_applies_to_closing_advice(self):
        from session_review import g50_extra_trims
        selected = ["舒适版", "奢享版"]
        self.assertFalse(g50_extra_trims("舒适版、奢享版均待核。", selected))
        self.assertFalse(g50_extra_trims("领航版也有七座。", []))
        self.assertTrue(g50_extra_trims("两款价格待核。最后也可看看行政版。", selected))

    def test_g50_selected_trims_must_match_command_context_and_visible_rows(self):
        import g50_config as g
        from test_g50_config import fixture
        from session_review import g50_observation
        sheets, pages, data = fixture()
        pages[g.API] = json.dumps(dict(status=1, data=data)).encode()
        only = ["舒适版", "奢享版"]
        with patch.object(g, "SHEETS", sheets), patch.object(g, "fetch", side_effect=pages.get):
            doc = g.check(162001, only=only)
            ctx = dict(budget_yuan=162001, min_seats=7, only_trims=only[::-1])
            cmd = "python -X utf8 scripts/g50_config.py --only 舒适版 --budget=162001 --only 奢享版"
            def valid(command, context=ctx, report=doc):
                found = g50_observation(command, report, context)
                return bool(found and found[1][0]["status"] == "ok")
            self.assertTrue(valid(cmd))
            self.assertFalse(valid(cmd, dict(budget_yuan=162001)))
            self.assertFalse(valid(cmd, report=g.check(162001)))
            self.assertFalse(valid(cmd, report=dict(doc, only=only[::-1])))
            for command in (cmd + " | tail", cmd + " --budget 162001", cmd + " --only 奢享版",
                            cmd.replace("162001", "162000"), cmd.replace("舒适版", "领航版"),
                            cmd.replace("--only 舒适版", ""), cmd.replace("舒适版", "奢享版")):
                self.assertFalse(valid(command))

    def test_g50_budget_must_match_the_question_and_four_verified_rows(self):
        import g50_config as g
        from test_g50_config import fixture
        from plan_checks import digest
        from review_batch import g50_summary
        sheets, pages, data = fixture()
        pages[g.API] = json.dumps(dict(status=1, data=data)).encode()
        with patch.object(g, "SHEETS", sheets), patch.object(g, "fetch", side_effect=pages.get):
            doc = g.check(130001)
            doc["checked_at"] = "1970-01-01T00:00:01+00:00"
            summary = g50_summary(doc)
            inputs = {"g50.config": digest([g.SOURCE, summary["sha256"]])}

            def inspect(amount):
                user, call, result, answer, end = self.events
                command = f"python /.workbuddy/skills/china-nev-guide/scripts/g50_config.py --budget {amount}"
                call = dict(call, arguments={"command": command})
                result = dict(result, output={"text": "Stdout: " + json.dumps(doc) + chr(10) + "Exit Code: 0"})
                cases = [dict(self.cases[0], context=dict(budget_yuan=130001, seats=7))]
                return inspect_turns([user, call, result, answer, end], cases, inputs=inputs)[0]["readers"]

            row, = inspect(130001)
            self.assertTrue(row["matches_input"])
            self.assertEqual((row["trim_count"], row["priced_count"], row["order_status"]), (6, 4, "unverified"))
            self.assertEqual(set(row["unpriced_trims"]), {"舒适版", "奢享版"})
            self.assertFalse(inspect(130000))
            doc["rows"].pop()
            self.assertFalse(inspect(130001))

    def test_market_tables_command_and_per_entry_digest(self):
        from test_market_seats import check, hua, jet
        from review_batch import MARKET_KEYS, market_summary
        from plan_checks import digest
        report = check({**hua(), **jet()}, allowed_seats=[6, 7])
        report["checked_at"] = "1970-01-01T00:00:01+00:00"
        fields = {k: market_summary(report, k) for k in MARKET_KEYS}
        inputs = {k: digest([s["source"], s["sha256"]]) for k, s in fields.items()}
        inputs["l7.new"] = "old"
        options = "--budget 90001 --allowed-seats 6 7"
        turn = self.market_turn(report, options, inputs=inputs)
        item, = turn["readers"]
        self.assertEqual((item["directory"], item["product"]), ("embedded", "market"))
        self.assertEqual({k: (v["eligible"], v["matches_input"]) for k, v in item["tables"].items()},
                         {"huajing.config": (0, True), "l7.plain": (1, True), "l7.new": (0, False)})
        self.assertNotIn("private", json.dumps(turn))
        for bad in ["--budget 90002 --allowed-seats 6 7", options + " --series l7",
                    options + " | head", options + " --series all --series all",
                    "--budget 90001 --seats 7", "--budget 90001 --min-seats 6"]:
            self.assertFalse(self.market_turn(report, bad)["readers"])
        for extra in [dict(start=490), dict(start=1600), dict(code=1),
                      dict(context=dict(budget_yuan=90000)), dict(context=dict(seats=7))]:
            self.assertFalse(self.market_turn(report, options, **extra)["readers"])
        for when in ["1970-01-01T00:00:02+00:00", "1969-12-31T23:59:58+00:00", "1970-01-01T00:00:01"]:
            self.assertFalse(self.market_turn(dict(report, checked_at=when), options)["readers"])

    def test_market_checks_balances_labels_counts_and_same_generation(self):
        from copy import deepcopy
        from test_market_seats import check, jet
        report = check(jet(), seats=7, series="l7")
        report["checked_at"] = "1970-01-01T00:00:01+00:00"
        options = "--seats 7 --series=l7 --budget=90001"
        context = dict(seats=7, budget_yuan=90001, market_series="l7")
        self.assertTrue(self.market_turn(report, options, context=context)["readers"])
        for change in (lambda v: v["rows"].pop(), lambda v: v["rows"][1].__setitem__(3, False),
                       lambda v: v["rows"][1].__setitem__(3, -1), lambda v: v["rows"][0].__setitem__(4, "入围"),
                       lambda v: v["rows"][2].__setitem__(4, "入围"), lambda v: v.update(eligible_count=True),
                       lambda v: v.update(lowest_seat_match_yuan=80000), lambda v: v["sources"].pop()):
            bad = deepcopy(report)
            change(bad["verified"]["山海L7 PLUS"])
            self.assertFalse(self.market_turn(bad, options, context=context)["readers"])
        self.assertFalse(self.market_turn(report, options, context=dict(context, market_series="all"))["readers"])

    def test_market_partial_is_not_a_full_receipt(self):
        from test_market_seats import check, jet
        report = check(jet(), min_seats=6)
        report["checked_at"] = "1970-01-01T00:00:01+00:00"
        options = "--budget 90001 --min-seats 6"
        ctx = dict(budget_yuan=90001, min_seats=6)
        turn = self.market_turn(report, options, context=ctx)
        self.assertFalse(turn["readers"])
        item, = turn["partial_readers"]
        self.assertEqual(item["pending"], ["huajing.config"])
        self.assertEqual(set(item["tables"]), {"l7.new", "l7.plain"})
        for bad in [dict(report, status="ok"), dict(report, pending={}), dict(report, verified={})]:
            result = self.market_turn(bad, options, context=ctx)
            self.assertFalse(result["readers"] or result.get("partial_readers"))

    def traced_turns(self, *steps, budget=120000):
        user, call, result, answer, end = self.events
        cases, events = [], []
        for index, requests in enumerate(steps):
            question = f"example {index}"
            case = dict(id=str(index), question=question, context=dict(budget_yuan=budget, seats=6))
            if index:
                case["parent_case"] = str(index - 1)
            cases.append(case)
            wrapper = "user_query"
            text = f"<{wrapper}>{question}</{wrapper}>"
            events.append(dict(user, content=[dict(type="input_text", text=text)]))
            events.extend(requests)
            events.extend([answer, end])
        return inspect_turns(events, cases)

    def trace_pair(self, value, body="private", *, when=700, code=0):
        _, call, result, _, _ = self.events
        url = value.startswith("https://")
        name = "WebFetch" if url else "Bash"
        args = dict(url=value) if url else dict(command=value)
        text = body if url else f"Stdout: {body}\nStderr: (empty)\nExit Code: {code}"
        return [dict(call, name=name, timestamp=when, arguments=json.dumps(args)),
                dict(result, name=name, output=dict(text=text))]

    def test_supplementary_makers_follow_only_linked_turns_without_exporting_urls(self):
        car = self.trace_pair("https://www.saicmaxus.com/car/example?private=1")
        other = self.trace_pair("https://fulwin.chery.cn/private")
        again = self.trace_pair('curl -s "https://www.saicmaxus.com/private"')
        turns = self.traced_turns(car + other, again, again)
        self.assertEqual(turns[0]["family_trace"], {"attempted": ["chery", "maxus"]})
        for turn in turns[1:]:
            self.assertEqual(turn["family_trace"]["not_repeated"], ["chery"])
            self.assertEqual(turn["family_hints"], ["seat_not_repeated"])
        self.assertNotIn("private", json.dumps(turns))
        self.assertNotIn("https", json.dumps(turns))
        self.assertNotIn("family_hints", self.traced_turns(car, again)[1])
        # An unregistered question breaks the link before this follow-up.
        user, _, _, answer, end = self.events
        turns = self.traced_turns(car + [answer, end, user], [])
        self.assertNotIn("family_trace", turns[1])

    def test_two_extra_catalogues_are_checked_separately_on_followups(self):
        jac = self.trace_pair("https://refine.jac.com.cn/private")
        other = self.trace_pair("https://www.landian.com.cn/private")
        fake = self.trace_pair("https://refine.jac.com.cn.invalid/private")
        turns = self.traced_turns(jac + other, other + fake, jac + other)
        self.assertEqual(turns[0]["family_trace"]["attempted"], ["jac.refine", "landian"])
        self.assertEqual(turns[1]["family_trace"]["not_repeated"], ["jac.refine"])
        self.assertNotIn("not_repeated", turns[2]["family_trace"])
        self.assertNotIn("private", json.dumps(turns))

    def test_website_attempts_require_matching_completed_calls_and_exact_hosts(self):
        url = "https://www.leapmotor.cn/private"
        call, result = self.trace_pair(url)
        for bad in ([call, dict(result, callId="other")], [call, dict(result, status="failed")],
                    self.trace_pair(url, when=490), self.trace_pair(url, when=1600),
                    self.trace_pair("https://www.leapmotor.cn.invalid/private"),
                    self.trace_pair(url.replace("/private", "@host.invalid/private")),
                    self.trace_pair("echo " + url), self.trace_pair("curl " + url, code=1)):
            self.assertNotIn("family_trace", self.traced_turns(bad)[0])
        self.assertEqual(self.traced_turns([call, result])[0]["family_trace"]["attempted"], ["leapmotor"])
        self.assertNotIn("family_trace", self.traced_turns([call, result], budget=None)[0])

    def test_redirected_reader_chain_is_a_trace_not_a_receipt(self):
        family = "python -X utf8 scripts/family_seats.py --budget 120000 --seats 6"
        market = family.replace("family_seats", "market_seats")
        command = f'cd "C:/private folder" && {family} >a && {market} >b && echo 已重查'
        turn, = self.traced_turns(self.trace_pair(command, "本轮已重查全部相关官方入口"))
        self.assertEqual(turn["family_hints"], ["seat_message_only"])
        self.assertEqual(turn["family_trace"]["message_only"], ["family", "huajing.config", "l7.new", "l7.plain"])
        self.assertFalse(turn["readers"] or turn.get("partial_readers"))
        self.assertNotIn("private", json.dumps(turn))
        follow = self.trace_pair(market + " --series=l7", "")
        first, second = self.traced_turns(self.trace_pair(market), follow)
        self.assertNotIn("family_hints", first)
        self.assertEqual(second["family_trace"]["not_repeated"], ["huajing.config"])
        self.assertEqual(second["family_trace"]["message_only"], ["l7.new", "l7.plain"])

    def test_unit_mistake_then_same_reader_retry_preserves_only_verified_rows(self):
        from test_market_seats import check, hua
        cmd = "python scripts/market_seats.py --series huajing --budget=120000 --seats 6"
        report = check(hua(), 120000, seats=6, series="huajing")
        report["checked_at"] = "1970-01-01T00:00:01+00:00"
        bad = self.trace_pair(cmd.replace("120000", "12"), json.dumps(report))
        good = self.trace_pair(cmd, json.dumps(report), when=850)
        turn, = self.traced_turns(bad + good)
        self.assertEqual(turn["family_hints"], ["seat_budget_unit_retry"])
        self.assertEqual(turn["family_trace"]["budget_unit_retry"], ["huajing.config"])
        self.assertEqual([row["product"] for row in turn["readers"]], ["market"])
        self.assertNotIn("120000", json.dumps(turn["family_trace"]))
        self.assertNotIn("family_hints", self.traced_turns(good)[0])
        self.assertIn("seat_budget_unit_mismatch", self.traced_turns(bad)[0]["family_hints"])
        self.assertNotIn("family_trace", self.traced_turns(self.trace_pair("echo " + cmd))[0])
        self.assertNotIn("family_hints", self.traced_turns(self.trace_pair(cmd.replace("120000", "119999")))[0])
        other = self.trace_pair(cmd.replace("huajing", "l7"))
        self.assertNotIn("seat_budget_unit_retry", self.traced_turns(bad + other)[0]["family_hints"])

    def test_layout_count_hint_uses_only_the_completed_final_answer(self):
        user, call, result, answer, end = self.events
        text = "其 2+3+2 可选布局为五座，不是六座。"
        mistake = dict(answer, content=[dict(type="output_text", text=text)])
        corrected = dict(answer, content=[dict(type="output_text", text="2+3+2 是七座。")])
        for context in ({}, dict(budget_yuan=140000, seats=6)):
            cases = [dict(self.cases[0], context=context)]
            turn, = inspect_turns([user, mistake, end], cases)
            self.assertEqual(turn["family_hints"], ["seat_layout_count_mismatch"])
            self.assertNotIn(text, json.dumps(turn, ensure_ascii=False))
            self.assertNotIn("outcome", turn)
            for events in ([user, mistake, dict(end, stopReason="cancelled")],
                           [user, mistake, call, result, corrected, end],
                           [user, mistake, corrected, end]):
                self.assertNotIn("family_hints", inspect_turns(events, cases)[0])

    def test_layout_count_compares_explicit_capacity_in_both_directions(self):
        from session_review import seat_layout_conflict
        for text in ("２　＋　３＋２　可选布局为 **５ 座**。", "二加三加二（五座）。",
                     "两＋两＋三 座椅布局对应 六 座", "2+3=七座", "2+2+2 共 7 个座位。",
                     "五座（２＋３＋２）", "七座布局为2+3。", "2+3+2 核载五人。",
                     "2+3+2 座位数为 5 人。", "2+3+2 布局为六人座。",
                     "甲 2+3 是五座，乙 2+2+2 是五座。", "| 可选 | 2+3+2（6座） |",
                     "G50 2+3+2 6座", "2+2+2+3，另有 2+2+2+3（8座）。"):
            with self.subTest(text=text):
                self.assertTrue(seat_layout_conflict(text))

    def test_layout_count_does_not_infer_capacity_from_occupancy_prices_or_denial(self):
        from session_review import seat_layout_conflict
        for text in ("2+3+2 是 7 座，不是六座。", "选装 2+3（五座），标配 2+2+3（七座）。",
                     "2+3+2 不是 5 座。", "不能认定 2+3+2 是五座。", "说 2+3+2 是五座有误。",
                     "五座并非 2+3+2", "销售说2+3+2是5座，对吗？", "“2+3+2是五座”不成立。",
                     "2+3+2 是五座的说法不正确。", "销售称2+3+2是五座。", "2+3+2是五座，错！",
                     "2+3+2 五座版与七座版差价 100 元。",
                     "2+3+2，六个人坐还空一座。", "2+3+2 可以坐六人。", "2+3+2 共 5 人乘车。",
                     "2+3+2 比五座贵 5000 元。", "2+3+2 可选，五座版 128000 元。",
                     "2+3=5万元，七座版另算。", "2+3+2=7，5 座椅加热另选。",
                     "2+3+2 5座椅带加热", "5座可升级为2+3+2。", "5座以上的2+3+2车型。"):
            with self.subTest(text=text):
                self.assertFalse(seat_layout_conflict(text))

    def test_layout_count_keeps_lists_other_versions_and_table_cells_separate(self):
        from session_review import seat_layout_conflict
        for text in ("2+3 和 2+3+2 分别是五座、七座。", "2+3/2+3+2 是五座和七座。",
                     "2+3、2+3+2（五座、七座）", "五座、七座分别采用2+3和2+3+2。",
                     "五座、七座（2+3）另查", "2+3+2 七座可选 2+3 五座", "2+3+2 对应5/7座？",
                     "2+3+2 可选，另有 5 座。", "七座\n2+3", "| 五座 | 2+3+2 |",
                     "2+3+2\n5座", "甲 2+3，乙为七座，丙 2+3+2。"):
            with self.subTest(text=text):
                self.assertFalse(seat_layout_conflict(text))

    def test_order_claim_before_colon_and_reservations(self):
        from session_review import family_scope_hints
        for example in ("目前 **不能直接下单**：官网未见订购入口，当地接单待核。",
                        "未核到入口，所以无法在线订购。"):
            self.assertEqual(family_scope_hints(example), ["negative_order_claim"])
        for example in ("未核到入口，不能断言不能直接下单。", "未见入口不代表无法下单。",
                        "未见配置表。厂家明示停售，无法下单。", "未核到入口，是否不能下单？"):
            self.assertFalse(family_scope_hints(example))

    def test_third_row_passengers_do_not_imply_a_fixed_vacancy(self):
        from session_review import family_scope_hints
        for claim in ("即使空一个座，也一定有人要坐第三排。", "空一个座，仍必须有两人坐后排。"):
            self.assertFalse(family_scope_hints(claim))
        self.assertEqual(family_scope_hints("空一个座，那一定得留在第三排。"),
                         ["vacancy_position_assumed"])

    def test_capacity_is_not_a_mandatory_empty_row(self):
        from session_review import family_scope_hints
        self.assertEqual(family_scope_hints("空出的那一个座只能在第三排。"), ["vacancy_position_assumed"])
        self.assertFalse(family_scope_hints("至少一人坐第三排，不代表空座只能在第三排。"))
        self.assertFalse(family_scope_hints("第三排需要坐两人，空位可按实际安排。"))

    def test_unverified_orders_are_not_a_refusal(self):
        from session_review import family_scope_hints
        self.assertEqual(family_scope_hints("本次没看到订单入口，所以现在不能下订。"), ["negative_order_claim"])
        self.assertFalse(family_scope_hints("未核到接单入口，建议先不要下订。"))
        self.assertFalse(family_scope_hints("厂家已明示本版停售，无法订购。"))

    def test_denied_range_matches_verified_group_only(self):
        from session_review import excluded_group_hint
        sample = "两个入口内，360km 七座没有一款在 138,700 元以内。"
        groups = {(360, 7)}
        self.assertTrue(excluded_group_hint(sample, groups, 138700))
        self.assertTrue(excluded_group_hint("两代360公里7座均不入围。", groups, 138700))
        for text in ("销售说" + sample, sample.replace("七", "六"), sample.replace("360", "300"),
                     sample.replace("两个入口", "原入口"), sample.replace("138,700", "123,600")):
            self.assertFalse(excluded_group_hint(text, groups, 138700))
        self.assertFalse(excluded_group_hint(sample, set(), 138700))

    def test_over_budget_in_shortlist_is_only_a_manual_hint(self):
        user, _, _, answer, end = self.events
        cases = [dict(self.cases[0], context=dict(budget_yuan=150000))]

        def review(text):
            item = dict(answer, content=[dict(type="output_text", text=text)])
            return inspect_turns([user, item, end], cases)[0].get("family_hints")

        self.assertEqual(review("另有其余入围版：甲 149900元（余100元）；乙 155900元（超5900元）。"),
                         ["over_budget_in_shortlist"])
        for correct in ["入围/未入围：甲余100元；乙超5900元。", "入围版：甲；排除乙（超5900元）。",
                        "入围版：甲，不含乙（超5900元）。", "入围版：甲余100元。乙超5900元。",
                        "未入围：乙超5900元。", "入围版：甲余100元；超预算组：乙超5900元。"]:
            self.assertIsNone(review(correct))

    def test_xingyuan_dynamic_order_and_model_y_incomplete_campaign(self):
        from session_review import XINGYUAN, TARGETS
        user, call, result, answer, end = self.events

        def inspect(script, data):
            command = "python /.workbuddy/skills/china-nev-guide/scripts/" + script
            updated = dict(call, arguments={"command": command})
            response = dict(result, output={"text": "Stdout: " + json.dumps(data) + "\nExit Code: 0"})
            return inspect_turns([user, updated, response, answer, end], self.cases)[0]["readers"]

        meta = dict(status="ok", checked_at="1970-01-01T00:00:01+00:00")
        trim = dict(price={"label": "上市指导价", "yuan": 70000}, seats=5, panorama="有", tailgate="有")
        order = dict(status="unverified", source="https://matrix.geely.com/mall-design/overview/42")
        car = dict(meta, source=XINGYUAN, trims=dict.fromkeys(TARGETS, trim), order=order)
        self.assertEqual(inspect("xingyuan_config.py", car)[0]["order_status"], "unverified")
        car["trims"].pop(TARGETS[0])
        self.assertFalse(inspect("xingyuan_config.py", car))
        condition = dict(status="ok", delivery_by="2026-12-31")
        promo = dict(status="ok", source=PROMO, finance=dict(condition, model_y_l={"min_down_yuan": 50000}),
                     discount=dict(condition, amount_yuan=4000))
        y = dict(meta, source=DESIGN, trims={k: {"seats": 6 if k == L else 5} for k in NAMES}, promo=promo)
        from review_batch import source_summary
        from plan_checks import digest
        token = digest([DESIGN, source_summary(y)["sha256"]])
        row, = inspect("modely_offer.py", dict(y, estimate={"down_yuan": 45001},
                                                answer_checks={"dates": "private"}, interpretation="private"))
        self.assertEqual((row["product"], row["input_digest"]), ("modely", token))
        self.assertNotIn("private", json.dumps(row))
        promo["discount"]["scope"] = "test-only"
        self.assertNotEqual(inspect("modely_offer.py", y)[0]["input_digest"], token)
        promo["discount"]["status"] = "unverified"
        self.assertFalse(inspect("modely_offer.py", y))

    def setUp(self):
        user = {"type": "message", "role": "user", "timestamp": 500,
                "content": [{"type": "input_text", "text": "private<user_query>example</user_query>"}]}
        call = {"type": "function_call", "callId": "a", "name": "Bash",
                "arguments": {"command": "cd /china-nev-guide-workbuddy/skills/china-nev-guide && python scripts/byd_order.py"}}
        data = {k: {"status": "ok", "checked_at": "1970-01-01T00:00:01+00:00", "value": {"goodsId": "42"}}
                for k in ("model", "price", "terms", "stock")}
        result = {"type": "function_call_result", "callId": "a", "name": "Bash", "status": "completed",
                  "timestamp": 1500, "output": {"text": "Stdout: " + json.dumps(data) + "\nExit Code: 0"}}
        answer = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "private"}]}
        end = {"type": "acp-terminal-state", "stopReason": "end_turn"}
        self.events = user, call, result, answer, end
        self.cases = [{"id": "x", "question": "example"}]

    def clock_pair(self):
        user = dict(self.events[0], id="first", sessionId="demo", _replacementBatch="input")
        stamp = ("<system-reminder>\n<additional-data>\n<current_time>\n"
                 "Friday, February 9, 2024 at 09:07:55 GMT+8\n"
                 "</current_time>\n</additional-data>\n</system-reminder>")
        clock = dict(type="message", role="user", timestamp=510, sessionId="demo", parentId="first",
                     _replacementBatch="generated", _replacementEnd="done",
                     content=[dict(type="input_text", text=stamp)])
        return user, clock

    def test_client_clock_retains_the_original_turn_and_next_real_question(self):
        user, clock = self.clock_pair()
        rest = list(self.events[1:])
        follow = dict(user, id="next", content=[dict(type="input_text",
                      text=user["content"][0]["text"].replace("example", "continue"))])
        prompts = self.cases + [dict(id="y", question="continue", parent_case="x")]
        turns = inspect_turns([user, clock, *rest, follow, dict(clock, parentId="next"), *rest], prompts)
        self.assertEqual([t["case"] for t in turns], ["x", "y"])
        self.assertTrue(all(t["ended"] and t["orders"] and t["final_chars"] for t in turns))
        self.assertNotIn("demo", json.dumps(turns))
        self.assertNotIn("February", json.dumps(turns))

    def test_clock_with_extra_text_missing_link_or_duplicate_never_joins_answers(self):
        user, clock = self.clock_pair()
        text = clock["content"][0]["text"]
        for bad in (dict(clock, parentId="other"), dict(clock, sessionId="other"), dict(clock, timestamp=299),
                    dict(clock, _replacementEnd=""), dict(clock, content=clock["content"] * 2),
                    dict(clock, content=[dict(type="input_text", text=text + " another question")]),
                    dict(clock, content=[dict(type="input_text", text=text.replace("February", "unknown"))])):
            turn, = inspect_turns([user, bad, *self.events[1:]], self.cases)
            self.assertFalse(turn["ended"] or turn["orders"])
        for seq in ([clock, clock], [self.events[1], clock]):
            turn, = inspect_turns([user, *seq, *self.events[1:]], self.cases)
            self.assertFalse(turn["ended"] or turn["orders"])

    def project_clock_pair(self):
        """Substitute only the synthetic boilerplate fingerprint. No real project paths or names."""
        from session_review import project_shell_digest
        prompt, clock = self.clock_pair()
        original = prompt["content"][0]["text"].removeprefix("private")
        prompt = dict(prompt, content=[dict(type="input_text", text=original)])
        text = "\n".join([
            "<system-reminder>", "<current-context>Example wrapper.", "", "<connector-status>",
            "demo-one alpha beta | sample: connected", "two-two demo: connected",
            "three-three demo: auth-required", "four demo: connected", "Example connection instructions.",
            "</connector-status>", "<craft_mode>", "Example mode.", "</craft_mode>", "<project_context>",
            "<project_layout>", "Synthetic project.", "Project base: Z:/demo/work", "- toy.txt",
            "- docs/", "  [3 files in subtree: 3 *.md]", "", "Test note.", "Alternative base:", "- Z:/demo/more",
            "</project_layout>", "</project_context>", "</current-context>", "", "<additional-data>",
            "<current_time>", "Thursday, January 1, 1970 at 08:00:00 GMT+8",
            "</current_time>", "</additional-data>", "</system-reminder>"])
        clock = dict(clock, timestamp=prompt["timestamp"], content=[dict(type="input_text", text=text)])
        fake = patch("session_review._PROJECT_SHELL", project_shell_digest(text.split("\n")))
        fake.start()
        self.addCleanup(fake.stop)
        return prompt, clock

    def test_paired_project_clock_keeps_one_answer_and_never_exports_context(self):
        from session_review import conversation_events, linked_clock
        user, clock = self.project_clock_pair()
        self.assertTrue(linked_clock(user, clock))
        events = [user, clock, *self.events[1:]]
        self.assertEqual(list(conversation_events(events)), [user, *self.events[1:]])
        report, = inspect_turns(events, self.cases)
        self.assertTrue(report["ended"] and report["orders"] and report["final_chars"])
        for marker in ("toy.txt", "Z:/", "demo", "current-context", "Thursday"):
            self.assertNotIn(marker, json.dumps(report))

    def test_project_clock_rejects_new_questions_extra_text_bad_layout_and_other_tags(self):
        user, clock = self.project_clock_pair()
        text = clock["content"][0]["text"]
        changed = user["content"][0]["text"].replace("example", "change my budget")
        for altered in (changed, text + changed, changed + text, text + "\nextra", "extra\n" + text,
                        text.replace("toy.txt", changed), text.replace("toy.txt", "toy.txt\nnew budget"),
                        text.replace("3 *.md", "3 *.md extra"), text.replace("docs/", "docs"),
                        text.replace("auth-required", "connected"),
                        text.replace("Example mode.", "Example mode. Extra text."),
                        text.replace("<craft_mode>", "<craft_mode><message/>"),
                        text.replace("Example wrapper.", "Example wrapper.\n" + changed),
                        text.replace("</project_layout>", "<other/>\n</project_layout>"),
                        text.replace("Z:/demo/more", "Z:/demo/more<other/>"),
                        text.replace("Z:/demo/work", "Z:/demo/work\nextra")):
            bad = dict(clock, content=[dict(type="input_text", text=altered)])
            report, = inspect_turns([user, bad, *self.events[1:]], self.cases)
            self.assertFalse(report["ended"] or report["orders"])

    def test_project_clock_requires_precise_parent_link_single_replacement_and_current_time(self):
        from session_review import linked_clock
        user, clock = self.project_clock_pair()
        text = clock["content"][0]["text"]
        for bad in (dict(clock, parentId=None), dict(clock, parentId="different"),
                    dict(clock, sessionId="unrelated"), dict(clock, timestamp=499), dict(clock, timestamp=501),
                    dict(clock, _replacementEnd=""), dict(clock, _replacementBatch=""),
                    dict(clock, content=clock["content"] * 2)):
            self.assertFalse(linked_clock(user, bad))
        for bad in (dict(user, content=[]), dict(user, _replacementBatch=""), dict(user, id=""),
                    dict(user, content=user["content"] * 2), dict(user, _replacementEnd="not the first")):
            self.assertFalse(linked_clock(bad, clock))
        for before, after in (("Thursday", "Wednesday"), ("January 1", "January 32"),
                              ("08:00:00", "08:00:01"), ("08:00:00", "07:59:45"),
                              ("08:00:00", "25:00:00"), ("GMT+8", "GMT+7")):
            stamp = text.replace(before, after)
            self.assertFalse(linked_clock(user, dict(clock, content=[dict(type="input_text", text=stamp)])))
        for extras in ([clock, clock], [self.events[1], clock]):
            report, = inspect_turns([user, *extras, *self.events[1:]], self.cases)
            self.assertFalse(report["ended"] or report["orders"])

    def modely_report(self):
        waiting = {"status": "unverified", "reason": "private"}
        return dict(waiting, source=DESIGN, checked_at="1970-01-01T00:00:01+00:00",
                    trims={k: dict(seats=6 if k == L else 5, price_yuan=300000) for k in NAMES},
                    promo=dict(status="unverified", source=PROMO, finance=waiting, discount=waiting))

    def family_fixture(self, *flags):
        import family_seats
        from contextlib import redirect_stdout
        from io import StringIO
        from test_family_seats import jac_pages, read, sgmw_pages
        data = read({**jac_pages(), **sgmw_pages()})
        data["checked_at"] = "1970-01-01T00:00:01+00:00"
        vehicles = {m: dict(model=m, trims=[r["trim"] for r in page["trims"]]) for m, page in data["models"].items()}
        with patch.object(family_seats, "check_family", return_value=data), redirect_stdout(StringIO()) as buf:
            with patch.object(sys, "argv", ["family_seats.py", "--budget", "120000", *flags]):
                self.assertEqual(family_seats.main(), 0)
        cmd = "python -X utf8 scripts/family_seats.py --budget 120000 " + " ".join(flags)
        return cmd, json.loads(buf.getvalue()), vehicles

    def family_readers(self, cmd, report, vehicles, context=None, code=0, call_time=700, inputs=None):
        user, call, result, answer, end = self.events
        body = report if isinstance(report, str) else json.dumps(report)
        text = f"Stdout: {body}\r\nStderr: (empty)\r\nExit Code: {code}\r\nSignal: (none)"
        events = [user, dict(call, arguments=json.dumps(dict(command=cmd)), timestamp=call_time),
                  dict(result, output={"text": text}), answer, end]
        turn, = inspect_turns(events, [dict(self.cases[0], context=context or {})], vehicles, inputs)
        return turn["readers"]

    def test_named_family_is_scoped_and_checks_rows_against_the_command(self):
        from copy import deepcopy
        from family_seats import named_report
        cmd, report, vehicles = self.family_fixture("--seats", "6")
        pick = [report["eligible"][0], next(r for r in report["excluded"] if "seat_fee" in r)]
        only = [[r["model"], r["trim"]] for r in pick]
        scoped = named_report(report, only)
        command = cmd + "".join(f' --only "{m}" "{t}"' for m, t in only)
        row, = self.family_readers(command, scoped, vehicles)
        self.assertTrue(row["named_only"])
        self.assertEqual(row["counts"], {"eligible": 1, "pending": 0, "excluded": 1})
        self.assertNotIn(only[0][1], json.dumps(row, ensure_ascii=False))
        for incorrect in (cmd, command + " --only foo bar", command.replace(only[0][1], "other")):
            self.assertFalse(self.family_readers(incorrect, scoped, vehicles))
        for change in (lambda v: v["rows"].pop(), lambda v: v["rows"].append(dict(report["eligible"][1])),
                       lambda v: v["rows"][1].update(balance=1), lambda v: v["rows"][1].update(seat_fee=0),
                       lambda v: v["rows"][0].update(source="wrong"), lambda v: v.update(eligible_by_power={}),
                       lambda v: v.update(unresolved=[1]), lambda v: v["counts"].update(eligible=True),
                       lambda v: v["rows"][0].update(fee_evidence="已含"),
                       lambda v: v["eligible_series"].update(combinations=2),
                       lambda v: v.update(seat_scope="至少6座"),
                       lambda v: v["eligible_rows_by_power"].update(纯电=[1, 2])):
            edited = deepcopy(scoped)
            change(edited)
            self.assertFalse(self.family_readers(command, edited, vehicles))

    def test_named_passenger_missing_duplicate_column_fails_even_after_recount(self):
        from copy import deepcopy
        from family_seats import named_report
        cmd, report, expected_digest = self.passenger_fixture(seats=6)
        cmd += '--seats 6 --only 五菱扬光 "123km 测试版"'
        scoped = named_report(report, [["五菱扬光", "123km 测试版"]], passenger=True)
        row, = self.family_readers(cmd, scoped, {}, inputs={"family.passenger": expected_digest})
        self.assertTrue(row["named_only"])
        self.assertNotIn("input_digest", row)
        self.assertNotIn("matches_input", row)
        self.assertEqual(row["counts"]["eligible"], 4)
        for change in (lambda v: v["rows"][0].update(balance=1), lambda v: v["rows"][0].update(column=2),
                       lambda v: v["rows"][1].update(power="插混"), lambda v: v["rows"][1].update(bucket="pending")):
            edited = deepcopy(scoped)
            change(edited)
            self.assertFalse(self.family_readers(cmd, edited, {}))
        scoped["rows"].pop()
        scoped["counts"]["excluded"] -= 1
        self.assertFalse(self.family_readers(cmd, scoped, {}))

    def test_family_compact_result_matches_layout_and_directory_without_digest(self):
        for flags in [("--min-seats", "6"), ("--seats", "6"), ("--allowed-seats", "6", "7")]:
            cmd, report, vehicles = self.family_fixture(*flags)
            for folder, directory in [("/.workbuddy/skills/china-nev-guide", "standalone"),
                                      ("/china-nev-guide-workbuddy/skills/china-nev-guide", "embedded")]:
                invocation = f'cd "C:/private folder{folder}" && {cmd}'
                readers = self.family_readers(invocation, report, vehicles, dict(budget_yuan=120000))
                self.assertEqual(readers, [dict(product="family", directory=directory, at=report["checked_at"])])

    def test_family_command_current_turn_and_exact_filters(self):
        cmd, report, vehicles = self.family_fixture("--min-seats", "6")
        self.assertTrue(self.family_readers(cmd.replace("budget ", "budget="), report, vehicles,
                                            dict(budget_yuan=120000, min_seats=6)))
        for bad in [cmd + " --budget 120000", cmd.replace("120000", "120001"), cmd.replace("min-seats", "seats"),
                    cmd.replace("family_seats", "other_family_seats"), cmd + " | summarize", "echo " + cmd]:
            self.assertFalse(self.family_readers(bad, report, vehicles))
        for options in [dict(code=1), dict(call_time=50), dict(call_time=1501),
                        dict(context=dict(budget_yuan=119999)), dict(context=dict(seats=6))]:
            self.assertFalse(self.family_readers(cmd, report, vehicles, **options))
        raw = json.dumps(report)
        for bad in [raw[:-1], raw + "\n" + raw, '{"status":"ok",' + raw[1:], raw.replace("1970", "1969"),
                    raw.replace("00:00:01", "00:00:02"), raw.replace("+00:00", ""), raw.replace("120000", "120000.0")]:
            self.assertFalse(self.family_readers(cmd, bad, vehicles))

    def test_family_grouped_fields_must_match_rows_and_evidence_scope(self):
        from copy import deepcopy
        cmd, report, vehicles = self.family_fixture("--min-seats", "6")
        for change in (
                lambda r: r["by_model"]["江淮X8 E家"]["eligible"][0].update(yuan=100),
                lambda r: r["by_model"]["江淮X8 E家"]["eligible"][0].update(body="5门6座SUV"),
                lambda r: r["by_model"]["星光730"]["eligible"][0].update(seat_layout="2-2-3"),
                lambda r: r["by_model"]["星光L"]["over_budget"][0].update(independent_second_row=True),
                lambda r: r["by_model"].pop("星光L"),
                lambda r: r.pop("by_model"),
                lambda r: r.update(by_model_version=True),
                lambda r: r["eligible"][0].update(independent_second_row=True),
                lambda r: r["eligible"][0].update(seat_layout="2-2-3"),
        ):
            edited = deepcopy(report)
            change(edited)
            self.assertFalse(self.family_readers(cmd, edited, vehicles))
        for model, body in (("江淮X8 E家", "5门6座SUV"), ("五菱宏光纯电版", "5门7座MPV"),
                            ("星光730", "5门6座SUV"), ("星光730", None)):
            edited = deepcopy(report)
            row = next(row for row in edited["eligible"] if row["model"] == model)
            row["body"] = edited["by_model"][model]["eligible"][0]["body"] = body
            self.assertFalse(self.family_readers(cmd, edited, vehicles))

    def test_grouped_seat_fee_rejects_transfer_and_preserves_version_two(self):
        cmd, report, vehicles = self.family_fixture("--min-seats", "6")
        self.assertEqual(report["by_model_version"], 3)
        report["by_model"]["星光730"]["eligible"][0]["seat_fee_included_yuan"] = 4000
        self.assertFalse(self.family_readers(cmd, report, vehicles))
        for group in report["by_model"].values():
            for row in group["eligible"] + group["over_budget"]:
                row.pop("seat_fee_included_yuan")
        self.assertFalse(self.family_readers(cmd, report, vehicles))
        report["by_model_version"] = 2
        self.assertTrue(self.family_readers(cmd, report, vehicles))

    def test_family_legacy_grouped_amounts_still_checked_without_optional_fields(self):
        cmd, report, vehicles = self.family_fixture("--min-seats", "6")
        report.pop("by_model_version", None)
        for group in report["by_model"].values():
            for row in group["eligible"] + group["over_budget"]:
                for key in ("body", "seat_layout", "independent_second_row", "seat_fee_included_yuan"):
                    row.pop(key, None)
        self.assertTrue(self.family_readers(cmd, report, vehicles))
        report["by_model"]["星光730"]["eligible"][0]["yuan"] += 1
        self.assertFalse(self.family_readers(cmd, report, vehicles))
        report.pop("by_model")
        self.assertTrue(self.family_readers(cmd, report, vehicles))

    def test_do_not_credit_a_rewritten_series_count_or_seat_scope(self):
        cmd, report, vehicles = self.family_fixture("--allowed-seats", "6", "7")
        self.assertTrue(self.family_readers(cmd, report, vehicles))
        bad = dict(report["eligible_series"], series_count=99)
        self.assertFalse(self.family_readers(cmd, dict(report, eligible_series=bad), vehicles))
        self.assertFalse(self.family_readers(cmd, dict(report, seat_scope="至少6座"), vehicles))

    def test_family_totals_are_verified_not_trusted(self):
        cmd, report, vehicles = self.family_fixture("--min-seats", "6")
        counts = {"eligible": 7, "models": 3, "by_seats": {"6": 2, "7": 5}, "pending": 1, "excluded": 5}
        self.assertTrue(self.family_readers(cmd, dict(report, counts=counts), vehicles))
        for bad in (None, {}, dict(counts, eligible=8), dict(counts, pending=True), dict(counts, excluded=5.0),
                    dict(counts, models=4), dict(counts, by_seats={"6": 3, "7": 4}), dict(counts, more="private")):
            self.assertFalse(self.family_readers(cmd, dict(report, counts=bad), vehicles))

    def test_family_recompute_legacy_totals_and_review_only_unambiguous_claims(self):
        cmd, report, vehicles = self.family_fixture("--min-seats", "6")
        report.pop("counts", None)
        user, call, result, reply, end = self.events
        call = dict(call, arguments={"command": cmd}, timestamp=700)
        result = dict(result, output={"text": "Stdout: " + json.dumps(report) + "\nExit Code: 0"})

        def inspect(body, extra=(), suffix=()):
            answer = dict(reply, content=[dict(type="output_text", text=body)])
            turn, = inspect_turns([user, call, result, *extra, answer, *suffix, end], self.cases, vehicles)
            return turn

        web = [dict(call, name="WebFetch", callId="other", arguments={"url": "private"}),
               dict(result, name="WebFetch", callId="other", output={"text": "private"})]
        for body in ("逐版核实出 **8 个入围版型、3 个车系**", "已核入围 8 个版型", "已核入围８个具名版型"):
            turn = inspect("private " + body, web)
            self.assertEqual(turn["family_counts"]["eligible"], 7)
            self.assertEqual(turn["family_count_hint"], {"stated": 8, "review": "manual"})
            self.assertNotIn("private", json.dumps(turn))
            self.assertNotIn("family_count_hint", inspect(body, [call, result]))
            self.assertNotIn("family_count_hint", inspect(body, suffix=[reply]))
            self.assertNotIn("family_count_hint", inspect(body, suffix=[dict(end, stopReason="cancelled")]))
        for body in ("已核入围7个版型", "核实出3个车系", "另有2个版型待核", "其中入围2个组合",
                     "已核入围8个版型吗？", "不是8个入围版型", "入围3个版型，另有入围4个版型"):
            self.assertNotIn("family_count_hint", inspect(body))

    def test_family_missing_columns_conflicts_and_wrong_arithmetic(self):
        from copy import deepcopy
        cmd, report, vehicles = self.family_fixture("--seats", "6")
        for change in [
            lambda r: r["sources"]["星光L"].update(directory="wrong"),
            lambda r: r["sources"]["星光730"].update(source="wrong"),
            lambda r: r["sources"]["江淮X8 E家"].update(status="unverified"),
            lambda r: r["eligible"].pop(),
            lambda r: r["excluded"].append(r["eligible"][0]),
            lambda r: r["eligible"].append(r["excluded"].pop()),
            lambda r: r["eligible"][0].update(balance=0),
            lambda r: r["eligible"][0].update(base=True),
            lambda r: r["eligible"][0].update(seat_fee=0),
            lambda r: r["eligible"][0].update(seats=7),
            lambda r: r["eligible"][0].update(total=120000, balance=0),
            lambda r: r["pending"][0].update(balance=1),
            lambda r: r["pending"][0].pop("seat_options"),
            lambda r: r.pop("pending"),
        ]:
            edited = deepcopy(report)
            change(edited)
            self.assertFalse(self.family_readers(cmd, edited, vehicles))

    def passenger_fixture(self, budget=100000, **filters):
        from plan_checks import digest
        from review_batch import PASSENGER_BUDGET, passenger_summary
        from test_wuling_passenger import check, sample

        def change(key, rows, meta):
            width = {16: 8, 334: 6, 331: 4, 278: 3}[key]
            for row in rows:
                row[1:] = (row[1:3] * width)[:width] + row[3:]
            if key == 334:
                meta["isOnSale"] = 0
            if key == 278:
                meta["minPrice"] -= 1
            if key == 331:
                rows[0][2] += "营运版"

        pages = sample(change)
        audit = passenger_summary(check(pages, PASSENGER_BUDGET, min_seats=1))
        expected_digest = digest([audit["source"], audit["sha256"]])
        report = check(pages, budget, **filters)
        report["checked_at"] = "1970-01-01T00:00:01+00:00"
        return f"python -X utf8 scripts/wuling_passenger.py --budget {budget} ", report, expected_digest

    def test_advice_about_avoiding_third_row_needs_separate_review(self):
        from session_review import family_advice_hints
        for text in ("全家不想常坐第三排，优先看六座车型。", "七座车型能少用第三排。",
                     "选六座就不用坐第三排。"):
            self.assertIn("third_row_assumption", family_advice_hints(text))
        for text in ("不能只凭六座就认为不用坐第三排。", "第三排能否坐得舒服请带家人试乘。",
                     "第三排免拆可放平，需核对具体版本。", "只看六座，第三排空间待核。"):
            self.assertNotIn("third_row_assumption", family_advice_hints(text))

    def test_follow_up_detects_loss_of_verified_passenger_rows(self):
        user, call, result, answer, end = self.events
        cmd, report, expected = self.passenger_fixture(seats=6)
        events = [user, dict(call, arguments=dict(command=cmd + "--seats 6"), timestamp=700),
                  dict(result, output={"text": "Stdout: " + json.dumps(report) + "\nExit Code: 0"}), answer, end]
        def ask(q):
            template = user["content"][0]
            return dict(user, content=[dict(template, text=template["text"].replace("example", q))])
        cases = [dict(self.cases[0], depends=["family.passenger"]),
                 dict(id="next", question="continue", depends=["family.passenger"], parent_case="x")]
        def audit(extra):
            return inspect_turns(events + extra, cases, {}, {"family.passenger": expected})[-1]
        follow = [ask("continue"), answer, end]
        self.assertEqual(audit(follow)["family_hints"], ["previous_passenger_rows_missing"])
        self.assertNotIn("family_hints", audit([ask("continue")] + events[1:]))
        self.assertNotIn("family_hints", audit([ask("unrelated"), answer, end] + follow))
        self.assertNotIn("family_hints", audit([ask("example"), answer, end]))
        self.assertNotIn("family_hints", audit([ask("continue"), answer, dict(end, stopReason="cancelled")]))

    def test_passenger_rebuilds_all_21_columns_across_filters_and_both_entries(self):
        for budget, flags, filters in [(100000, "--seats 6", dict(seats=6)),
                                       (100001, "--min-seats 9", dict(min_seats=9)),
                                       (99999, "--allowed-seats 6 9", dict(allowed_seats=[6, 9]))]:
            cmd, report, expected_digest = self.passenger_fixture(budget, **filters)
            for folder, directory in [("/.workbuddy/skills/china-nev-guide", "standalone"),
                                      ("/china-nev-guide-workbuddy/skills/china-nev-guide", "embedded")]:
                invocation = f'cd "C:/private folder{folder}" && {cmd}{flags}'
                row, = self.family_readers(invocation, report, {}, dict(budget_yuan=budget, **filters),
                                           inputs={"family.passenger": expected_digest})
                self.assertEqual(row, dict(product="family.passenger", directory=directory,
                                           at=report["checked_at"], input_digest=expected_digest, matches_input=True,
                                           counts=report["counts"]))
                self.assertEqual(sum(row["counts"].values()), 21)
                self.assertNotIn("private", json.dumps(row))

    def test_passenger_hidden_or_pending_column_changes_are_distinct_from_a_score(self):
        from copy import deepcopy
        cmd, report, expected_digest = self.passenger_fixture(seats=6)
        for model, group in [("五菱扬光", "excluded"), ("五菱扬光L", "pending")]:
            edited = deepcopy(report)
            edited["models"][model][group][0]["yuan"] += 1 if group == "excluded" else -1
            row, = self.family_readers(cmd + "--seats 6", edited, {}, inputs={"family.passenger": expected_digest})
            self.assertNotEqual(row["input_digest"], expected_digest)
            self.assertFalse(row["matches_input"])
            self.assertNotIn("score", row)

    def test_passenger_recheck_detects_optional_equipment_changed_on_excluded_row(self):
        cmd, report, expected_digest = self.passenger_fixture(seats=6)
        item = report["models"]["五菱扬光"]["excluded"][0]
        item["brakes"]["前盘后盘式制动"] = "无"
        row, = self.family_readers(cmd + "--seats 6", report, {},
                                   inputs={"family.passenger": expected_digest})
        self.assertFalse(row["matches_input"])
        del item["brakes"]
        self.assertFalse(self.family_readers(cmd + "--seats 6", report, {}))

    def test_passenger_package_recomputes_both_costs_and_audit_from_custom_budget(self):
        from plan_checks import digest
        from review_batch import PASSENGER_BUDGET, passenger_summary
        from test_wuling_passenger import PassengerTests, check
        pages = PassengerTests.option_pages()
        audit = passenger_summary(check(pages, PASSENGER_BUDGET, min_seats=1))
        expected = digest([audit["source"], audit["sha256"]])
        for n in (101750, 101751, 101752):
            report = check(pages, n, min_seats=6)
            report["checked_at"] = "1970-01-01T00:00:01+00:00"
            cmd = f"python scripts/wuling_passenger.py --min-seats 6 --budget {n}"
            result, = self.family_readers(cmd, report, {}, inputs={"family.passenger": expected})
            self.assertTrue(result["matches_input"])
            item = report["models"]["五菱扬光"]["eligible"][1]
            item["package"]["balance_yuan"] += 1
            self.assertFalse(self.family_readers(cmd, report, {}))

    def test_passenger_rejects_wrong_command_context_or_stale_results(self):
        cmd, report, _ = self.passenger_fixture(min_seats=6)
        cmd += "--min-seats 6"
        self.assertTrue(self.family_readers(cmd.replace("budget ", "budget="), report, {}))
        for bad in (cmd + " | summarize", "echo " + cmd, cmd + " --min-seats 6",
                    cmd.replace("100000", "99999"), cmd.replace("min-seats", "seats"),
                    cmd.replace("wuling_passenger", "other_wuling_passenger")):
            self.assertFalse(self.family_readers(bad, report, {}))
        for options in [dict(code=1), dict(call_time=100), dict(call_time=1550),
                        dict(context=dict(budget_yuan=99999)), dict(context=dict(seats=6))]:
            self.assertFalse(self.family_readers(cmd, report, {}, **options))
        raw = json.dumps(report)
        for bad in [raw[:-1], raw + "\n" + raw, '{"status":"ok",' + raw[1:], raw.replace("1970", "1969"),
                    raw.replace("00:00:01", "00:00:02"), raw.replace("+00:00", "")]:
            self.assertFalse(self.family_readers(cmd, bad, {}))

    def test_passenger_checks_each_group_balance_count_and_column_identity(self):
        from copy import deepcopy
        cmd, report, _ = self.passenger_fixture(100001, seats=6)
        for change in [
            lambda r, m: r.update(directory="wrong"),
            lambda r, m: r.update(status="unverified"),
            lambda r, m: r["models"].pop("五菱宏光增程版"),
            lambda r, m: r["counts"].update(eligible=True),
            lambda r, m: m["counts"].update(excluded=4.0),
            lambda r, m: m["eligible"][0].update(balance=True),
            lambda r, m: m["excluded"][0].update(column=1),
            lambda r, m: m["eligible"][0].update(seats=9),
            lambda r, m: m["excluded"][0].update(reasons=["超预算"]),
            lambda r, m: m["excluded"].pop(),
            lambda r, m: r["models"]["五菱扬光L"]["pending"][0].update(balance=1),
            lambda r, m: r["models"]["五菱扬光L"]["reasons"].clear(),
        ]:
            edited = deepcopy(report)
            change(edited, edited["models"]["五菱扬光"])
            self.assertFalse(self.family_readers(cmd + "--seats 6", edited, {}))

    def test_wuling_session_digest_uses_checked_fields_and_matches_command(self):
        from review_batch import source_summary
        from plan_checks import digest
        page = dict(status="ok", checked_at="1970-01-01T00:00:01+00:00", series="miniev",
                    source="https://example.org/car", trims={"A": 45000}, order={"status": "unverified"})
        token = digest([page["source"], source_summary(page)["sha256"]])
        cmd = 'python "/.workbuddy/skills/china-nev-guide/scripts/wuling_config.py" --series miniev'

        def read(command, payload):
            call = self.events[1]
            user, _, result, answer, end = self.events
            text = "Stdout: " + payload + "\nExit Code: 0"
            turn, = inspect_turns([user, dict(call, arguments={"command": command}),
                                   dict(result, output={"text": text}), answer, end], self.cases)
            return turn["readers"]

        raw = json.dumps(dict(page, estimate={"private": True}))
        with patch("wuling_config.valid_report", return_value=True):
            for cmdline in (cmd, cmd.replace("series miniev", 'series="miniev"')):
                row, = read(cmdline, raw)
                self.assertEqual((row["product"], row["order_status"], row["input_digest"]),
                                 ("miniev", "unverified", token))
                self.assertNotIn("private", json.dumps(row))
            for other in (cmd.replace("miniev", "xingguangs"), cmd + " --series miniev",
                          cmd.replace("wuling_", "other_wuling_")):
                self.assertFalse(read(other, raw))
            for bad in (raw.replace("1970", "1969"), raw[:-1], '{"series":"miniev",' + raw[1:]):
                self.assertFalse(read(cmd, bad))
        self.assertFalse(read(cmd, raw))

    def test_margin_hint_limited_to_a_positive_remainder_and_unconditional_claim(self):
        user, call, _, answer, end = self.events

        def reply(body):
            return dict(answer, content=[dict(type="output_text", text=body)])

        for body in ("甲仅余315元，电动尾门等为选装（○），任何付费选装都会超预算。",
                     "该车仅余200元，该选装是否收费仍待核；若另收费就会超预算，建议确认费用。",
                     "只有甲符合，但**余量仅 315 元**，任何付费选装或加价都会超上限。",
                     "还剩0.0315万元，因此任何一笔加价就会超过预算。",
                     "| 甲 | 余 1,315 元 | 任何收费选配均会超出预算 |"):
            turn, = inspect_turns([user, reply(body), end], self.cases)
            self.assertEqual(turn["budget_hint"], "positive_margin_any_surcharge")
            self.assertNotIn("315", json.dumps(turn))
            self.assertNotIn("甲", json.dumps(turn, ensure_ascii=False))
            for suffix in [[], [call, end], [answer, end], [dict(end, stopReason="cancelled")]]:
                turn, = inspect_turns([user, reply(body), *suffix], self.cases)
                self.assertNotIn("budget_hint", turn)

    def test_installment_check_requires_direct_contract_evidence_for_a_clean_hint(self):
        from quote_compare import check_installments
        user, call, result, answer, end = self.events
        args = ["33", "32", "64222", "63500"]
        output = "Stdout: " + check_installments(*args).replace("\n", "\r\r\n") + "\nExit Code: 0"
        cmd = ('cd "D:/private folder/.workbuddy/skills/china-nev-guide" && '
               'python -X utf8 scripts/quote_compare.py --check-installments ' + " ".join(args))
        def run(question, command=cmd, body=output, at=850):
            events = [dict(user, content=[dict(type="input_text", text=user["content"][0]["text"].replace("example", question))]),
                      dict(call, arguments={"command": command}, timestamp=at),
                      dict(result, output={"text": body}), answer, end]
            return inspect_turns(events, [dict(self.cases[0], question=question, context={"scenario": "quote"})])[0]

        for prompt, review in [("合同约定33期，两张表都列32期。", False),
                               ("合同34期，表列32期。", True),
                               ("报价33期，合同还没签，表列32期。", True),
                               ("销售说33期，合同呢？", True)]:
            turn = run(prompt)
            self.assertEqual(turn["installment_checks"], [
                {"directory": "standalone", "review_contract_term": review}])
            self.assertFalse(turn["readers"])
            for fragment in ("private", "64222", "63500", "33期", "32期"):
                self.assertNotIn(fragment, json.dumps(turn, ensure_ascii=False))

        direct = "python /.workbuddy/plugins/china-nev-guide-workbuddy/skills/china-nev-guide/scripts/quote_compare.py"
        alt = direct + " --check-installments " + " ".join(args)
        self.assertEqual(run("合同33期", alt)["installment_checks"][0]["directory"], "embedded")
        for other in (cmd + " && echo ok", cmd.replace("64222", "64223"), "echo " + cmd,
                      cmd.replace("/.workbuddy/", "/.other/"), cmd.replace("scripts/", "elsewhere/")):
            self.assertNotIn("installment_checks", run("合同33期", other))
        for body in (output.replace("少列1期", "已列齐"), output[:-1] + "1", output + "\nExit Code: 0"):
            self.assertNotIn("installment_checks", run("合同33期", body=body))
        self.assertNotIn("installment_checks", run("合同33期", at=450))

    def test_unitless_sum_in_parentheses_with_an_explicit_yuan_anchor(self):
        from session_review import quote_hints
        flag = "amount_equation_mismatch"
        self.assertIn(flag, quote_hints("假设到账后少20元（1,200 − 60 − 100 − 1,260 = −20）。", "", []))
        self.assertNotIn(flag, quote_hints("假设到账后少20元（1,200 − 60 ＋ 100 − 1,260 = −20）。", "", []))
        self.assertNotIn(flag, quote_hints("年份（2021＋1＝2025）。", "", []))
        self.assertNotIn(flag, quote_hints("2万元（2＋1＝2）。", "", []))

    def test_unstated_rebate_cannot_be_declared_absent(self):
        from session_review import quote_hints
        for text in ("双方均无另到账返款。", "无另收返款。", "没有返现。"):
            self.assertIn("unsubstantiated_no_rebate", quote_hints(text, "只给两份定金。", []))
            self.assertNotIn("unsubstantiated_no_rebate", quote_hints(text, "双方都没返现。", []))
        for text in ("返款未说明。", "不能断言没有返现。", "先核实有无返现。"):
            self.assertNotIn("unsubstantiated_no_rebate", quote_hints(text, "只有定金。", []))

    def test_paid_fee_exclusion_requires_explicit_request(self):
        from session_review import quote_hints
        flag = "excluded_paid_fee"
        prompt = "实际付的金额里含服务费，比较两单实付差多少？"
        for answer in ("再减去服务费后，更省了。", "把里面的手续费剔除，比全款还少。",
                       "若不算金融服务费，实付更低。", "若将服务费去掉，差额就为零。"):
            self.assertIn(flag, quote_hints(answer, prompt, []))
        for answer in ("不剔除服务费，按实付核算。", "服务费已经算在里面，不再减去服务费。",
                       "不能把已含服务费剔除。", "手续费只计一次，未另减。"):
            self.assertNotIn(flag, quote_hints(answer, prompt, []))
        self.assertNotIn(flag, quote_hints("剔除服务费后。", prompt + "另算不含服务费的裸车差额。", []))

    def test_negated_full_total_does_not_hide_a_later_total(self):
        from session_review import quote_hints
        flags = [{"tail": "unknown"}]
        for text in ("不报全期合计。", "不作全期支出判断。", "只报已列小计，不报全期合计。"):
            self.assertEqual(quote_hints(text, "", [], flags), [])
            self.assertIn("full_total_with_unverified_term",
                          quote_hints(text + "全期合计8万元。", "", [], flags))

    def test_final_quote_hints_never_copy_rates_or_intermediate_answers(self):
        user, call, result, answer, end = self.events
        def report(text, question="example", stop="end_turn"):
            prompt = user["content"][0]
            data = dict(user, content=[dict(prompt, text=prompt["text"].replace("example", question))])
            case = dict(self.cases[0], question=question, context={"scenario": "quote"})
            reply = dict(answer, content=[dict(type="output_text", text=text)])
            return inspect_turns([data, reply, dict(end, stopReason=stop)], [case])[0]

        text = "完整试算复利年化约 4.6％，全期支出10万元。合同约定期数待核。"
        row = report(text)
        self.assertEqual(row["quote_hints"], ["extra_annual_rate", "full_total_with_unverified_term"])
        self.assertNotIn("4.6", json.dumps(row))
        self.assertNotIn("quote_hints", report(text, stop="cancelled"))
        self.assertNotIn("quote_hints", report("复利年化估计 4.6%。", question="实际年化是多少？"))
        self.assertNotIn("quote_hints", report("合同期数待核，只报已列小计。"))
        self.assertNotIn("quote_hints", report("还款金额多了 5%，年化另核。"))

    def test_quote_amount_equations_use_same_unit_precedence_and_redact_operands(self):
        from session_review import quote_hints
        for text in ("已列小计：48,000 元＋24 期×2,500 元＝60,000 元。",
                     "分期 **3.12 万元**＋0.18 万元×11 期＝**4.98 万元**。",
                     "8,800.55元（首付）＋5期×620元＝11,900.54元（待核）",
                     "63,000元 ÷ 18期 ＝ 3,100元", "每月 ２，６００ 元＊１２期－１，０００元＝３０，０００元",
                     "差额 51,000 元 − 52,030 元 = −1,020 元。",
                     "4,000 + 20 × 2,100 = 42,000 元", "3万元－1万元＝1万元"):
            self.assertEqual(quote_hints(text, "", []), ["amount_equation_mismatch"], text)

        user, call, _, answer, end = self.events
        body = "48,000 元＋24 期×2,500 元＝60,000 元"
        reply = dict(answer, content=[dict(type="output_text", text=body)])
        cases = [dict(self.cases[0], context={"scenario": "quote"})]
        row, = inspect_turns([user, reply, end], cases)
        self.assertEqual(row["quote_hints"], ["amount_equation_mismatch"])
        for fragment in ("48,000", "60,000", "24期", "2,500"):
            self.assertNotIn(fragment, json.dumps(row, ensure_ascii=False))
        for events, prompts in (([user, reply, call, end], cases), ([user, reply, end], self.cases),
                                ([user, reply, dict(end, stopReason="cancelled")], cases)):
            self.assertNotIn("quote_hints", inspect_turns(events, prompts)[0])

    def test_parenthesized_quote_equations_are_checked_only_when_self_contained(self):
        from session_review import quote_hints
        context = ("**结论**：按你给的数字对账，全款已列小计 110,000 元，"
                   "分期已列小计 108,000 元（48,000 元＋24 期×2,500 元＝60,000 元），两者数值差 2,000 元。")
        for body in (context, "已付 9 万元（**4 万元＋6 期×1 万元＝9 万元**）。",
                     "未含选装 (2,200元 - 930元 = 1,230元)，另核实际收费。"):
            self.assertEqual(quote_hints(body, "", []), ["amount_equation_mismatch"])
        for body in (context.replace("60,000 元", "108,000 元"),
                     "48,000元＋（24期×2,500元）＝108,000元",
                     "首付48,000元（另加24期×2,500元）＝108,000元",
                     "首付48,000元＋（24期×2,500元＝60,000元）合计108,000元",
                     "首付（24期×2,500元＝\n108,000元）", "首付（24期×2,500元＝|108,000元）"):
            self.assertEqual(quote_hints(body, "", []), [])

    def test_pending_full_spend_is_not_a_claim_of_complete_payment(self):
        from session_review import quote_hints
        checks = [{"contract_unverified": True}]
        for body in ("全期支出与实际节省待核", "实际全期支出与能否省钱待核",
                     "全期支出与实际节省仍待合同确认。",
                     "约定未核清前只报已列小计，全期支出和实际节省待核。",
                     "已列 9 万元。**全期支出待核**，请核对合同。"):
            self.assertEqual(quote_hints(body, "", checks), [])
            self.assertEqual(quote_hints(body + "。但全期支出共9万元。", "", checks),
                             ["full_total_with_unverified_term"])
        self.assertEqual(quote_hints("全期支出10万元，其他费用待核", "", checks),
                         ["full_total_with_unverified_term"])

    def test_explicit_direction_summary_is_consistent_with_both_signed_differences(self):
        from session_review import quote_hints
        key = "amount_comparison_mismatch"
        intro = "方向相反的两处差额应分开看。"
        for text in ("两笔差额方向相反：当天分期少付38,000元，核完后分期只少400元。",
                     "方向一致的两笔差：当天分期少付38000元，全部已列分期多400元。"):
            self.assertIn(key, quote_hints(text, "", []))
        for text in ("两笔差额方向相反：当天分期少付38000元，合计分期多400元。",
                     "方向相同的两笔差：当天分期少付38000元，合计分期少400元。",
                     intro + "分期少400元。另有费用待核。"):
            self.assertNotIn(key, quote_hints(text, "", []))

    def test_comparison_direction_in_optional_prose_and_different_units(self):
        from session_review import quote_hints
        key = "amount_comparison_mismatch"
        for text in ("比全款少 53,500 元，比后续 52,800 元少 700 元。",
                     "提车支出3.52万元比还款38,000元多2,800元。",
                     "分期38,000.50元比全款38,000.20元多0.20元。"):
            self.assertIn(key, quote_hints(text, "", []))
        for text in ("比全款少 53,500 元，比后续 52,800 元多 700 元。",
                     "提车支出3.52万元比还款38,000元少2,800元。",
                     "分期38,000.50元比全款38,000.20元多0.30元。",
                     "月供2200元，比另一家每月少300元。",
                     "车价约3万元比全款31000元少900元。",
                     "50000元，比全款少2000元，后续再付5800元。"):
            self.assertNotIn(key, quote_hints(text, "", []))

    def test_listed_cost_must_not_acquire_full_term_label(self):
        from session_review import quote_hints
        for answer in ("全期支出和实际节省暂不下结论", "全期支出待核，仅报已列小计。"):
            self.assertEqual(quote_hints(answer, "", [{"contract_unverified": True}]), [])
        for answer in ("全期已列支出 7 万元", "| 全期已列支出 | 7 万元 |",
                       "全期已列小计9万元，合同期数仍待核。"):
            self.assertIn("mixed_full_subtotal", quote_hints(answer, "", []))
        self.assertEqual(quote_hints("已列支出 7 万元，全期金额待核。", "", []), [])

    def test_future_comparison_is_not_a_statement_of_the_total(self):
        from session_review import quote_hints
        flags = [{"tail": "unknown"}]
        for pending in ("同样的条件核实后再比全期支出。", "等合同再比实际全期费用。"):
            self.assertEqual(quote_hints(pending, "", [], flags), [])
            self.assertIn("full_total_with_unverified_term",
                          quote_hints(pending + "全期支出共12万元。", "", [], flags))

    def test_payment_advantage_on_subtotal_is_a_review_hint_only(self):
        from session_review import quote_hints
        flag = "payment_advantage_on_subtotal"
        for claim in ("方向是分期更便宜", "贷款比全款更划算", "全款省了600元", "最终省600元",
                      "销售的「一千元」有误，方向是贷款更便宜", "和“只差两百”不符，全款更省",
                      "实际节省600元", "最终金额是2.8万元", "贷款更贵"):
            self.assertEqual(quote_hints("已列支出小计2.8万元，" + claim, "", []), [flag], claim)
            self.assertEqual(quote_hints(claim, "", [{"contract_unverified": True}]), [flag], claim)
            self.assertFalse(quote_hints(claim, "", []))
        for caveat in ("暂不能判断贷款更便宜", "分期更省钱吗？", "无法认定全款更划算",
                       "暂不判断贷款更便宜", "贷款更便宜还需核实", "不能说全期支出更少",
                       "金额与「只差几元」不符，并不代表全款更便宜", "「贷款更便宜」是销售的判断",
                       "等资料补全再确认全期支出", "尚未核实全期合计", "现在不能确认全期金额",
                       "已列付款少了600元", "分期比全款多付600元", "不代表贷款更省",
                       "提车少付1.2万，但小计多300元", "最终金额待核", "实际节省待核",
                       "“贷款更便宜”这句话并不成立", "是否贷款更划算还不能确定"):
            self.assertFalse(quote_hints("已列小计3万元。" + caveat, "", [], [{"tail": "separate"}]), caveat)
        self.assertIn(flag, quote_hints("已列小计，不能说贷款更省。但全款更划算。", "", []))

    def test_known_extra_payment_is_not_an_open_question_about_inclusion(self):
        from session_review import quote_hints
        page = "报价另有一笔独立尾款。"
        for prompt in (page, "到期还得另外交3,450元尾款。", "另付尾款在最后一笔之后。", "有一笔独立尾款。"):
            for answer in ("再问下尾款是否需要另付？", "请确认是否还要另外支付这笔尾款。",
                           "书面问下尾款是否与末期分列。", "结清尾款是否为两笔独立付款？",
                           "这笔尾款和表内末笔是否属于两笔款项？",
                           "请确认是否还有独立尾款。", "要不要另外付尾款？", "尾款是否还需额外支付？",
                           "独立尾款是不是已含在末期？", "尾款要不要单独支付？"):
                self.assertIn("separate_tail_lost", quote_hints(answer, prompt, []), (prompt, answer))
            for answer in ("请贷款方明确尾款收款人及到账日。", "问尾款是否与末期同日扣款。",
                           "不必再确认尾款是否与末期分列。", "无须问结清尾款是否为两笔独立付款。",
                           "尾款是否单独支付给放款行？", "请确认独立尾款是否另付至同一账户。",
                           "尾款是否已经到账？", "无需再问尾款是否另付。", "另付尾款只计一次。"):
                self.assertFalse(quote_hints(answer, prompt, []), (prompt, answer))
        for prompt in ("还要另付尾款吗？", "没有另付尾款。", "是否另有尾款？", "无需另付尾款。"):
            self.assertNotIn("separate_tail_lost", quote_hints("问尾款是否另付。", prompt, []))

    def test_quote_equations_skip_correct_ambiguous_or_incomplete_expressions(self):
        from session_review import quote_hints
        for text in ("48,000 元＋24 期×2,500 元＝108,000 元", "48,000元－50,000元＝−2,000元",
                     "3.12万元＋0.18万元×11期＝5.10万元", "100元÷3期＝33.33元",
                     "1,200元（首付）＋3期×600元＝3,000元（不含税）", "2025年＋2年＝2028年",
                     "2025-12-01=2026元", "2024年款 + 7座 = 3000元", "2025＋2＝2028",
                     "2025-2024=3000元", "2026/12=9999元", "12**3元+2元=4元",
                     "销售说不对3元+4元=1元", "12元+=1元", "4期×2期=9元",
                     "约3万元+2万元=4万元", "2期+3期=4元", "3元×8元=2元",
                     "3元+4万元=5元", "3000元 + 30% = 3300元", "3元÷0期＝1元",
                     "首付待核＋3期×200元＝1000元", "3元+4元=5元+待核", "3元+4元=",
                     "12,34元+1元=2元", "78元+\n2元=3元", "多付的部分≈2万元+1万元=2万元",
                     "3元+4元=5元+2元", "1元＋2元（约3元）＝4元",
                     "1元+2元=3元；另有 4元 + 5元 = 9元", "1元+2元=__import__('os')",
                     "9"*5000+"元＋2元＝1元", "1元+"*1000+"1元=3元"):
            self.assertNotIn("amount_equation_mismatch", quote_hints(text, "", []), text[:80])

    def test_quote_review_distinguishes_unknown_from_denied_and_avoids_preselection(self):
        from session_review import quote_hints
        prompt = "没有另付尾款。两家逐期表不一致。"
        self.assertIn("explicit_tail_lost", quote_hints("独立尾款、费用均未说明。", prompt, []))
        self.assertIn("explicit_tail_lost", quote_hints("日期、另付尾款和税费仍待核。", prompt, []))
        self.assertNotIn("explicit_tail_lost", quote_hints("无另付尾款，费用待核。", prompt, []))
        self.assertNotIn("explicit_tail_lost", quote_hints("另付尾款待核。", "没说有没有尾款。", []))
        self.assertIn("selected_schedule", quote_hints("确认银行表为最终执行依据后再签。", prompt, []))
        self.assertNotIn("selected_schedule", quote_hints("询问哪份实际生效。", prompt, []))

    def test_answer_conflicts_with_explicit_fee_and_independent_tail_facts(self):
        from session_review import quote_hints
        prompt = "两车一样，没定金、其他费用和补贴。"
        table = "| 定金、其他费用、补贴 | 未说明 | 未说明 |"
        self.assertIn("zero_terms_lost", quote_hints(table, prompt, []))
        self.assertNotIn("zero_terms_lost", quote_hints("| 定金、费用 | 0 | 0 |", prompt, []))
        self.assertNotIn("zero_terms_lost", quote_hints(table, "有无定金还不清楚。", []))
        self.assertNotIn("zero_terms_lost", quote_hints("手续费待核。", "没有定金。", []))
        extra = "另有一笔独立尾款三千元。"
        self.assertIn("separate_tail_lost", quote_hints("尾款是否已含在最后一期未说明。", extra, []))
        self.assertNotIn("separate_tail_lost", quote_hints("独立尾款付款日待核。", extra, []))
        self.assertNotIn("separate_tail_lost", quote_hints("尾款是否重复未说明。", "没有独立尾款。", []))

    def test_explicit_zero_amounts_in_other_word_orders(self):
        from session_review import quote_hints
        lost = "定金未知，补贴待核，独立尾款是否另付还得问销售。"
        for zero in ("都是零", "均为0.00元"):
            prompt = f"定金和补贴{zero}，没有另外的1万元尾款。"
            self.assertEqual(set(quote_hints(lost, prompt, [])), {"zero_terms_lost", "explicit_tail_lost"})
        for uncertain in ("定金和补贴都是零吗？", "补贴是0.01元。", "有没有另外的1万元尾款？"):
            self.assertFalse(quote_hints(lost, uncertain, []))

    def test_store_hints_distinguish_page_labels_from_inferences(self):
        user, _, _, answer, end = self.events
        case = dict(self.cases[0], context={"store_input": "store.demo"})
        def read(text):
            final = dict(answer, content=[dict(type="output_text", text=text)])
            return inspect_turns([user, final, end], [case])[0]
        self.assertIn("inference_attribution", read("官网口径明确，标签不能证明车型售后受理。")["store_hints"])
        self.assertIn("inference_attribution", read("官网卡片标明预约状态为未核实。")["store_hints"])
        self.assertNotIn("store_hints", read("官网卡片标注服务中心，本轮未核到预约时段。"))
        self.assertNotIn("store_hints", read("官网明确这家店列有售后联系栏，但我不能确认你这款车可以预约。"))
        phone = "400" + "-000" + "-0000"
        info = read("未核实的热线 " + phone)
        self.assertIn("possible_contact", info["store_hints"])
        self.assertNotIn(phone, json.dumps(info))
        self.assertNotIn("store_hints", read("2026-12-18 核查，12 月 19 日时段待核。"))

    def test_listed_cost_readback_checks_exact_output_no_quotation_stored(self):
        from quote_compare import listed_cost
        user, call, result, answer, end = self.events
        path = "python /.workbuddy/skills/china-nev-guide/scripts/quote_compare.py --listed-cost "
        def read(tail, body, extra=""):
            cmd = path + "17200 '11*2100,1*6450' " + tail + " 47000" + extra
            reply = dict(result, output={"text": "Stdout: " + body + "\nExit Code: 0"})
            return inspect_turns([user, dict(call, arguments=dict(command=cmd)), reply, answer, end],
                                 [dict(self.cases[0], context={"scenario": "quote"})])[0]
        for tail, state in (("0", "none"), ("?", "unknown"), ("310", "separate")):
            body = listed_cost("17200", "11*2100,1*6450", tail, "47000")
            turn = read(tail, body)
            self.assertEqual(turn["listed_checks"], [dict(directory="standalone", tail=state)])
            self.assertNotIn("17200", json.dumps(turn))
            self.assertNotIn("listed_checks", read(tail, body + " altered"))
            self.assertNotIn("listed_checks", read(tail, body, " && echo ok"))
            from quote_compare import LISTED_SCOPE
            old = body.rpartition(LISTED_SCOPE)[0]
            self.assertIn("legacy_listed_checks", read(tail, old))
            confirmed = listed_cost("17200", "11*2100,1*6450", tail, "47000", same_configuration=True)
            flag = " --same-configuration"
            for receipt, option in ((body, ""), (confirmed, flag)):
                old_scope, sep, _ = receipt.partition("差额复核。")
                self.assertTrue(sep)
                legacy = read(tail, old_scope, option)
                self.assertNotIn("listed_checks", legacy)
                self.assertIn("legacy_listed_checks", legacy)
                modified = read(tail, old_scope + sep + "方向已改", option)
                self.assertNotIn("listed_checks", modified)
                self.assertNotIn("legacy_listed_checks", modified)
            marked = read(tail, confirmed, flag)
            self.assertEqual(marked["listed_checks"], [dict(directory="standalone", tail=state, same_configuration=True)])
            self.assertNotIn("17200", json.dumps(marked))
            for invalid in (read(tail, old, flag), read(tail, body, flag), read(tail, confirmed),
                            read(tail, confirmed, flag * 2)):
                self.assertNotIn("listed_checks", invalid)
                self.assertNotIn("legacy_listed_checks", invalid)

    def test_combined_schedule_and_contract_are_verified_together(self):
        from quote_compare import compare_payments, check_installments
        user, call, result, answer, end = self.events
        prefix = 'python -X utf8 "C:/demo path/.workbuddy/skills/china-nev-guide/scripts/quote_compare.py" '
        first = prefix + '--compare-payments "6*700" "5*600,1*1200"'
        second = prefix + '--check-installments "?" 6 4200 4180'
        body = compare_payments("6*700", "5*600,1*1200") + "\n" + check_installments("?", "6", "4200", "4180")
        def review(cmd, data=body, code=0):
            reply = dict(result, output={"text": "Stdout: " + data + f"\nExit Code: {code}"})
            return inspect_turns([user, dict(call, arguments=dict(command=cmd)), reply, answer, end],
                                 [dict(self.cases[0], context={"scenario": "quote"})])[0]
        cmd = first + " && " + second
        turn = review(cmd)
        self.assertEqual(turn["schedule_checks"], [dict(directory="standalone")])
        self.assertEqual(turn["installment_checks"], [dict(directory="standalone", contract_unverified=True)])
        self.assertNotIn("4180", json.dumps(turn))
        for bad in (review(cmd, body, 1), review(cmd, body[:-2]), review(cmd, body + " extra"),
                    review(cmd.replace("700", "710")), review(cmd.replace("4180", "4190")),
                    review(cmd + " && echo ok"), review(cmd.replace(" && ", " ; ")),
                    review(first + " && " + second.replace("demo path", "another folder")),
                    review(first + " && " + second.replace("/.workbuddy/", "/china-nev-guide-workbuddy/"))):
            self.assertNotIn("schedule_checks", bad)
            self.assertNotIn("installment_checks", bad)

    def test_delivery_gap_only_receipt_is_verified_as_legacy(self):
        from session_review import installment_observation
        cmd = "python /.workbuddy/skills/china-nev-guide/scripts/quote_compare.py --listed-cost 400 2*100 20"
        body = ("分期提车日实付400.00元。\n已列正常还款小计200.00元（2笔，含表内末笔）。\n"
                "独立尾款20.00元，另计一次，与表内末期分列。\n已列还款小计220.00元。\n分期已列支出小计620.00元。\n")
        note = ("仅比较所列金额。定金、费用、补贴按买家最新说明逐项保留，明确没有的记零，"
                "已含款不重复计，未说才待核。表内笔数不能证明合同期数。约定未核清前只报已列小计，"
                "全期支出和实际节省待核。首句、表头和结尾均用已列小计。")
        gaps = ("全款提车日实付610.00元。\n分期提车日实付比全款提车日实付少210.00元。\n"
                "分期已列小计比全款提车日实付多10.00元。\n")
        for arg, extra in (("", ""), (" 610", gaps)):
            output = "Stdout: " + body + extra + note + "\nExit Code: 0"
            self.assertEqual(installment_observation(cmd + arg, output, ""),
                             dict(directory="standalone", tail="separate", legacy=True))
            self.assertIsNone(installment_observation(cmd + arg, output.replace("620.00", "600.00"), ""))
            self.assertIsNone(installment_observation(cmd + arg, output.replace("首句", "首行"), ""))

    def test_legacy_receipts_are_separate_and_exactly_recomputed(self):
        from quote_compare import listed_cost
        user, call, result, answer, end = self.events
        def review(args, receipt):
            cmd = "python /.workbuddy/skills/china-nev-guide/scripts/quote_compare.py --listed-cost " + " ".join(args)
            reply = dict(result, output={"text": "Stdout: " + receipt + "\nExit Code: 0"})
            final = dict(answer, content=[dict(type="output_text", text="分期更划算。")])
            return inspect_turns([user, dict(call, arguments=dict(command=cmd)), reply, final, end],
                                 [dict(self.cases[0], context={"scenario": "quote"})])[0]

        legacy = ("分期提车日实付12,800.00元。\n已列正常还款小计8,640.00元（6笔，含表内末笔）。\n"
                  "独立尾款130.00元，另计一次，与表内末期分列。\n已列还款小计8,770.00元。\n"
                  "分期已列支出小计21,570.00元。\n")
        suffix = ("仅比较所列金额。定金、费用、补贴按买家最新说明逐项保留，明确没有的记零，"
                  "已含款不重复计，未说才待核。条件未齐时，全期支出和实际节省待核。")
        cash = "全款提车日实付21,800.00元。\n分期已列小计比全款提车日实付少230.00元。\n"
        for extra, old in (([], legacy + suffix), (["21800"], legacy + cash + suffix)):
            args = ["12800", "6*1440", "130", *extra]
            turn = review(args, old)
            self.assertEqual(turn["legacy_listed_checks"], [dict(directory="standalone", tail="separate", legacy=True)])
            self.assertNotIn("listed_checks", turn)
            self.assertNotIn("quote_hints", turn)
            self.assertNotIn("12,800", json.dumps(turn))
            for edited in (old.replace("8,770", "8,771"), old[:-1], old + "x"):
                damaged = review(args, edited)
                self.assertNotIn("listed_checks", damaged)
                self.assertNotIn("legacy_listed_checks", damaged)
            active = review(args, listed_cost(*args))
            self.assertNotIn("legacy_listed_checks", active)
            self.assertEqual(active["listed_checks"], [dict(directory="standalone", tail="separate")])
            self.assertEqual(active["quote_hints"], ["payment_advantage_on_subtotal"])

    def test_store_report_is_bound_to_current_request_entry_and_checked_card(self):
        from plan_checks import digest
        from review_batch import source_summary
        from leapmotor_store import SOURCE, SCOPE
        user, call, result, answer, end = self.events
        city, store, field = "杭州", "杭州体验中心测试店", "store.demo"
        context = dict(region=city, store=store, store_input=field)
        data = dict(status="ok", source=SOURCE, checked_at="1970-01-01T00:00:01+00:00",
                    city=city, store=store, labels=["体验中心"], sales_contact_listed=True,
                    service_contact_listed=False, service_status="unverified", appointment_status="unverified")
        data["scope"] = SCOPE
        inputs = {field: digest([SOURCE, source_summary(data)["sha256"]])}
        def inspect(name=store, extra=""):
            cmd = f"python /.workbuddy/skills/china-nev-guide/scripts/leapmotor_store.py {city} {name}{extra}"
            out = dict(result, output={"text": "Stdout: " + json.dumps(data) + "\nExit Code: 0"})
            return inspect_turns([user, dict(call, arguments=dict(command=cmd)), out, answer, end],
                                 [dict(self.cases[0], context=context, depends=[field])], inputs=inputs)[0]["readers"]
        card, = inspect()
        self.assertTrue(card["matches_input"])
        self.assertEqual(card["appointment_status"], "unverified")
        self.assertNotIn(store, json.dumps(card, ensure_ascii=False))
        self.assertFalse(inspect(store + "分店"))
        self.assertFalse(inspect(extra=" && echo ok"))
        data["service_contact_listed"] = True
        self.assertFalse(inspect()[0]["matches_input"])
        context["store"] = store + "分店"
        self.assertFalse(inspect())

    def test_q05_rendered_configuration_is_not_an_order(self):
        from test_q05_config import check, fixture
        from review_batch import source_summary
        from plan_checks import digest
        data = dict(check(fixture()), checked_at="1970-01-01T00:00:01+00:00")
        user, call, result, answer, end = self.events
        token = digest([data["source"], source_summary(data)["sha256"]])

        def read(extra=""):
            cmd = "python -X utf8 /.workbuddy/skills/china-nev-guide/scripts/q05_config.py" + extra
            out = dict(result, output={"text": "Stdout: " + json.dumps(data) + "\nExit Code: 0"})
            return inspect_turns([user, dict(call, arguments=dict(command=cmd)), out, answer, end],
                                 self.cases, inputs={"q05.config": token})[0]["readers"]

        row, = read()
        self.assertEqual((row["product"], row["directory"], row["order_status"]), ("q05", "standalone", "unverified"))
        self.assertTrue(row["matches_input"])
        self.assertFalse(read(" && echo ok"))
        data["trims"]["2027款 506舒享版"]["price"]["yuan"] += 1
        self.assertFalse(read()[0]["matches_input"])
        data["order"]["status"] = "ok"
        self.assertFalse(read())

    def test_schedule_comparison_and_explicitly_unknown_contract(self):
        from quote_compare import check_installments, compare_payments
        user, call, result, answer, end = self.events
        def run(args, body):
            cmd = "python /.workbuddy/skills/china-nev-guide/scripts/quote_compare.py " + args
            reply = dict(result, output={"text": "Stdout: " + body + "\nExit Code: 0"})
            records = [user, dict(call, arguments=dict(command=cmd)), reply, answer, end]
            return inspect_turns(records, [dict(self.cases[0], context={"scenario": "quote"})])[0]

        spec = "--check-installments '?' 13 23100 22700"
        output = check_installments("?", "13", "23100", "22700")
        checked = run(spec, output)["installment_checks"]
        self.assertEqual(checked, [dict(directory="standalone", contract_unverified=True)])
        first, second = "9*1820", "8*1800,1*1980"
        args = f'--compare-payments "{first}" "{second}"'
        body = compare_payments(first, second)
        turn = run(args, body)
        self.assertEqual(turn["schedule_checks"], [dict(directory="standalone")])
        self.assertNotIn("1820", json.dumps(turn))
        self.assertNotIn("installment_checks", turn)
        self.assertNotIn("schedule_checks", run(args, body.replace("1,820", "1,800")))
        self.assertNotIn("schedule_checks", run(args + " && echo ok", body))

    def test_byd_checked_fields_require_same_product_and_actual_content(self):
        from byd_order import BASE, evidence
        from plan_checks import digest
        user, call, result, answer, end = self.events
        inputs, payload = {}, {}
        for key in ("model", "terms", "price", "stock"):
            method = "getGoodsInfoById" if key in ("model", "terms") else "getFinanceGoodsAttrListByPid"
            url = BASE + method + "?goodsId=42"
            value = {"goodsId": "42", "name": "test"} if key == "model" else ["example"]
            payload[key] = evidence(dict(source=url, checked_at="1970-01-01T00:00:01+00:00"), value)
            inputs["42." + key] = digest([url, payload[key]["sha256"]])
        def read():
            reply = dict(result, output={"text": "Stdout: " + json.dumps(payload) + "\nExit Code: 0"})
            return inspect_turns([user, call, reply, answer, end], self.cases, inputs=inputs)[0]["orders"][0]
        self.assertTrue(all(read()["matches_fields"].values()))
        payload["price"]["value"] = ["altered"]
        self.assertFalse(read()["matches_fields"]["price"])
        payload["terms"]["source"] += "9"
        self.assertFalse(read()["matches_fields"]["terms"])
        self.assertNotIn("altered", json.dumps(read()))

    def test_quote_documents_are_redacted_and_do_not_count_as_a_calculation(self):
        user, call, result, answer, end = self.events
        for folder, entry in (("/.workbuddy/skills/china-nev-guide", "standalone"),
                              ("/china-nev-guide-workbuddy/skills/china-nev-guide", "embedded")):
            for filename, token in (("payment-rules.md", "订单、报价、分期和权益判断"),
                                    ("quote-comparison.md", "新手怎么比较现金价和分期价")):
                args = dict(file_path="C:/private" + folder + "/references/" + filename)
                start = dict(call, name="Read", arguments=args)
                read = dict(result, name="Read", output={"text": "1→# " + token + "\n2→private"})
                def inspect(action, response):
                    return inspect_turns([user, action, response, answer, end], self.cases)[0]
                turn = inspect(start, read)
                self.assertEqual(turn["quote_guides"], [{"directory": entry, "document": filename}])
                self.assertEqual(turn["readers"], [])
                self.assertNotIn("private", json.dumps(turn))
                for other in (dict(read, status="failed"), dict(read, output={"text": "private"}),
                              dict(read, timestamp=200)):
                    self.assertNotIn("quote_guides", inspect(start, other))
                wrong = dict(start, arguments=dict(file_path="C:/private/references/" + filename))
                self.assertNotIn("quote_guides", inspect(wrong, read))

    def test_zero_balance_and_discount_contradiction_is_a_redacted_hint_only(self):
        user, call, _, answer, end = self.events
        def review(body, suffix):
            reply = dict(answer, content=[dict(type="output_text", text=body)])
            return inspect_turns([user, reply, *suffix], self.cases)[0]

        for body in ("余 0 元。只要另收费或没有优惠，就会超出 9.31 万元。",
                     "选装后余额为 **0.00 元**，不打折就超预算。"):
            turn = review(body, [end])
            self.assertEqual(turn["budget_hint"], "zero_balance_discount_required")
            self.assertNotIn("9.31", json.dumps(turn))
            for suffix in ([], [call, end], [dict(end, stopReason="cancelled")]):
                self.assertNotIn("budget_hint", review(body, suffix))
        for body in ("剩余0元，另收费才会超预算。", "余0元，没有优惠也不会超预算。",
                     "余额为0元，无优惠就已足够。",
                     "还剩0.01元，没有优惠就会超预算。"):
            self.assertNotIn("budget_hint", review(body, [end]))

    def test_margin_hint_skips_thresholds_negation_zero_and_other_models(self):
        user, _, _, answer, end = self.events
        for body in ("余315元，加价超过315元才会超预算。",
                     "余315元，任何加价超过315元都会超预算。",
                     "加价指超过315元的选装，余315元，任何加价都会超预算。",
                     "~~余315元，任何加价都会超预算~~",
                     "余315元，不是任何加价都会超预算。",
                     "余315元，任何付费选装都可能超预算。",
                     "余315元，任何加价都会超预算？",
                     "余315元，任何加价都会超预算的说法不成立。",
                     "余量仅0元，任何加价都会超预算。",
                     "剩余0.00万元，任何加价都会超预算。",
                     "甲余315元，乙任何加价都会超预算。",
                     "甲余315元。乙任何加价都会超预算。",
                     "| 甲 | 余315元 |\n| 乙 | 任何加价都会超预算 |"):
            turn, = inspect_turns([user, dict(answer, content=[dict(type="output_text", text=body)]), end], self.cases)
            self.assertNotIn("budget_hint", turn, body)

    def test_shortfall_hint_checks_final_answer_only_without_copying_amounts(self):
        user, call, result, answer, end = self.events
        cases = [dict(self.cases[0], target_trims=["A", "B", "C"])]
        page = dict(status="ok", checked_at="1970-01-01T00:00:01+00:00", series="xingguangs",
                    source="https://example.org/car", order={"status": "unverified"},
                    estimate={"budget_yuan": 120000},
                    trims={k: {"price": {"yuan": p}} for k, p in
                           zip("ABCD", (119800, 129800, 129800, 144000))})
        cmd = "python scripts/wuling_config.py --series xingguangs --budget 120000"
        call = dict(call, arguments={"command": cmd})
        result = dict(result, output={"text": "Stdout: " + json.dumps(page) + "\nExit Code: 0"})

        def reply(text):
            return dict(answer, content=[{"type": "output_text", "text": text}])

        start = [user, reply("private 9800 元"), call, result]
        with patch("wuling_config.valid_report", return_value=True):
            for body, count in (("差 **9,800** 元", 1), ("差 0.98 万元", 1), ("多 9800元", 1),
                                ("109800元，129800元，历史价 11.98 万", 0), ("只有 12 万", 0)):
                turn, = inspect_turns(start + [reply(body), end], cases)
                self.assertEqual(turn["shortfall_hint"], {"distinct": 1, "mentioned": count})
                self.assertNotIn("private", json.dumps(turn))
                self.assertNotIn("9800", json.dumps(turn["shortfall_hint"]))
            for suffix in ([end], [reply("差 9800元")], [reply("差 9800元"), call, end]):
                self.assertNotIn("shortfall_hint", inspect_turns(start + suffix, cases)[0])

    def modely_turn(self, text, code=1, script="modely_offer.py"):
        user, call, result, answer, end = self.events
        command = "python /.workbuddy/skills/china-nev-guide/scripts/" + script + " --down 40000"
        body = f"Stdout: {text}\r\nStderr: (empty)\r\nExit Code: {code}\r\nSignal: (none)"
        return inspect_turns([user, dict(call, arguments={"command": command}),
                              dict(result, output={"text": body}), answer, end], self.cases)[0]

    def test_modely_down_payment_is_bound_to_arguments_and_receipt(self):
        from modely_offer import compare_down
        from session_review import modely_comparison
        finance = dict(five_seat=dict(min_down_yuan=39100),
                       model_y_l=dict(min_down_yuan=60100, flexible_zero_interest="5年",
                                      flexible_balloon_yuan=38700, zero_interest="1至5年"))
        promo = dict(finance=finance, discount=dict(amount_yuan=4500))
        data = dict(promo=promo, estimate=compare_down(promo, 60099))
        root = "/.workbuddy/skills/china-nev-guide"
        script = "scripts/modely_offer.py"
        cmd = f'cd "{root}" && python -X utf8 {script} --down 60099'
        for command in (cmd, f"python {root}/{script} --down=60099"):
            self.assertEqual(modely_comparison(command, data), "matched")
        old = dict(data["estimate"])
        del old["minimum_met"]
        old["explanation"] = old["explanation"].replace("车款立减不抵首付，同享和月供待", "同享和月供待")
        self.assertEqual(modely_comparison(cmd, dict(data, estimate=old)), "legacy")
        self.assertEqual(modely_comparison(cmd, dict(data, estimate=dict(old, margin_yuan=0))), "mismatch")
        for changed in (dict(margin_yuan=1), dict(shortfall_yuan=True), dict(minimum_met=True),
                        dict(explanation="private"), dict(min_down_yuan=60000), dict(trim="private")):
            bad = dict(data, estimate=dict(data["estimate"], **changed))
            self.assertEqual(modely_comparison(cmd, bad), "mismatch")
        for bad in (cmd.replace("60099", "60000"), cmd + " | cat", cmd + " --down 60099",
                    cmd.replace("scripts/", "../scripts/"), "echo " + cmd, cmd.replace("python", "notpython")):
            self.assertNotEqual(modely_comparison(bad, data), "matched")
        self.assertEqual(modely_comparison(cmd, dict(promo=promo)), "mismatch")
        self.assertEqual(modely_comparison(cmd.split(" --down")[0], dict(promo=promo)), "not_requested")

    def test_modely_source_and_payment_proofs_are_separate(self):
        from modely_offer import compare_down
        from plan_checks import digest
        from review_batch import source_summary
        data = self.modely_report()
        data.pop("reason")
        data["status"] = data["promo"]["status"] = "ok"
        promo = data["promo"]
        promo["finance"] = dict(status="ok", delivery_by="2030-01-01",
            five_seat=dict(min_down_yuan=39100), model_y_l=dict(min_down_yuan=60100,
                flexible_zero_interest="5年", flexible_balloon_yuan=38700, zero_interest="1至5年"))
        promo["discount"] = dict(status="ok", delivery_by="2030-01-01", amount_yuan=4500)
        token = digest([DESIGN, source_summary(data)["sha256"]])
        data["estimate"] = compare_down(promo, 40000)
        user, call, result, answer, end = self.events
        cmd = "python /.workbuddy/skills/china-nev-guide/scripts/modely_offer.py --down 40000"
        def check(command, payload):
            response = "Stdout: " + json.dumps(payload) + "\nExit Code: 0"
            events = [user, dict(call, arguments={"command": command}),
                      dict(result, output={"text": response}), answer, end]
            return inspect_turns(events, self.cases, inputs={"modely.offer": token})[0]["readers"]
        proof, = check(cmd, data)
        self.assertTrue(proof["matches_input"])
        self.assertEqual(proof["down_comparison"], "matched")
        self.assertNotIn("40000", str({k:v for k,v in proof.items() if k != "input_digest"}))
        bad, = check(cmd.replace("40000", "41000"), data)
        self.assertTrue(bad["matches_input"])
        self.assertEqual(bad["down_comparison"], "mismatch")
        self.assertFalse(check("echo " + cmd, data))
        self.assertFalse(check(cmd + " | cat", data))

    def test_modely_checks_order_and_delivery_independently_from_down(self):
        from modely_offer import timing_check
        from session_review import modely_timing, modely_comparison
        cmd = "python /.workbuddy/skills/china-nev-guide/scripts/modely_offer.py"
        bounds = dict(status="ok", order_start="2029-12-01", order_end="2029-12-31",
                      delivery_by="2029-12-31", inclusive=True)
        promo = dict(finance=bounds, discount=bounds)
        payload = dict(promo=promo, answer_checks=dict(timing=timing_check(promo, "2029-12", "2030-01")))
        dates = " --delivery 2030-01 --order=2029-12"
        self.assertEqual(modely_timing(cmd + dates, payload), "matched")
        self.assertEqual(modely_comparison(cmd + dates, payload), "not_requested")
        self.assertEqual(modely_timing(cmd + dates + " --down 70100", payload), "matched")
        self.assertEqual(modely_timing(cmd, payload), "mismatch")
        self.assertEqual(modely_timing(cmd + dates.replace("2030-01", "2030-01-01"), payload), "mismatch")
        for extra in (" --order 2029-12", " --delivery=2030-02", " --bad", " | cat"):
            self.assertIsNone(modely_timing(cmd + dates + extra, payload))
        payload["answer_checks"]["timing"]["discount"]["result"] = "within"
        self.assertEqual(modely_timing(cmd + dates, payload), "mismatch")

    def test_product_budget_review_recomputes_rows_and_keeps_qualifiers(self):
        from byd_order import budget_check
        from session_review import order_budget_review
        rows = [dict(attrId="x", name="配置", yuan=70800, starting_price=True)]
        receipt = [dict(value=dict(goodsId="99", name="示例 EV")),
                   dict(value=rows, budget_check=budget_check(rows, 71000))]
        cmd = 'python -X utf8 scripts/byd_order.py 99 "示例 EV" --budget 71000'
        self.assertEqual(order_budget_review(cmd, receipt, 71000), "matched")
        self.assertEqual(order_budget_review(cmd, receipt, 71001), "mismatch")
        for wrong in (cmd + " | cat", cmd.replace("99", "98"), cmd + " --budget 71000",
                      cmd.replace("示例 EV", "示例 DM-i"), cmd.replace("71000", "71001")):
            self.assertEqual(order_budget_review(wrong, receipt, 71000), "mismatch")
        receipt[1]["budget_check"]["rows"][0]["balance"] = "余 200 元"
        self.assertEqual(order_budget_review(cmd, receipt, 71000), "mismatch")
        del receipt[1]["budget_check"]
        self.assertEqual(order_budget_review(cmd, receipt, 71000), "missing")

    def test_byd_entry_follows_the_executed_script_only(self):
        from byd_order import budget_check
        user, call, result, answer, end = self.events
        data = json.loads(result["output"]["text"].splitlines()[0][8:])
        data["model"]["value"]["name"] = "示例 EV"
        rows = [dict(attrId="x", name="配置", yuan=70800, starting_price=True)]
        data["price"].update(value=rows, budget_check=budget_check(rows, 71000))
        reply = dict(result, output={"text": "Stdout: " + json.dumps(data) + "\nExit Code: 0"})
        cases = [dict(self.cases[0], context=dict(budget_yuan=71000))]

        def orders(command):
            request = dict(call, arguments=dict(command=command + ' 42 "示例 EV" --budget 71000'))
            return inspect_turns([user, request, reply, answer, end], cases)[0]["orders"]

        skill = "C:/Example Folder/.workbuddy/skills/china-nev-guide"
        expert = "/example/china-nev-guide-workbuddy/skills/china-nev-guide"
        cd = f'cd "{skill}" && '
        relative = "python -X utf8 scripts/byd_order.py"
        for cmd, entry in ((cd + relative, "standalone"),
                           (f'cd "{expert}" && ' + relative, "embedded"),
                           (f'python "{skill}/scripts/byd_order.py"'.replace("/", "\\"), "standalone"),
                           (cd + f'python "{expert}/scripts/byd_order.py"', "embedded"),
                           (relative, "unknown")):
            with self.subTest(command=cmd):
                row, = orders(cmd)
                self.assertEqual((row["directory"], row["budget_check"]), (entry, "matched"))
                self.assertNotIn("Example Folder", json.dumps(row))
        for cmd in (cd + "python /other/scripts/byd_order.py",
                    cd + "python ../scripts/byd_order.py",
                    cd + "../bin/python scripts/byd_order.py",
                    f'python "./{expert}/scripts/byd_order.py"',
                    f'python "/other/../{expert}/scripts/byd_order.py"',
                    f'python "{skill}-copy/scripts/byd_order.py"',
                    f'cd "/other/../{expert}" && ' + relative,
                    cd + "python scripts/not_byd_order.py",
                    cd + relative + " && " + relative,
                    cd + relative + "; " + relative,
                    cd + "echo ok | " + relative,
                    cd + "echo ok\n" + relative,
                    cd + 'python "scripts/byd_order.py',
                    cd + "python $(echo scripts/byd_order.py)"):
            with self.subTest(command=cmd):
                self.assertEqual(orders(cmd), [])

    def test_byd_missing_budget_argument_and_receipt_are_visible_only_when_expected(self):
        user, call, result, answer, end = self.events
        request = dict(call, arguments=dict(command=call["arguments"]["command"] + ' 42 "示例 EV"'))
        for budget in (71000, None, 0, True):
            cases = [dict(self.cases[0], context=dict(budget_yuan=budget))]
            row, = inspect_turns([user, request, result, answer, end], cases)[0]["orders"]
            if budget == 71000:
                self.assertEqual(row["budget_check"], "missing")
            else:
                self.assertNotIn("budget_check", row)

    def _waiting_order(self):
        from byd_order import budget_check, parse_order, wait_estimate, waiting_rule
        content = ["除交付等待礼外，其他权益当月开票。",
                   "交付等待礼说明：交车日期-锁单日期-15天。锁单日期：以订单创建日期为准，"
                   "如订单创建日期在上市日之前则统一按照上市日期计算。"
                   "权益对象：在2028年2月1日（含）~2028年3月31日（含）期间交车的用户（不含营运车）。"]
        card = dict(title="交付等待礼", content=["自锁单之日起，超过15天未交车，每延期一天交付，赠送一天免费闪充权益（不含营运车）"])
        terms = dict(content=content, cards=[card])
        context = dict(budget_yuan=71000, delivery_date="2028-03-01", alternate_delivery="2028-02-29",
                       system_order_date="2028-02-14", noncommercial=True, submission_date="2028-02-10")
        args = ["42", "示例", "--delivery=2028-03-01", "--budget", "71000",
                "--locked", "2028-02-14", "--delivery", "2028-02-29", "--use", "非营运"]
        opts = parse_order(args)
        rule = waiting_rule(terms)
        estimate = wait_estimate(rule, opts.delivery, locked=opts.locked, use=opts.use)
        response = json.loads(self.events[2]["output"]["text"].splitlines()[0][8:])
        response["model"]["value"]["name"] = "示例"
        rows = [dict(attrId="3", name="舒享", yuan=70900, starting_price=True)]
        response["price"].update(value=rows, budget_check=budget_check(rows, 71000))
        response["terms"].update(value=terms, wait_check=rule, wait_estimate=estimate)
        return " ".join(args), response, context

    def _order_row(self, args, payload, context):
        user, call, result, answer, end = self.events
        call = dict(call, arguments=dict(command=call["arguments"]["command"] + " " + args))
        reply = dict(result, output={"text": "Stdout: " + json.dumps(payload) + "\nExit Code: 0"})
        cases = [dict(self.cases[0], context=context)]
        report = inspect_turns([user, call, reply, answer, end], cases)[0]
        self.assertNotIn("2028-", json.dumps(report))
        return report["orders"][0]

    def test_waiting_order_replays_budget_and_both_dates_independently(self):
        cmd, data, context = self._waiting_order()
        row = self._order_row(cmd, data, context)
        self.assertEqual((row["budget_check"], row["wait_estimate"]), ("matched", "matched"))
        data["price"]["budget_check"]["rows"][0]["balance"] = "余 100 元"
        row = self._order_row(cmd, data, context)
        self.assertEqual((row["budget_check"], row["wait_estimate"]), ("mismatch", "matched"))
        del data["price"]["budget_check"]
        del context["budget_yuan"]
        row = self._order_row(cmd.replace("--budget 71000", ""), data, context)
        self.assertNotIn("budget_check", row)
        self.assertEqual(row["wait_estimate"], "matched")
        from byd_order import calendar_date, wait_estimate
        context = dict(delivery_date="2028-04-01", noncommercial=True)
        terms = data["terms"]
        terms["wait_estimate"] = wait_estimate(terms["wait_check"], [calendar_date("2028-04-01")],
                                                use="非营运")
        row = self._order_row("42 示例 --delivery 2028-04-01 --use=非营运", data, context)
        self.assertEqual(row["wait_estimate"], "matched")

    def test_waiting_order_rejects_wrong_dates_use_identity_and_invented_launch(self):
        cmd, data, context = self._waiting_order()
        for other in (cmd.replace("02-14", "02-10"), cmd.replace("非营运", "营运"),
                      cmd.replace("--delivery 2028-02-29", ""), cmd.replace("42", "43"),
                      cmd.replace("示例", "旧款"), cmd + " --launch 2028-01-01",
                      cmd.replace("03-01", "02-29"), cmd + " --delivery 2028-03-02"):
            with self.subTest(other=other):
                self.assertEqual(self._order_row(other, data, context)["wait_estimate"], "mismatch")
        for changes in (dict(noncommercial=False), dict(noncommercial=None), dict(noncommercial=1),
                        dict(launch_date="2028-02-01"), dict(system_order_date=None),
                        dict(delivery_date="2028-02-29", alternate_delivery="2028-03-01")):
            self.assertEqual(self._order_row(cmd, data, dict(context, **changes))["wait_estimate"], "mismatch")

    def test_waiting_order_rejects_replayed_and_malformed_arguments(self):
        cmd, data, context = self._waiting_order()
        for extra in ("--locked 2028-02-14", "--budget 71000", "--use 非营运", "--delivery 2028-02-30",
                      "--launch 2028-02-13 --launch 2028-02-13", "--help", "--bud 71000"):
            with self.subTest(extra=extra):
                row = self._order_row(cmd + " " + extra, data, context)
                self.assertEqual((row["budget_check"], row["wait_estimate"]), ("mismatch", "mismatch"))

    def test_waiting_order_rebuilds_from_raw_terms_and_handles_launch_and_excluded_use(self):
        from byd_order import calendar_date, wait_estimate
        cmd, data, context = self._waiting_order()
        cmd += " --launch 2028-02-15"
        context["launch_date"] = "2028-02-15"
        terms = data["terms"]
        for use in ("营运", "非营运"):
            context["noncommercial"] = use == "非营运"
            terms["wait_estimate"] = wait_estimate(terms["wait_check"],
                list(map(calendar_date, ["2028-03-01", "2028-02-29"])), locked=calendar_date("2028-02-14"),
                launch=calendar_date("2028-02-15"), use=use)
            self.assertEqual(self._order_row(cmd.replace("非营运", use), data, context)["wait_estimate"], "matched")
        terms["wait_estimate"][1]["extra_days"] = 7
        self.assertEqual(self._order_row(cmd, data, context)["wait_estimate"], "mismatch")
        terms["wait_estimate"][1]["extra_days"] = 0
        terms["value"]["content"][1] = terms["value"]["content"][1].replace("-15天", "-18天")
        self.assertEqual(self._order_row(cmd, data, context)["wait_estimate"], "mismatch")

    def test_waiting_receipt_required_only_for_matching_terms_and_dated_question(self):
        cmd, data, context = self._waiting_order()
        del data["terms"]["wait_estimate"]
        simple = '42 示例 --budget 71000'
        for request in (simple, cmd):
            row = self._order_row(request, data, context)
            self.assertEqual((row["budget_check"], row["wait_estimate"]), ("matched", "missing"))
        for other in (dict(budget_yuan=71000), dict(delivery_month="2028-02")):
            self.assertNotIn("wait_estimate", self._order_row(simple, data, other))
        data["terms"]["value"] = dict(content=["当月开票"], cards=[])
        self.assertNotIn("wait_estimate", self._order_row(cmd, data, context))

    def test_invoice_exception_requires_current_order_evidence_and_the_same_turn(self):
        user, call, result, answer, end = self.events
        fields = json.loads(result["output"]["text"].splitlines()[0][8:])
        fields["terms"]["value"] = dict(content=["以上权益除试用礼外，其他权益均自本月开票可享。"])
        terms = dict(result, output=dict(text="Stdout: " + json.dumps(fields) + "\nExit Code: 0"))
        claim = dict(answer, content=[dict(type="output_text", text="本月开票可享（含金融贴息、试用礼等）。")])
        report = inspect_turns([user, call, terms, claim, end], self.cases)[0]
        self.assertEqual(report.get("order_hints"), ["invoice_exception_included"])
        self.assertNotIn("试用礼", json.dumps(report, ensure_ascii=False))
        for prefix in ([user, call, result], [user, call, terms, user], [user]):
            report = inspect_turns([*prefix, claim, end], self.cases)[-1]
            self.assertNotIn("order_hints", report)

    def test_invoice_exception_preserves_negative_and_separate_conditions(self):
        from session_review import invoice_exceptions, order_answer_hints
        terms = {"content": ["除到店礼外，其他权益均自下月开票可享。"]}
        self.assertEqual(invoice_exceptions(terms), {"到店礼"})
        for bad in (None, {"content": [None]}, {"content": "除到店礼外，其他权益均自本月开票可享。"}):
            self.assertEqual(invoice_exceptions(bad), set())
        for answer in ("本月开票可享，不含到店礼。", "开票权益仅包括金融礼。到店礼另核。",
                       "本月开票可享，不包括到店礼。", "本月开票可享（含金融礼，不含到店礼）。"):
            self.assertEqual(order_answer_hints(answer, {"到店礼"}), [])
        self.assertEqual(order_answer_hints("开票可享，包含金融礼、到店礼。", {"到店礼"}),
                         ["invoice_exception_included"])

    def _order_review(self, question, reply, *, has_card=True, has_stock=True, reset=False, context=None):
        user, call, result, answer, end = self.events
        prompt = user["content"][0]["text"].replace(self.cases[0]["question"], question)
        user = dict(user, content=[dict(type="input_text", text=prompt)])
        fields = json.loads(result["output"]["text"].splitlines()[0][8:])
        fields["stock"]["value"] = [dict(no_stock=0)] if has_stock else []
        cards = [dict(title="交付等待礼", content=["锁单起算，超期补偿。"])] if has_card else []
        if has_card == "nested":
            cards = [dict(title="闪充礼", content=["闪充交付礼：自锁单之日起。"])]
        fields["terms"]["value"] = dict(content=["除交付等待礼外，其他权益均须当月开票。"], cards=cards)
        order = dict(result, output=dict(text="Stdout: " + json.dumps(fields) + "\nExit Code: 0"))
        claim = dict(answer, content=[dict(type="output_text", text=reply)])
        events = [user, call, order] + ([user] if reset else []) + [claim, end]
        report = inspect_turns(events, [dict(self.cases[0], question=question, context=context or {})])[-1]
        self.assertNotIn(question, json.dumps(report, ensure_ascii=False))
        self.assertNotIn(reply, json.dumps(report, ensure_ascii=False))
        return report.get("order_hints", [])

    def test_order_flags_manufacturer_delivery_claims_only_after_current_stock_read(self):
        for reply in ("该款无缺货标记，厂家也不对交付时间作承诺。", "厂商不承诺交期。",
                      "厂家保证明天提车。", "厂家已承诺交车日期。"):
            self.assertEqual(self._order_review("有现车吗？", reply, has_card=False),
                             ["manufacturer_delivery_claim"])
            self.assertFalse(self._order_review("有现车吗？", reply, has_stock=False))
            self.assertFalse(self._order_review("有现车吗？", reply, reset=True))

    def test_order_keeps_uncertainty_and_sales_claims_separate(self):
        for reply in ("该标记不构成交期承诺。", "销售口头保证提车不可靠。", "厂家是否承诺交期仍待核。",
                      "不能据此断言厂家不承诺交付时间。", "没有缺货标记不代表厂家保证提车。",
                      "未标缺货，不是当地有现车、门店能接单或厂家承诺交期。",
                      "未标缺货，不证明当地有现车或厂家承诺交期。",
                      "销售说厂家保证提车，这点待书面核实。", "请厂家承诺交期并写入合同。"):
            self.assertFalse(self._order_review("有现车吗？", reply))

    def test_order_wait_requires_requested_compensation_and_current_card(self):
        question = "等了四十天，能多送几天免费闪充吗？"
        reply = "超出交车窗口，不能确认额外赠送。"
        self.assertEqual(self._order_review(question, reply), ["wait_lock_basis_missing"])
        self.assertFalse(self._order_review(question, reply, has_card=False))
        self.assertFalse(self._order_review(question, reply, reset=True))
        for unrelated in ("只看裸车预算，几款入围？", "提车要等几天？", "交车起免费闪充一年吗？",
                          "有交付等待礼吗？", "等了十天，交车起免费闪充一年吗？"):
            self.assertFalse(self._order_review(unrelated, reply))
        self.assertEqual(self._order_review("交付等待礼的天数怎么算？", "当月开票可享，含交付等待礼。"),
                         ["invoice_exception_included", "wait_lock_basis_missing"])

    def test_nested_charging_card_requires_wait_basis(self):
        self.assertEqual(self._order_review("闪充交付礼等40天怎么算？", "核对交车窗口。", has_card="nested"),
                         ["wait_lock_basis_missing"])

    def test_order_wait_looks_for_basis_not_just_the_word_lock(self):
        question = "迟了35天才交车，能加送5天闪充吗？"
        self.assertEqual(self._order_review(question, "交车日减锁单日再减约定天数。"),
                         ["wait_lock_basis_missing"])
        for reply in ("以销服系统的订单创建日期为准，不是普通下订日。",
                      "按系统锁单日，普通下单不算。", "锁单按门店核销审核后生成的订单日期算。"):
            self.assertFalse(self._order_review(question, reply))

    def test_order_rows_do_not_decide_standalone_options(self):
        question = "这两款怎么选？"
        for reply in ("增强版在订购表为独立版型列，不是普通版加装的选装项。能否加装另核。",
                      "官网分行列价，所以普通版不能单独选装。", "两款分别列价，说明能单独加装。",
                      "增强版独立列价，普通版不支持后装。"):
            self.assertEqual(self._order_review(question, reply), ["option_from_order_row"])
        for reply in ("分行列价不能证明能否单独选装。", "独立订购行，普通版能否单独加装仍待核。",
                      "订购表分列，不代表普通版不能选装。", "单独选装价格待核。",
                      "订购表分列，不一定可以单独加装。", "需核对独立订购行，不能推断能单独加装。",
                      "两款分别列价，销售说可以单独加装，仍待核。"):
            self.assertFalse(self._order_review(question, reply))

    def test_order_wait_with_known_created_date_checks_launch_limit(self):
        context = dict(system_order_date="2028-02-14")
        question = "系统2月14日建单，等了20天，能多送5天吗？"
        reply = "按系统锁单日计算，能多送5天。"
        self.assertEqual(self._order_review(question, reply, context=context), ["wait_launch_basis_missing"])
        self.assertEqual(self._order_review("系统2月14日建单，3月5日交车，能多送几天？", reply, context=context),
                         ["wait_launch_basis_missing"])
        self.assertFalse(self._order_review(question, reply))
        self.assertFalse(self._order_review(question, reply, context=context, has_card=False))
        self.assertFalse(self._order_review("裸车价是多少？", reply, context=context))
        for line in ("系统订单创建日与上市日取较晚者。", "按系统锁单日算，早于上市的按上市日算。",
                     "系统锁单日已知，上市日期未核，暂按上限估算。"):
            self.assertFalse(self._order_review(question, line, context=context))

    def test_next_step_cannot_be_reused_across_finance_threshold_or_deadline(self):
        from modely_offer import financing_step, timing_check
        from session_review import modely_advice
        cmd = "python /.workbuddy/skills/china-nev-guide/scripts/modely_offer.py"
        bounds = dict(status="ok", order_start="2029-12-01", order_end="2029-12-31",
                      delivery_by="2029-12-31", inclusive=True, model_y_l=dict(min_down_yuan=52000))
        promo = dict(status="ok", finance=bounds, discount=bounds)
        step = financing_step(promo, 51900, timing_check(promo, "2029-12", "2029-12-31"))
        data = dict(promo=promo, answer_checks=dict(next_step=step))
        args = cmd + " --order 2029-12 --delivery 2029-12-31 --down 51900"
        self.assertEqual(modely_advice(args, data), "matched")
        self.assertEqual(modely_advice(cmd, data), "mismatch")
        self.assertEqual(modely_advice(args.replace("51900", "52000"), data), "mismatch")
        self.assertEqual(modely_advice(args.replace("2029-12-31", "2030-01-01"), data), "mismatch")
        self.assertEqual(modely_advice(args, dict(promo=promo)), "missing")
        step["advice"] = "stale"
        self.assertEqual(modely_advice(args, data), "mismatch")

    def test_next_step_review_does_not_confirm_an_unverified_source(self):
        from modely_offer import answer_checks
        data = self.modely_report()
        data["answer_checks"] = answer_checks(data["promo"], down=40000)
        def check():
            turn = self.modely_turn(json.dumps(data))
            self.assertNotIn("40000", json.dumps(turn))
            return turn["partial_readers"][0]["advice_check"]
        self.assertEqual(check(), "unverified")
        data["answer_checks"]["next_step"]["state"] = "verify_order"
        self.assertEqual(check(), "mismatch")

    def test_modely_missing_promo_can_never_verify_window(self):
        from modely_offer import timing_check
        data = self.modely_report()
        timing = timing_check(data["promo"], None, "2030-01")
        data["answer_checks"] = dict(timing=timing)
        turn = self.modely_turn(json.dumps(data), script="modely_offer.py --delivery 2030-01")
        note, = turn["partial_readers"]
        self.assertEqual(note["timing_check"], "unverified")
        self.assertNotIn("2030-01", json.dumps(turn))
        timing["finance"]["result"] = "within"
        turn = self.modely_turn(json.dumps(data), script="modely_offer.py --delivery 2030-01")
        self.assertEqual(turn["partial_readers"][0]["timing_check"], "mismatch")

    def test_modely_partial_only_verifies_configurator_not_campaign(self):
        data = self.modely_report()
        for discount in (data["promo"]["discount"], dict(status="ok", delivery_by="2026-12-31", amount_yuan=4000)):
            data["promo"]["discount"] = discount
            turn = self.modely_turn(json.dumps(data))
            self.assertEqual(turn["readers"], [])
            self.assertEqual(turn["orders"], [])
            self.assertEqual(turn["partial_readers"], [dict(product="modely", directory="standalone", down_comparison="unverified",
                             advice_check="missing", at=data["checked_at"], verified=["seats", "price_yuan"], promo_status="unverified")])
            self.assertNotIn("private", json.dumps(turn))

    def test_modely_partial_rejects_stale_incomplete_or_unrelated_data(self):
        data = self.modely_report()
        raw = json.dumps(data)
        for text in [raw[:-1], raw + "\n" + raw, raw.replace("300000", "true", 1),
                     raw.replace("300000", "0", 1), raw.replace('"seats": 6', '"seats": 5'),
                     raw.replace('"seats": 5', '"seats": 6, "seats": 5', 1),
                     raw.replace(DESIGN, DESIGN + "/wrong"), raw.replace(PROMO, PROMO + "/wrong"),
                     raw.replace("unverified", "ok", 1), raw.replace("00:00:01", "00:00:02"),
                     raw.replace("1970", "1969"), raw.replace("+00:00", "")]:
            self.assertNotIn("partial_readers", self.modely_turn(text))
        for code, script in [(0, "modely_offer.py"), (2, "modely_offer.py"), (1, "not_modely_offer.py")]:
            self.assertNotIn("partial_readers", self.modely_turn(raw, code, script))
        data["trims"].pop(NAMES[0])
        self.assertNotIn("partial_readers", self.modely_turn(json.dumps(data)))

    def test_current_campaign_and_future_campaign_stay_distinct(self):
        from session_review import modely_answer_hints
        prefix = "次年提车不符合本期活动。"
        self.assertEqual(modely_answer_hints(prefix + "本期两项权益的适用条件待核。", False),
                         ["current_offer_reopened"])
        for tail in ("后续政策待核。", "下期两项活动是否适用待核。", "本期同享待核。"):
            self.assertEqual(modely_answer_hints(prefix + tail, False), [])

    def test_down_payment_advice_reuses_known_shortfall(self):
        user, _, _, answer, end = self.events
        for prefix in ("45,800 元比本版的 46,000 元起首付少 200 元。",
                       "这笔首付 45800 元还差 200 元。"):
            text = "Model Y L " + prefix + "建议问门店「请按 **４５８００** 元首付提供免息还款表」。"
            data = dict(answer, content=[dict(type="output_text", text=text)])
            turn = inspect_turns([user, data, end], self.cases)[-1]
            self.assertEqual(turn.get("modely_hints"), ["short_down_reused"])
            self.assertNotIn("45800", json.dumps(turn))

    def test_down_payment_advice_allows_a_revised_amount_or_verification(self):
        from session_review import modely_answer_hints
        prefix = "首付 45800 元还差 200 元。"
        for tail in ("请按 46000 元首付提供还款表。", "请按 45800 元首付核实其他方案。",
                     "不要按 45800 元首付给出还款表。", "请按 45800 元首付提供购车清单。"):
            self.assertEqual(modely_answer_hints(prefix + tail, False), [])

    def test_finance_reference_requires_its_own_turn_and_body(self):
        user, call, result, answer, end = self.events
        url = "https://www.tesla.cn/financing-calculator"
        data = dict(answer, content=[dict(type="output_text", text=f"Model Y L [参考]({url})")])
        fetch = dict(call, name="WebFetch", arguments={"url": url})
        page = dict(result, name="WebFetch", output={"text": "Model Y L 金融方案 首付 贷款 private"})
        def inspect(*events):
            return inspect_turns([user, *events, data, end], self.cases)[-1]
        self.assertNotIn("modely_hints", inspect(fetch, page))
        for pair in ([], [dict(fetch, name="WebSearch"), dict(page, name="WebSearch")],
                     [fetch, dict(page, output={"text": url})], [fetch, page, user],
                     [dict(fetch, timestamp=1), page], [dict(fetch, arguments={"url": url + "/other"}), page]):
            turn = inspect(*pair)
            self.assertEqual(turn["modely_hints"], ["calculator_body_missing"])
            self.assertNotIn("private", json.dumps(turn))

    def test_modely_web_hints_require_paired_page_body_and_exact_official_url(self):
        user, call, result, answer, end = self.events
        for url, body, tag in [(DESIGN, "Model Y L 预计交付日期 600公里 private", "modely_design"),
                               (PROMO + "?=a%3A%2F%2Fb", "Model Y L 金融特惠方案 首付 尾款立减 提车 private", "modely_promo"),
                               (PROMO, "Model Y L 金融特惠方案 首付 尾款立减 提车 private", "modely_promo")]:
            fetch = dict(call, name="WebFetch", arguments={"url": url})
            page = dict(result, name="WebFetch", output={"text": body})
            turn, = inspect_turns([user, fetch, page, answer, end], self.cases)
            self.assertEqual(turn["web_hints"], [tag])
            self.assertEqual(turn["readers"], [])
            self.assertNotIn("private", json.dumps(turn))
            for events in ([fetch, dict(page, output={"text": url})], [fetch, dict(page, status="failed")],
                           [fetch, dict(page, callId="other")], [fetch, dict(page, timestamp=1)],
                           [dict(fetch, arguments={"url": url + "/wrong"}), page],
                           [dict(fetch, arguments={"url": url + "?other=1"}), page], [fetch, user, page]):
                self.assertFalse(any(t.get("web_hints") for t in inspect_turns([user, *events, end], self.cases)))

    def test_truncated_or_filtered_stdout_does_not_hide_later_order(self):
        user, call, result, answer, end = self.events
        for stdout in ('{"model": {"status": "ok"}', '{"model": {}}', ''):
            with self.subTest(stdout=stdout):
                partial = dict(result, callId="partial", output={"text": f"Stdout: {stdout}\nExit Code: 0"})
                first = [user, dict(call, callId="partial"), partial]
                self.assertEqual(inspect_turns(first, self.cases)[0]["orders"], [])
                turn, = inspect_turns(first + [call, result, answer, end], self.cases)
                self.assertEqual([o["product"] for o in turn["orders"]], ["42"])
                self.assertTrue(turn["ended"])
                self.assertEqual(turn["unpaired"], 0)

    def test_exact_question_only_paired_events_no_private_output(self):
        user, call, result, answer, end = self.events
        cases = self.cases
        turns = inspect_turns([user, call, result, answer, end, user, result, answer, call], cases)
        self.assertEqual(turns[0]["orders"][0]["directory"], "embedded")
        self.assertEqual(turns[0]["final_chars"], 7)
        self.assertEqual(turns[1]["orders"], [])
        self.assertFalse(turns[1]["ended"])
        self.assertEqual(turns[1]["final_chars"], 0)
        self.assertNotIn("private", json.dumps(turns))
        self.assertEqual(inspect_turns([user, call, result], []), [])
        self.assertEqual(inspect_turns([dict(user, timestamp=3000), call, result], cases)[0]["orders"], [])

    def test_live_readers_require_both_trim_columns_and_current_turn(self):
        user, call, result, answer, end = self.events

        def readers(script, data):
            updated = dict(call, arguments={"command": "python scripts/" + script})
            response = dict(result, output={"text": "Stdout: " + json.dumps(data) + "\nExit Code: 0"})
            turn, = inspect_turns([user, updated, response, answer, end], self.cases)
            self.assertEqual(turn["orders"], [])
            return [r["product"] for r in turn["readers"]]

        common = dict(status="ok", checked_at="1970-01-01T00:00:01+00:00")
        qq = {t: dict(common, source=url, **{k: {"status": "ok"} for k in
              ("legend", "price", "acc", "cruise", "l2_package")}) for t, url in PAGES.items()}
        self.assertEqual(readers("qq3_config.py", qq), [])
        for trim in PAGES:
            qq[trim]["offer"] = {"source": HOMES[trim], "status": "ok"}
        self.assertEqual(readers("qq3_config.py", qq), ["qq3"])
        qq["420分享版"]["acc"]["status"] = "unverified"
        self.assertEqual(readers("qq3_config.py", qq), [])
        del qq["420摩登版"]
        self.assertEqual(readers("qq3_config.py", qq), [])
        t1 = dict(common, model="极狐贝塔T1 换电版 530 PRO", source=T1_URL, lease_yuan=52000,
                  buy_yuan=83000, family_monthly_yuan=399, unlimited_monthly_yuan=599,
                  notes={"warranty": "private"}, family_km=5000)
        self.assertEqual(readers("arcfox_lease.py", t1), ["arcfox"])
        t1["checked_at"] = "1969-12-31T23:00:00+00:00"
        self.assertEqual(readers("arcfox_lease.py", t1), [])

    def test_combined_navigation_and_reader_requires_one_complete_result_on_stdout(self):
        user, call, result, answer, end = self.events
        page = result["output"]["text"].splitlines()[0].removeprefix("Stdout: ")
        for body, expected in [('{"hits":[]}\r\n=====脚本=====\n' + page, 1),
                               ("missing first file\n" + page, 1),
                               (page + "\n" + page, 0),
                               ("nothing\nStderr:\n" + page, 0)]:
            response = dict(result, output={"text": "Stdout: " + body + "\nExit Code: 0"})
            turn, = inspect_turns([user, call, response, answer, end], self.cases)
            self.assertEqual(len(turn["orders"]), expected)
