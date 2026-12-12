"""Regressions for scoped retrieval and per-entry planning. No external requests."""
import json
from datetime import date
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from find_sources import locate
from plan_checks import digest
from review_batch import LEDGER, inspect_batch
from test_release_packages import RELEASE, SKILL


class ReviewTests(unittest.TestCase):
    def test_reader_guidance_is_separate_from_manufacturer_content(self):
        from review_batch import source_summary
        page = dict(source="https://example.org", status="ok", price={"yuan": 90000})
        self.assertEqual(source_summary(page), source_summary(dict(page, interpretation="verify options")))
        self.assertNotEqual(source_summary(page), source_summary(dict(page, price={"yuan": 89000})))

    def setUp(self):
        self.ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
        self.ledger['runs'] = []
        self.ledger["live_inputs"] = []  # The real ledger may enable more readers over time.
        self.day = date(2026, 12, 12)

    def test_pass_applies_to_one_entry_until_affected(self):
        cell = next(row for row in inspect_batch(self.ledger, today=self.day)["plan"]["queue"]
                    if row["case"] == "seagull" and row["entry"] == "skill")
        run = {k: cell[k] for k in ("case", "entry", "fingerprint")}
        self.ledger["runs"] = [dict(run, id="fixture", evidence="fixture", outcome="passed", build="test")]
        before = inspect_batch(self.ledger, today=self.day)["plan"]
        self.assertEqual(len(before["passed"]), 1)
        self.ledger["inputs"]["10060.price"] = "changed"
        after = inspect_batch(self.ledger, today=self.day)["plan"]
        self.assertEqual((after["scored"], after["counts"]["retest"]), (0, 1))

    def test_partial_failure_preserves_previous_inputs(self):
        bad = {"status": "unverified", "source": "https://example.org"}
        ok = dict(bad, status="ok", sha256="new")
        self.ledger["runs"] = []
        with patch("review_batch.check_order", return_value={"price": bad, "terms": ok}) as fetch:
            result = inspect_batch(self.ledger, refresh=True, today=self.day)
            self.assertEqual(fetch.call_count, len(self.ledger["products"]))
        self.assertEqual(result["changes"]["10060.price"]["review"], "待核")
        self.assertIsNotNone(self.ledger["inputs"]["10060.price"])
        unverified = {r["case"] for r in result["plan"]["queue"] if r["status"] == "blocked"}
        self.assertIn("seagull", unverified)
        self.assertNotIn("seagull-finance", unverified)

    def test_expiry_without_change_and_rank_gaps(self):
        self.assertTrue(inspect_batch(self.ledger, today=date(2027, 1, 1))["changes"])
        board = {"year": 2026, "month": 11, "source": "fixture", "sale_type": "retail", "rows": []}
        with self.assertRaises(ValueError):
            inspect_batch(self.ledger, sales=board, today=self.day)
        board["rows"] = [{"series_id": s, "rank": i, "energy_type": int(i > 1)}
                         for i, s in [(1, 1), (2, 70), (50, 999999)]]
        result = inspect_batch(self.ledger, sales=board, today=self.day)
        self.assertEqual(result["sales"]["not_in_ledger"][0]["rank"], 50)
        priorities = {row["case"]: row["priority"] for row in result["plan"]["queue"]}
        self.assertEqual(priorities["yuanup"], 2)
        self.assertEqual(priorities["seagull"], 51)

    def test_changed_expert_body_only_requeues_expert_and_bad_product_is_rejected(self):
        self.ledger["behavior_files"]["expert"] = ["README.md"]
        result = inspect_batch(self.ledger, today=self.day)
        self.assertEqual(result["changed_entries"], ["expert"])
        self.ledger["inputs"]["999.model"] = "missing"
        with self.assertRaises(ValueError):
            inspect_batch(self.ledger, refresh=True, today=self.day)

    def test_lookup_normalization_and_empty_result(self):
        root = ROOT / "source" / SKILL / "references"
        self.assertEqual(locate(root, "不存在的车系abc123")["matches"], 0)
        self.assertEqual(locate(root, "宋 Pro")["matches"], locate(root, "宋ＰＲＯ")["matches"])
        self.assertGreater(locate(root, "宋Pro")["matches"], 0)
        with self.assertRaises(ValueError):
            locate(root, "---")

    def test_byd_routes_give_verified_full_names_and_eligibility_boundaries(self):
        root = ROOT / "source" / SKILL / "references"
        for query, product in [("元UP", "164"), ("宋Pro", "154")]:
            command = f'byd_order.py {product} "{self.ledger["products"][product]}"'
            hits = locate(root, query, "权益")["hits"]
            snippets = [(root / hit["file"].split("/")[-1]).read_text(encoding="utf-8").splitlines()[hit["line"] - 1]
                        for hit in hits]
            self.assertTrue(any(command in line for line in snippets), query)
        rules = (root / "model-routes.md").read_text(encoding="utf-8")
        self.assertIn("亲友旧车材料也可申请", rules)
        self.assertIn("能否同享待同一笔书面方案确认", rules)

    def test_songpro_budget_and_footnote_rules_at_first_hit(self):
        root = ROOT / "source" / SKILL / "references"
        hit = locate(root, "宋Pro", "权益", 1)["hits"][0]
        self.assertIn("实际成交待核", hit["preview"])
        line = (root / hit["file"].split("/")[-1]).read_text(encoding="utf-8").splitlines()[hit["line"] - 1]
        self.assertIn("--song-pro", line)
        self.assertIn("未读到脚注", line)

    def test_expert_instructions_resolve_bundled_resources(self):
        with ZipFile(RELEASE / f"{SKILL}-workbuddy.zip") as z:
            cfg = json.loads(z.read(".codebuddy-plugin/plugin.json"))
            agent = z.read(cfg["agents"][0].removeprefix("./")).decode()
            folder = cfg["skills"][0].removeprefix("./")
            self.assertIn(f'{cfg["name"]}/{folder}/', agent)
            self.assertIn(f"{folder}/SKILL.md", z.namelist())
            self.assertIn("本次会话", agent)
            self.assertIn("错过盲订期不能靠提前交车补救", z.read(f"{folder}/references/market-coverage.md").decode())

    def test_actual_zip_navigation(self):
        for suffix, prefix in [("-workbuddy-skill", ""), ("-workbuddy", f"skills/{SKILL}/")]:
            with TemporaryDirectory() as tmp, ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as z:
                z.extractall(tmp)
                root = Path(tmp) / prefix
                result = json.loads(subprocess.check_output(
                    [sys.executable, "-X", "utf8", str(root / "scripts/find_sources.py"),
                     "海鸥", "--topic", "权益", "--limit", "1"], cwd=tmp))
                self.assertEqual(len(result["hits"]), 1)
                hit = result["hits"][0]
                self.assertTrue(any("getGoodsInfoById?goodsId=10060" in u for u in hit["links"]))
                line = (root / hit["file"]).read_text(encoding="utf-8").splitlines()[hit["line"] - 1]
                self.assertTrue(all(url in line for url in hit["links"]))
                self.assertEqual((root / "scripts/byd_order.py").read_bytes(),
                                 (ROOT / "scripts/byd_order.py").read_bytes())
                entry = (root / "SKILL.md").read_text(encoding="utf-8")
                for name in ("model-routes", "selection-rules", "payment-rules", "leapmotor-examples"):
                    self.assertIn(f"(references/{name}.md)", entry)
                self.assertIn("每次调用和追问", entry)


