import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from session_review import DESIGN, HOMES, L, NAMES, PAGES, PROMO, T1_URL, inspect_turns


class SessionReviewTests(unittest.TestCase):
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

    def test_modely_partial_only_verifies_configurator_not_campaign(self):
        data = self.modely_report()
        for discount in (data["promo"]["discount"], dict(status="ok", delivery_by="2026-12-31", amount_yuan=4000)):
            data["promo"]["discount"] = discount
            turn = self.modely_turn(json.dumps(data))
            self.assertEqual(turn["readers"], [])
            self.assertEqual(turn["orders"], [])
            self.assertEqual(turn["partial_readers"], [dict(product="modely", directory="standalone",
                             at=data["checked_at"], verified=["seats", "price_yuan"], promo_status="unverified")])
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
