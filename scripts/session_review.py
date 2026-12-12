"""Read one explicitly selected WorkBuddy 5.13.1 JSONL locally. Never assign a score."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re

from arcfox_lease import URL as T1_URL
from modely_offer import DESIGN, L, NAMES, PROMO
from qq3_config import HOMES, PAGES
from review_batch import LEDGER
from xingyuan_config import SOURCE as XINGYUAN, TARGETS

READERS = ("byd_order.py", "qq3_config.py", "arcfox_lease.py", "xingyuan_config.py", "modely_offer.py")


def live_fields(command, payload):
    if "xingyuan_config.py" in command:
        if payload["source"] != XINGYUAN or set(payload["trims"]) != set(TARGETS):
            return None
        order = payload["order"]
        if (not re.fullmatch(r"https://matrix\.geely\.com/mall-design/overview/[0-9]+", order["source"])
                or order["status"] not in ("ok", "unverified")):
            return None
        for row in payload["trims"].values():
            if (row["price"]["label"] != "上市指导价" or not row["price"]["yuan"]
                    or not all(row.get(k) for k in ("seats", "panorama", "tailgate"))):
                return None
        # A complete configuration read is separate from a confirmed order.
        return "xingyuan", [payload]
    if "modely_offer.py" in command:
        promo = payload["promo"]
        if (payload["source"] != DESIGN or promo["source"] != PROMO or promo["status"] != "ok"
                or set(payload["trims"]) != set(NAMES) or payload["trims"][L]["seats"] != 6
                or not promo["finance"]["model_y_l"]["min_down_yuan"]
                or not promo["discount"]["amount_yuan"]):
            return None
        if not all(promo[k]["status"] == "ok" and promo[k]["delivery_by"]
                   for k in ("finance", "discount")):
            return None
        return "modely", [payload]
    if "qq3_config.py" in command:
        for trim, url in PAGES.items():
            record = payload[trim]
            if record["source"] != url or not all(record.get(k, {}).get("status") == "ok"
                                                  for k in ("price", "legend", "cruise", "acc")):
                return None
            if trim == "420分享版" and record["l2_package"]["status"] != "ok":
                return None
            # Older builds checked configuration only. Do not promote those to a four-page read.
            if record["offer"]["source"] != HOMES[trim] or record["offer"]["status"] != "ok":
                return None
        return "qq3", list(payload[trim] for trim in PAGES)
    if "arcfox_lease.py" in command:
        if payload["source"] != T1_URL or payload["model"] != "极狐贝塔T1 换电版 530 PRO":
            return None
        if not all(k in payload for k in ("lease_yuan", "buy_yuan", "family_monthly_yuan",
                                           "family_km", "unlimited_monthly_yuan", "notes")):
            return None
        return "arcfox", [payload]
    product = payload["model"]["value"]["goodsId"]
    if re.fullmatch("[0-9]+", product):
        return product, [payload[k] for k in ("model", "price", "terms", "stock")]


def source_kind(value):
    path = value.replace("\\", "/").lower()
    if "/china-nev-guide-workbuddy/skills/china-nev-guide" in path:
        return "embedded"
    if "/.workbuddy/skills/china-nev-guide" in path:
        return "standalone"
    return "unknown"


def modely_partial(payload):
    """Recognize the configurator portion of an incomplete Model Y report only."""
    promo, trims = payload["promo"], payload["trims"]
    if (payload["source"] != DESIGN or payload["status"] != "unverified"
            or promo["source"] != PROMO or promo["status"] != "unverified"
            or set(trims) != set(NAMES) or "estimate" in payload):
        return None
    for name, row in trims.items():
        if (type(row["seats"]) is not int or row["seats"] != (6 if name == L else 5)
                or type(row["price_yuan"]) is not int or row["price_yuan"] <= 0):
            return None
    missing = False
    for key in ("finance", "discount"):
        item = promo[key]
        if item["status"] == "unverified" and isinstance(item.get("reason"), str) and item["reason"].strip():
            missing = True
        elif item["status"] == "ok" and item["delivery_by"]:
            amount = item["model_y_l"]["min_down_yuan"] if key == "finance" else item["amount_yuan"]
            if type(amount) is not int or amount <= 0:
                return None
        else:
            return None
    if missing:
        return "modely", [payload]


def modely_web_hint(url, text):
    """Recognizable page content is a review hint, not proof that terms apply."""
    if not isinstance(text, str) or "Model Y L" not in text:
        return None
    if url == DESIGN and "预计交付日期" in text and re.search(r"\d+\s*公里", text):
        return "modely_design"
    # Older model-routes entries point at this exact variant of the same page.
    if url in (PROMO, PROMO + "?=a%3A%2F%2Fb") and all(
            marker in text for marker in ("金融特惠方案", "尾款立减", "提车", "首付")):
        return "modely_promo"


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("重复字段")
    return fields


def read_observation(command, output):
    """A client may print navigation or a failed first attempt before the reader."""
    stdout = re.split(r"(?m)^(?:Stderr:|Exit Code:)", output.removeprefix("Stdout:"), maxsplit=1)[0]
    # Accept one complete top-level JSON object from the expected reader only.
    found = []
    for line in stdout.lstrip().split("\n"):
        if not line.startswith("{"):
            continue
        try:
            observation = live_fields(command, json.loads(line))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if observation:
            found.append(observation)
    return found[0] if len(found) == 1 else None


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
                turn = {"case": questions[q[0].strip()], "directories": [], "orders": [], "readers": [],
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
            elif name == "Read" and any(reader in result for reader in READERS):
                turn["directories"].append(source_kind(args.get("file_path", "")))
            elif name == "WebFetch":
                hint = modely_web_hint(args.get("url"), result)
                if hint and event.get("timestamp", 0) >= start:
                    turn.setdefault("web_hints", []).append(hint)
            elif name == "Bash" and any(reader in args.get("command", "") for reader in READERS):
                if not result.startswith("Stdout:"):
                    continue
                codes = re.findall(r"(?m)^Exit Code: (\d+)\r?$", result)
                partial = codes == ["1"] and re.search(
                    r"""(?:^|[/\\\s"'])modely_offer\.py(?=$|[\s"'])""", args["command"])
                try:
                    if partial:
                        # Only accept a single intact report, not fields from an unrelated command.
                        stdout = re.split(r"(?m)^(?:Stderr:|Exit Code:)", result.removeprefix("Stdout:"), maxsplit=1)[0]
                        observation = modely_partial(json.loads(stdout, object_pairs_hook=unique_fields))
                    elif "0" in codes:
                        observation = read_observation(args["command"], result)
                    else:
                        continue
                    if not observation:
                        continue
                    product, fields = observation
                    if not partial and any(field.get("status") != "ok" for field in fields):
                        continue
                    times = [datetime.fromisoformat(f["checked_at"]) for f in fields]
                except (ValueError, KeyError, TypeError, AttributeError):
                    # A successful pipeline can still return truncated or filtered JSON.
                    continue
                if all(t.tzinfo and start - 999 <= t.timestamp() * 1000 <= event["timestamp"] for t in times):
                    group = "orders" if product.isdecimal() else "readers"
                    record = {"product": product, "at": max(times).isoformat(),
                              "directory": source_kind(args["command"])}
                    if partial:
                        record.update(verified=["seats", "price_yuan"], promo_status="unverified")
                        turn.setdefault("partial_readers", []).append(record)
                        continue
                    if product == "xingyuan":
                        record["order_status"] = fields[0]["order"]["status"]
                    turn[group].append(record)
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
