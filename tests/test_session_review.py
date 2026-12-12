import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from session_review import inspect_turns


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
