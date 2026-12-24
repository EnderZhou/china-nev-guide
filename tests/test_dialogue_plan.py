"""Regression coverage for cross-brand scopes and multi-turn evidence."""
from copy import deepcopy
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from market_audit import audit
from plan_checks import main, plan
from review_batch import inspect_batch


class DialoguePlanTests(unittest.TestCase):
    def setUp(self):
        self.board = {
            "year": 2026, "month": 11, "sale_type": "retail", "source": "fixture", "total": 3,
            "rows": [dict(series_id=i, rank=i, energy_type=1) for i in (1, 2, 3)],
        }
        self.root = dict(id="six", question="一家六人，裸车14万，不限品牌", priority=0,
                         targets=[], context=dict(budget_yuan=140000, min_seats=6, region="杭州"),
                         checks=["保留七座"], depends=["capacity"])
        self.follow = dict(id="exact", question="我只要正好六座", parent_case="six",
                           targets=[], context=dict(budget_yuan=140000, seats=6),
                           checks=["六座"], depends=["selector"])
        self.third = dict(id="floor", question="13万起就一定够吗？", parent_case="exact",
                          targets=[], checks=["起价不能代表目标版型"], depends=["price"])
        self.independent = dict(id="other", question="甲标准版还是乙旗舰版", checks=["分别判断"],
                                targets=[dict(series="3", target_trims=["旗舰"]),
                                         dict(series="1", target_trims=["标准"])], depends=["price"])
        self.data = {
            "entries": {"skill": "a", "expert": "b"}, "require_case_scope": True,
            "inputs": {"capacity": "seats", "price": "price", "selector": "logic"},
            "vehicles": {
                "1": dict(model="甲", year_model=2027, power="纯电", trims=["标准", "舒适"]),
                "3": dict(model="乙", year_model=None, power="插混", trims=["旗舰"]),
            },
            "cases": [self.root, self.follow, self.third, self.independent], "runs": [],
        }
        # Registration follows actual session order, not ranking priority.
        for row in plan(self.data)["queue"]:
            result = dict(id=row["case"] + "-" + row["entry"], outcome="passed", build="v1",
                          case=row["case"], entry=row["entry"], fingerprint=row["fingerprint"],
                          tested_scope=deepcopy(row["scope"]), evidence="private")
            if "parent_case" in row:
                result["parent_run"] = row["parent_case"] + "-" + row["entry"]
            self.data["runs"].append(result)
        self.assertEqual(plan(self.data)["counts"], {"passed": 8})

    def observation(self, name):
        return next(run for run in self.data["runs"] if run["id"] == name)

    def test_changed_passenger_count_or_budget_propagates_only_to_descendants(self):
        self.data["cases"].reverse()  # Declaration order is not the actual dialogue.
        for edit in (dict(question="一家五人，裸车14万，不限品牌"),
                     dict(context=dict(self.root["context"], budget_yuan=130000)),
                     dict(context=dict(self.root["context"], region="北京"))):
            data = deepcopy(self.data)
            data["cases"][-1].update(edit)
            report = inspect_batch(data)["plan"]
            self.assertEqual(report["counts"], {"retest": 6, "passed": 2})
            self.assertEqual({c["case"] for c in report["passed"]}, {"other"})
            self.assertEqual(report["queue"][-1]["replay"], ["six", "exact"])
        self.follow["checks"].append("正好六座不能用七座代替")
        self.assertEqual(plan(self.data)["counts"], {"retest": 4, "passed": 4})

    def test_expiring_parent_field_blocks_related_turns_only(self):
        self.data["valid_through"] = {"capacity": "2026-12-31"}
        report = inspect_batch(self.data, today=date(2027, 1, 1))["plan"]
        self.assertEqual(report["counts"], {"blocked": 6, "passed": 2})
        self.assertTrue(all(row["missing"] == ["capacity"] for row in report["queue"]))

    def test_parent_run_must_precede_child_and_match_case_entry_build_and_scope(self):
        for change in (dict(parent_run=None), dict(parent_run="six-expert"),
                       dict(parent_run="other-skill"), dict(build="different")):
            data = deepcopy(self.data)
            next(r for r in data["runs"] if r["id"] == "exact-skill").update(change)
            report = plan(data)
            self.assertEqual({(c["case"], c["entry"]) for c in report["queue"]},
                             {("exact", "skill"), ("floor", "skill")})
        self.data["runs"].append(self.data["runs"].pop(0))
        self.assertEqual(plan(self.data)["counts"], {"passed": 6, "retest": 2})
        del self.observation("six-expert")["tested_scope"]
        self.assertEqual(plan(self.data)["counts"], {"passed": 3, "retest": 5})

    def test_unknown_or_cyclic_parent_rejected(self):
        for name in ("unknown", "six", "floor", ""):
            self.root["parent_case"] = name
            with self.assertRaises(ValueError):
                plan(self.data)

    def test_only_latest_complete_chain_counts_in_each_entry(self):
        root = self.observation("six-skill")
        for build, outcome in (("v1", "passed"), ("v2", "passed"), ("v1", "failed")):
            with self.subTest(build=build, outcome=outcome):
                data = deepcopy(self.data)
                data["runs"].append(dict(root, id="new-root", build=build, outcome=outcome))
                pending = {(c["case"], c["entry"]): c["status"] for c in plan(data)["queue"]}
                expected = {("exact", "skill"): "retest", ("floor", "skill"): "retest"}
                if outcome == "failed":
                    expected["six", "skill"] = "failed"
                self.assertEqual(pending, expected)
        self.data["runs"].extend([
            dict(root, id="again", build="v2"),
            dict(self.observation("exact-skill"), id="again-exact", build="v2", parent_run="again"),
        ])
        self.assertEqual(plan(self.data)["counts"], {"passed": 7, "retest": 1})
        self.data["runs"].append(dict(self.observation("floor-skill"), id="again-floor",
                                      build="v2", parent_run="again-exact"))
        self.assertEqual(plan(self.data)["counts"], {"passed": 8})

    def test_unresolved_conflict_blocks_release_and_cross_series_coverage(self):
        other = self.observation("other-skill")
        self.data["runs"].insert(0, dict(other, outcome="failed", id="bad"))
        summary = audit(self.data, self.board)["summary"]
        self.assertEqual(summary["all_ledger_cells"], {"retest": 1, "passed": 7})
        self.assertEqual(summary["ranked_series"]["pending"], 2)
        self.assertEqual(summary["ledger_trims"]["pending"], 2)
        with patch.object(sys, "argv", ["plan_checks", "fixture", "--require-pass"]), \
                patch.object(Path, "read_text", return_value=json.dumps(self.data)), redirect_stdout(StringIO()):
            self.assertEqual(main(), 1)
        for update in ("build", "inputs"):
            with self.subTest(update=update):
                data = deepcopy(self.data)
                if update == "inputs":
                    data["inputs"]["price"] = "reviewed"
                row = next(c for c in plan(data)["queue"] if c["case"] == "other" and c["entry"] == "skill")
                data["runs"].append(dict(other, id="fixed", fingerprint=row["fingerprint"],
                                         build="v2" if update == "build" else "v1"))
                result = plan(data)
                self.assertEqual(result["same_build_conflicts"], 0)
                self.assertIn("fixed", [c["last"]["id"] for c in result["passed"]])

    def test_contradictory_parent_invalidates_the_whole_dialogue(self):
        self.data["runs"].insert(0, dict(self.observation("six-expert"), id="bad", outcome="partial"))
        self.assertEqual({(c["case"], c["entry"]) for c in plan(self.data)["queue"]},
                         {(case, "expert") for case in ("six", "exact", "floor")})

    def test_changed_model_identity_and_vehicle_region_retest_specific_comparison(self):
        self.independent["targets"].reverse()
        self.data["vehicles"]["1"]["reviewed"] = "2026-12-19"
        self.assertEqual(plan(self.data)["counts"], {"passed": 8})
        for change in (dict(year_model=2028), dict(power="增程"), dict(region="宁波"), dict(model="换代")):
            data = deepcopy(self.data)
            data["vehicles"]["1"].update(change)
            report = plan(data)
            self.assertEqual(report["counts"], {"retest": 2, "passed": 6})
            self.assertEqual({c["case"] for c in report["queue"]}, {"other"})

    def test_open_cases_never_fabricate_a_series_or_trim(self):
        report = inspect_batch(self.data, sales=self.board)
        self.assertEqual([r["series_id"] for r in report["sales"]["not_in_ledger"]], [2])
        priorities = {r["case"]: r["priority"] for r in report["plan"]["passed"]}
        self.assertEqual((priorities["six"], priorities["other"]), (0, 1))
        result = audit(self.data, self.board)
        self.assertEqual(len(result["cross_series"]), 4)
        self.assertEqual(result["outside"], [])
        self.assertEqual(result["summary"]["ledger_trims"], dict(
            listed=3, without_targeted_case=1, pending=0, targeted_cases_passed=2))
        self.assertEqual(result["summary"]["all_ledger_cells"], {"passed": 8})
        a, b, c = result["series"]
        self.assertEqual(a["cases"][0]["target_trims"], ["标准"])
        self.assertEqual(b["coverage"], "unregistered")
        self.assertEqual(c["cases"][0]["target_trims"], ["旗舰"])
        self.assertEqual(result["cross_series"][1]["parent_case"], "six")

    def test_ambiguous_unregistered_duplicate_or_wrong_trim_targets_rejected(self):
        for targets in (None, ["3"], [dict(series=1), dict(series="1")],
                        [dict(series="3", target_trims=["标准"])],
                        [dict(series="1", target_trims=["标准", "标准"])],
                        [dict(series="99", target_trims=["未登记"])]):
            self.root["targets"] = targets
            with self.assertRaises(ValueError):
                audit(self.data, self.board)
        self.root.update(targets=[], series="1")
        with self.assertRaises(ValueError):
            plan(self.data)

    def test_old_failures_keep_priority_and_first_attempt_survives_a_repeat(self):
        skill = self.observation("other-skill")
        skill.update(outcome="failed")
        self.observation("other-expert").update(outcome="partial")
        self.root["question"] += "，最好七座"
        self.independent["question"] += "？"
        report = plan(self.data)
        self.assertEqual(report["counts"], {"retest": 8})
        self.assertEqual(report["prior_outcomes"], dict(failed=1, partial=1, passed=6))
        self.assertEqual([r["last"]["outcome"] for r in report["queue"][:2]], ["failed", "partial"])
        self.independent["question"] = self.independent["question"][:-1]
        self.data["runs"].append(dict(skill, id="again", outcome="passed"))
        report = plan(self.data)
        self.assertEqual(report["same_build_conflicts"], 1)
        conflict = next(c for c in report["queue"] if c.get("same_build_conflict"))
        self.assertEqual(conflict["status"], "retest")
        self.assertEqual(conflict["first_outcome"], "failed")
        self.assertEqual(conflict["attempts"], 2)
        self.assertEqual(conflict["last"]["id"], "again")
