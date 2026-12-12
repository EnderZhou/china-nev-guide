import json
from pathlib import Path
import sys
import unittest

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
        self.assertEqual(inspect("modely_offer.py", y)[0]["product"], "modely")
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
