"""Read one explicitly selected WorkBuddy 5.13.1 JSONL locally. Never assign a score."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re

from review_batch import LEDGER


def source_kind(value):
    path = value.replace("\\", "/").lower()
    if "/china-nev-guide-workbuddy/skills/china-nev-guide" in path:
        return "embedded"
    if "/.workbuddy/skills/china-nev-guide" in path:
        return "standalone"
    return "unknown"


def inspect_turns(events, cases):
    questions = {c["question"]: c["id"] for c in cases}
    turns = []
    turn = None
    for event in events:
        kind = event["type"]
        if kind == "message" and event.get("role") == "user":
            turn = None
            text = "".join(item.get("text", "") for item in event["content"]
                           if item.get("type") == "input_text")
            q = re.findall(r"<user_query>(.*?)</user_query>", text, re.S)
            if len(q) == 1 and q[0].strip() in questions:
                turn = {"case": questions[q[0].strip()], "directories": [], "orders": [],
                        "final_chars": 0, "ended": False}
                turns.append(turn)
                calls = {}
                start = event["timestamp"]
            continue
        if turn is None:
            continue
        if kind == "acp-terminal-state":
            turn["ended"] = event.get("stopReason") == "end_turn"
            turn["unpaired"] = len(calls)
            turn = None
        elif kind == "function_call":
            turn["final_chars"] = 0
            calls[event["callId"]] = event
        elif kind == "message" and event.get("role") == "assistant":
            turn["final_chars"] = sum(len(part["text"]) for part in event["content"]
                                      if part.get("type") == "output_text")
        elif kind == "function_call_result":
            call = calls.pop(event["callId"], None)
            if not call or call["name"] != event["name"] or event.get("status") != "completed":
                continue
            result = event["output"]["text"]
            name = event["name"]
            args = call["arguments"]
            if isinstance(args, str):
                args = json.loads(args)
            if name == "Skill" and args.get("skill") == "china-nev-guide":
                turn["directories"].append(source_kind(result.splitlines()[0] if result else ""))
            elif name == "Read" and "byd_order.py" in result:
                turn["directories"].append(source_kind(args.get("file_path", "")))
            elif name == "Bash" and "byd_order.py" in args.get("command", ""):
                if not result.startswith("Stdout:") or not re.search(r"(?m)^Exit Code: 0\r?$", result):
                    continue
                try:
                    payload, _ = json.JSONDecoder().raw_decode(result.removeprefix("Stdout:").strip())
                    fields = [payload[k] for k in ("model", "price", "terms", "stock")]
                    if any(field.get("status") != "ok" for field in fields):
                        continue
                    product = payload["model"]["value"]["goodsId"]
                    if not re.fullmatch("[0-9]+", product):
                        continue
                    times = [datetime.fromisoformat(f["checked_at"]) for f in fields]
                except (ValueError, KeyError, TypeError, AttributeError):
                    # A successful pipeline can still return truncated or filtered JSON.
                    continue
                if all(t.tzinfo and start - 999 <= t.timestamp() * 1000 <= event["timestamp"] for t in times):
                    turn["orders"].append({"product": product, "at": max(times).isoformat(),
                                           "directory": source_kind(args["command"])})
    return turns


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    args = parser.parse_args()
    try:
        cases = json.loads(LEDGER.read_text(encoding="utf-8"))["cases"]
        with args.session.open(encoding="utf-8-sig") as f:
            turns = inspect_turns((json.loads(line) for line in f if line.strip()), cases)
        if not turns:
            parser.error("未匹配登记原题，请核对会话与日志结构")
    except (OSError, KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
        parser.error(f"文件不可读或不符合已验证格式 ({type(exc).__name__})")
    print(json.dumps(turns, ensure_ascii=False, indent=2))