class LiveSourceTests(unittest.TestCase):
    def setUp(self):
        self.share = dict(status="ok", source="https://example.org/share", checked_at="first",
                          acc={"raw": "○"}, price={"yuan": 70000})
        self.modern = dict(self.share, source="https://example.org/modern", acc={"raw": "●"})
        self.offer = dict(status="ok", source="https://example.org/offer", checked_at="first",
                          family_km=5000, notes={"swap": "月底锁单"})
        self.xingyuan = dict(status="ok", source="https://example.org/config", checked_at="first",
                             trims={"310km乘风版": {"seats": 5}},
                             order={"status": "unverified", "source": "https://example.org/order"})
        self.modely = dict(status="ok", source="https://example.org/modely", checked_at="first",
                           trims={"Model Y L": {"seats": 6}},
                           promo={"status": "ok", "source": "https://example.org/promo",
                                  "finance": {"delivery_by": "2026-12-31"}})
        keys = ["qq3.share", "qq3.modern", "arcfox.offer"]
        self.data = {
            "entries": {"skill": "a", "expert": "b"}, "live_inputs": keys,
            "inputs": dict.fromkeys(keys), "runs": [],
            "cases": [dict(id=k, question=k, checks=["check"], depends=[k]) for k in keys],
        }
        configs = patch("review_batch.check_configs", return_value={"420分享版": self.share, "420摩登版": self.modern})
        offer = patch("review_batch.check_offer", return_value=self.offer)
        self.configs = configs.start()
        self.offer_call = offer.start()
        self.addCleanup(configs.stop)
        self.addCleanup(offer.stop)
        for name, page in (("check_xingyuan_config", self.xingyuan), ("check_modely_offer", self.modely)):
            reader = patch("review_batch." + name, return_value=page)
            setattr(self, name, reader.start())
            self.addCleanup(reader.stop)

    def add_live_cases(self):
        for key in ("xingyuan.config", "modely.offer"):
            self.data["live_inputs"].append(key)
            self.data["inputs"][key] = None
            self.data["cases"].append(dict(id=key, question=key, checks=["check"], depends=[key]))

    def baseline(self):
        report = inspect_batch(self.data, refresh=True)
        self.data["inputs"] = {k: v["observed"] for k, v in report["changes"].items()}
        for row in report["plan"]["queue"]:
            self.data["runs"].append(dict(id=row["case"] + row["entry"], outcome="passed", build="fixture",
                                          evidence="fixture", case=row["case"], entry=row["entry"],
                                          fingerprint=row["fingerprint"]))
        self.configs.assert_called_once_with()
        self.offer_call.assert_called_once_with()

    def test_all_sources_once_and_order_status_visible_without_blocking_trim(self):
        self.add_live_cases()
        together = Barrier(2, timeout=5)

        def fetch_page(page):
            together.wait()
            return page

        self.check_xingyuan_config.side_effect = lambda: fetch_page(self.xingyuan)
        self.check_modely_offer.side_effect = lambda: fetch_page(self.modely)
        self.data["products"] = {"10": "甲", "20": "乙", "30": "丙"}
        fields = {k: dict(source="fixture", status="ok", sha256=k) for k in ("model", "price", "terms", "stock")}
        with patch("review_batch.check_order", return_value=fields) as fetch:
            report = inspect_batch(self.data, refresh=True)
            self.assertEqual(fetch.call_count, 3)
        for reader in (self.configs, self.offer_call, self.check_xingyuan_config, self.check_modely_offer):
            reader.assert_called_once_with()
        self.assertEqual(len(report["sources"]), 17)
        config = report["sources"]["xingyuan.config"]
        self.assertEqual(config["status"], "ok")
        self.assertEqual(config["order"], self.xingyuan["order"])
        self.assertEqual(report["sources"]["modely.offer"]["promo"]["status"], "ok")
        self.assertNotIn("trims", config)
        self.assertEqual(report["plan"]["counts"], {"untested": 10})

    def test_time_only_change_is_ignored_and_effective_dates_or_missing_trims_requeue(self):
        self.add_live_cases()
        self.baseline()
        self.xingyuan["checked_at"] = self.modely["checked_at"] = "second"
        result = inspect_batch(self.data, refresh=True)
        self.assertEqual(result["changes"], {})
        self.assertEqual(result["plan"]["counts"], {"passed": 10})
        self.modely["promo"]["finance"]["delivery_by"] = "2027-01-01"
        self.xingyuan.update(status="unverified", trims={})
        result = inspect_batch(self.data, refresh=True)
        self.assertEqual(set(result["changes"]), {"modely.offer", "xingyuan.config"})
        self.assertIsNone(result["changes"]["xingyuan.config"]["observed"])
        self.assertEqual(result["plan"]["counts"], {"passed": 6, "retest": 2, "blocked": 2})

    def test_rejected_promo_keeps_source_but_cannot_validate_existing_offer(self):
        self.add_live_cases()
        self.baseline()
        self.modely.update(status="unverified", reason="活动页读取失败（HTTP 403）")
        self.modely["promo"].update(status="unverified")
        report = inspect_batch(self.data, refresh=True)
        page = report["sources"]["modely.offer"]
        self.assertEqual(page["promo"], {"source": "https://example.org/promo", "status": "unverified"})
        self.assertIn("HTTP 403", page["reason"])
        self.assertNotIn("sha256", page)
        self.assertEqual(report["plan"]["counts"], {"passed": 8, "blocked": 2})

    @patch("review_batch.check_order")
    def test_invalid_live_keys_and_products_rejected_before_any_requests(self, fetch):
        for key in ("xingyuan.config", "modely.offer"):
            with self.assertRaises(ValueError):
                inspect_batch(dict(self.data, live_inputs=[key]), refresh=True)
        self.add_live_cases()
        for bad in ({"live_inputs": ["xingyuan.config", "xingyuan.config"]},
                    {"live_inputs": ["modely.offer", "xingyuan.order"]},
                    {"products": {"154": "车型", "164": ""}}):
            with self.assertRaises(ValueError):
                inspect_batch(dict(self.data, **bad), refresh=True)
        for reader in (self.configs, self.offer_call, self.check_xingyuan_config, self.check_modely_offer):
            reader.assert_not_called()
        fetch.assert_not_called()

    def test_only_declared_live_inputs_request_and_report(self):
        inspect_batch(self.data)
        for invalid in ("qq3.share", ["absent"], ["arcfox.offer", "arcfox.offer"]):
            with self.assertRaises(ValueError):
                inspect_batch(dict(self.data, live_inputs=invalid), refresh=True)
        inspect_batch(dict(self.data, live_inputs=[]), refresh=True)
        self.configs.assert_not_called()
        self.offer_call.assert_not_called()
        only = inspect_batch(dict(self.data, live_inputs=["qq3.modern"]), refresh=True)
        self.assertEqual(set(only["sources"]), {"qq3.modern"})
        self.offer_call.assert_not_called()
        only = inspect_batch(dict(self.data, live_inputs=["arcfox.offer"]), refresh=True)
        self.assertEqual(set(only["sources"]), {"arcfox.offer"})
        self.configs.assert_called_once_with()
        self.offer_call.assert_called_once_with()
        self.check_xingyuan_config.assert_not_called()
        self.check_modely_offer.assert_not_called()

    def test_new_times_do_not_invalidate_prior_passes_but_offer_notes_and_source_do(self):
        self.baseline()
        for item in (self.share, self.modern, self.offer):
            item["checked_at"] = "second"
        result = inspect_batch(self.data, refresh=True)
        self.assertEqual(result["changes"], {})
        self.assertEqual(result["sources"]["qq3.share"]["checked_at"], "second")
        self.assertEqual(result["plan"]["counts"], {"passed": 6})
        self.offer["notes"]["swap"] = "月初锁单"
        self.share["source"] += "/new"
        result = inspect_batch(self.data, refresh=True)
        self.assertEqual(set(result["changes"]), {"arcfox.offer", "qq3.share"})
        self.assertEqual(result["plan"]["counts"], {"retest": 4, "passed": 2})
        self.assertNotIn("notes", result["sources"]["arcfox.offer"])

    def test_missing_or_failed_trim_and_timeout_affect_only_dependent_cases(self):
        self.baseline()
        original = digest(self.data)
        del self.configs.return_value["420摩登版"]
        self.offer_call.side_effect = TimeoutError()
        self.share["price"]["yuan"] += 1000
        result = inspect_batch(self.data, refresh=True)
        self.assertEqual(digest(self.data), original)
        self.assertEqual(result["plan"]["counts"], {"blocked": 4, "retest": 2})
        self.assertEqual({row["case"] for row in result["plan"]["queue"] if row["status"] == "blocked"},
                         {"arcfox.offer", "qq3.modern"})
        self.assertIsNone(result["changes"]["arcfox.offer"]["observed"])
        self.assertIsNone(result["changes"]["qq3.modern"]["observed"])
        self.share["status"] = "unverified"
        self.assertIsNone(inspect_batch(self.data, refresh=True)["changes"]["qq3.share"]["observed"])
