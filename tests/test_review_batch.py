"""Regressions for scoped retrieval and per-entry planning. No external requests."""
import json
from datetime import date
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from find_sources import locate
from review_batch import LEDGER, inspect_batch
from test_release_packages import RELEASE, SKILL


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
        self.ledger['runs'] = []
        self.day = date(2026, 12, 12)

    def test_pass_applies_to_one_entry_until_affected(self):
        cell = inspect_batch(self.ledger, today=self.day)["plan"]["queue"][0]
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
                         for i, s in enumerate([1, 70, 99], 1)]
        result = inspect_batch(self.ledger, sales=board, today=self.day)
        self.assertEqual(result["sales"]["not_in_ledger"][0]["rank"], 3)
        self.assertEqual(next(row for row in result["plan"]["queue"] + result["plan"]["passed"]
                              if row["case"] == "yuanup")["priority"], 2)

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
