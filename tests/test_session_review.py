import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from session_review import HOMES, PAGES, T1_URL, inspect_turns


class SessionReviewTests(unittest.TestCase):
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
