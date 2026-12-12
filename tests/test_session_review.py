import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from session_review import inspect_turns


class SessionReviewTests(unittest.TestCase):
    def test_exact_question_only_paired_events_no_private_output(self):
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
        cases = [{"id": "x", "question": "example"}]
        turns = inspect_turns([user, call, result, answer, end, user, result, answer, call], cases)
        self.assertEqual(turns[0]["orders"][0]["directory"], "embedded")
        self.assertEqual(turns[0]["final_chars"], 7)
        self.assertEqual(turns[1]["orders"], [])
        self.assertFalse(turns[1]["ended"])
        self.assertEqual(turns[1]["final_chars"], 0)
        self.assertNotIn("private", json.dumps(turns))
        self.assertEqual(inspect_turns([user, call, result], []), [])
        self.assertEqual(inspect_turns([dict(user, timestamp=3000), call, result], cases)[0]["orders"], [])
