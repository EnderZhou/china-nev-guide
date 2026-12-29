"""Regressions for scoped retrieval and per-entry planning. No external requests."""
import json
from copy import deepcopy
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
from review_batch import LEDGER, family_summary, inspect_batch, market_summary, refresh_sources, source_summary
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
        self.ledger["live_inputs"] = []  # Keep this fixture limited to product requests.
        self.ledger["cases"] = [c for c in self.ledger["cases"] if not c.get("context", {}).get("store_input")]
        self.day = date(2026, 12, 12)

    def test_pass_applies_to_one_entry_until_affected(self):
        cell = next(row for row in inspect_batch(self.ledger, today=self.day)["plan"]["queue"]
                    if row["case"] == "seagull" and row["entry"] == "skill")
        run = {k: cell[k] for k in ("case", "entry", "fingerprint")}
        self.ledger["runs"] = [dict(run, id="fixture", evidence="fixture", outcome="passed", build="test",
                                    tested_scope=cell["scope"])]
        before = inspect_batch(self.ledger, today=self.day)["plan"]
        self.assertEqual(len(before["passed"]), 1)
        self.ledger["inputs"]["10060.price"] = "changed"
        after = inspect_batch(self.ledger, today=self.day)["plan"]
        self.assertEqual((after["scored"], after["counts"]["retest"]), (0, 1))

    def test_partial_failure_preserves_previous_inputs(self):
        bad = {"status": "unverified", "source": "https://example.org"}
        ok = dict(bad, status="ok", sha256="new")
        self.ledger["runs"] = []
        with patch("review_batch.check_order", return_value={"price": bad, "terms": ok, "model": ok, "stock": ok}) as fetch:
            result = inspect_batch(self.ledger, refresh=True, today=self.day)
            self.assertEqual(fetch.call_count, len(self.ledger["products"]))
        self.assertEqual(result["changes"]["10060.price"]["review"], "待核")
        self.assertIsNotNone(self.ledger["inputs"]["10060.price"])
        unverified = {r["case"] for r in result["plan"]["queue"] if r["status"] == "blocked"}
        self.assertIn("seagull", unverified)
        self.assertNotIn("seagull-finance", unverified)

    def test_missing_order_fields_and_failed_product_are_isolated(self):
        def order(code, name):
            if code == "10060":
                raise OSError("offline")
            return {"price": {"status": "ok", "source": "mock", "sha256": "new"}}

        with patch("review_batch.check_order", side_effect=order):
            out = inspect_batch(self.ledger, refresh=True, today=self.day)
        self.assertIsNone(out["changes"]["10060.price"]["observed"])
        self.assertIsNone(out["changes"]["10048.terms"]["observed"])
        self.assertIsNotNone(out["changes"]["10048.price"]["observed"])

    def test_store_refresh_binds_store_and_city_and_keeps_missing_status_separate(self):
        key = "store.demo"
        context = dict(store_input=key, region="测试", store="测试体验中心北站店")
        case = dict(context=context, depends=[key])
        test = dict(cases=[case, deepcopy(case)], inputs={key: "old"}, live_inputs=[key])
        with patch("review_batch.check_store_card", return_value=dict(status="unverified")) as read:
            self.assertEqual(refresh_sources(test)[key]["status"], "unverified")
            read.assert_called_once_with(context["region"], context["store"])
            test["cases"][1]["context"]["store"] = "测试体验中心南站店"
            with self.assertRaises(ValueError):
                refresh_sources(test)
            test["cases"].pop()
            test["cases"][0]["depends"] = []
            with self.assertRaises(ValueError):
                refresh_sources(test)

    def test_store_input_may_not_silently_drop_from_refresh(self):
        key = "store.demo"
        case = dict(context=dict(region="杭州", store="杭州体验中心测试店", store_input=key), depends=[key])
        data = dict(cases=[case], inputs={key: "old"}, live_inputs=[])
        with self.assertRaises(ValueError):
            refresh_sources(data)
        data["live_inputs"].append(key)
        del case["context"]["store_input"]
        with self.assertRaises(ValueError):
            refresh_sources(data)

    def test_service_audit_shows_the_checked_card_scope_but_does_not_certify_a_booking(self):
        from leapmotor_store import SOURCE, SCOPE
        card = dict(status="ok", source=SOURCE, checked_at="2026-12-01T08:00:00+08:00",
                    city="杭州", store="杭州体验中心测试店", labels=["体验中心"],
                    sales_contact_listed=True, service_contact_listed=False, scope=SCOPE,
                    service_status="unverified", appointment_status="unverified")
        summary = source_summary(card)
        self.assertEqual(summary["card"]["labels"], ["体验中心"])
        for key in ("service_status", "appointment_status"):
            self.assertEqual(summary["card"][key], "unverified")
        self.assertNotIn("store", summary["card"])
        observed = ("city", "store", "labels", "sales_contact_listed", "service_contact_listed")
        self.assertEqual(summary["sha256"], digest({k: card[k] for k in observed}))
        self.assertEqual(source_summary(dict(card, city="上海"))["status"], "unverified")
        for field, change in (("store", "杭州体验中心另一店"),
                              ("labels", ["服务中心"]), ("service_contact_listed", True)):
            updated = source_summary(dict(card, **{field: change}))
            self.assertNotEqual(summary["sha256"], updated["sha256"])
        self.assertEqual(source_summary(dict(card, appointment_status="ok"))["status"], "unverified")

    def test_service_route_never_attaches_leapmotor_to_another_brand(self):
        root = ROOT / "source" / SKILL / "references"
        for name in ("小鹏", "比亚迪", "A10"):
            result = locate(root, name, "售后", 1)["hits"][0]
            self.assertIn("标签", result["preview"])
            self.assertFalse(result["links"])
        self.assertIn("leapmotor_store.py", locate(root, "零跑", "售后", 1)["hits"][0]["preview"])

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

    def test_deadline_window_includes_next_week_and_inherits_parent_dependencies_once(self):
        data = dict(entries={"skill": "s", "expert": "e"}, inputs=dict.fromkeys("abcd", "rev"),
                    valid_through={"a": "2026-12-27", "b": "2026-12-28", "c": "2027-01-04", "d": "2027-01-05"},
                    cases=[dict(id=name, series=1, question=name, checks=["review"], depends=list(deps),
                                **({"parent_case": parent} if parent else {}))
                           for name, deps, parent in [("last", "bd", "second"), ("second", "bc", "first"),
                                                       ("first", "a", None), ("later", "d", None)]])
        original = deepcopy(data)
        result = inspect_batch(data, today=date(2026, 12, 28))
        self.assertEqual(data, original)
        review = result["deadline_review"]
        self.assertEqual((review["date"], review["through"]), ("2026-12-28", "2027-01-04"))
        fields = review["fields"]
        self.assertEqual(list(fields), ["a", "b", "c"])
        self.assertEqual([f["days_left"] for f in fields.values()], [-1, 0, 7])
        self.assertEqual([f["expired"] for f in fields.values()], [True, False, False])
        self.assertEqual(fields["a"]["cases"], ["first", "second", "last"])
        self.assertEqual(fields["b"]["cases"], ["second", "last"])
        self.assertEqual(fields["c"]["cases"], ["second", "last"])
        self.assertEqual((review["case_count"], review["cell_count"]), (3, 6))
        self.assertEqual(set(result["changes"]), {"a"})
        self.assertEqual(result["plan"], inspect_batch(dict(data, valid_through={"a": "2026-12-27"}),
                                                      today=date(2026, 12, 28))["plan"])

    def test_deadline_review_does_not_promote_expired_or_unverified_evidence(self):
        keys = ["42.model", "42.price", "42.terms", "42.stock", "modely.offer", "other"]
        data = dict(entries={"skill": "s"}, inputs=dict.fromkeys(keys, digest(["url", "v"])),
                    products={"42": "车系"}, live_inputs=["modely.offer"],
                    valid_through=dict.fromkeys(keys, "2026-12-31"),
                    cases=[dict(id="q", series=1, question="q", checks=["test"], depends=keys)])
        ok = dict(status="ok", source="url", sha256="v")
        evidence = {"42.model": ok, "42.price": dict(ok, sha256="updated"),
                    "42.terms": {"status": "unverified"}, "42.stock": dict(ok, sha256="")}
        with patch("review_batch.refresh_sources", return_value=evidence) as fetch:
            offline = inspect_batch(data, today=date(2026, 12, 31))["deadline_review"]
            self.assertEqual(offline["fields"]["modely.offer"]["refresh"], "offline")
            self.assertEqual(offline["fields"]["other"]["refresh"], "manual")
            fetch.assert_not_called()
            result = inspect_batch(data, today=date(2027, 1, 1), refresh=True)
            fetch.assert_called_once_with(data)
        fields = result["deadline_review"]["fields"]
        self.assertEqual([fields[k]["refresh"] for k in keys],
                         ["matched", "changed", "unverified", "unverified", "unverified", "manual"])
        self.assertTrue(fields["42.model"]["expired"])
        self.assertEqual(result["plan"]["counts"], {"blocked": 1})
        self.assertEqual(result["deadline_review"]["cell_count"], 1)
        self.assertEqual(inspect_batch(data, today=self.day)["deadline_review"]["fields"], {})

    def test_card_and_market_text_are_tracked_but_version_only_changes_are_not(self):
        from review_batch import revision
        for entry, filename in [("skill", "workbuddy-market.json"), ("expert", "expert-config.json")]:
            self.assertIn(filename, self.ledger["behavior_files"][entry])
            initial = revision([filename])
            card = json.loads((ROOT / filename).read_text(encoding="utf8"))
            with patch("review_batch.Path.read_text", return_value=json.dumps(dict(card, version="9.0.0"))):
                self.assertEqual(revision([filename]), initial)
            key = "description_zh" if entry == "skill" else "description"
            with patch("review_batch.Path.read_text", return_value=json.dumps(dict(card, **{key: "新场景"}))):
                self.assertNotEqual(revision([filename]), initial)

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


class HaishiReviewTests(unittest.TestCase):
    def setUp(self):
        from test_review_byd_config import fixture, inspect, order, order_rows
        self.order = order(order_rows())
        self.config = inspect(fixture())
        self.wide = inspect(fixture(True))

    def test_live_review_reuses_the_same_named_order(self):
        from review_batch import refresh_sources
        data = dict(live_inputs=["haishi.config"], products={"10041": "2026款海狮06EV"},
                    cases=[], inputs={"haishi.config": "v"})
        with patch("review_batch.check_haishi_config", return_value=self.config) as browser, patch(
                "review_batch.check_order", return_value=self.order) as fetch:
            result = refresh_sources(data)
        self.assertEqual(result["haishi.config"]["status"], "ok")
        fetch.assert_called_once_with("10041", "2026款海狮06EV")
        browser.assert_called_once_with()
        with self.assertRaises(ValueError):
            refresh_sources(dict(data, products={}))

    def test_evidence_is_viewport_independent_but_not_price_independent(self):
        from review_batch import haishi_summary
        expected = haishi_summary(self.config, self.order)
        self.assertEqual(expected["status"], "ok")
        self.assertEqual(haishi_summary(self.wide, self.order)["sha256"], expected["sha256"])
        for change in ({"symbol": "●"}, {"column": 0}, {"option": "标配"}, {"column": 2}):
            doc = deepcopy(self.config)
            doc["trims"]["605领航版"].update(change)
            self.assertEqual(haishi_summary(doc, self.order)["status"], "unverified")
        for change in (dict(surcharge_yuan=0), dict(notes={}), dict(applicable_from="2026-13")):
            self.assertEqual(haishi_summary(dict(self.config, **change), self.order)["status"], "unverified")
        bad = deepcopy(self.order)
        bad["price"]["sha256"] = "wrong"
        self.assertEqual(haishi_summary(self.config, bad)["status"], "unverified")
        self.assertEqual(haishi_summary(self.config, {})["status"], "unverified")


class G50ReviewTests(unittest.TestCase):
    def setUp(self):
        from g50_config import SOURCE, SOURCES, SHEETS, ORDER_NOTE, unpriced_row, priced_row, full_digest
        rows = [priced_row(name, url, pos, price, option, code, 200000)
                for url, _, cols in SHEETS.values() for name, price, option, pos, code in cols if price is not None]
        unpriced = [unpriced_row(name, url, pos) for url, _, cols in SHEETS.values()
                    for name, price, _, pos, _ in cols if price is None]
        self.report = dict(status="ok", checked_at="2026-12-28T08:00:23+08:00", sources=SOURCES,
                           source=SOURCE, budget_yuan=200000, order_status="unverified", pending={}, rows=rows,
                           unpriced=unpriced, only=[], order_note=ORDER_NOTE, verified_sha256=full_digest(rows, unpriced))

    def test_selection_keeps_the_full_source_digest_but_checks_only_the_displayed_rows(self):
        from review_batch import g50_summary
        scope = ["舒适版", "奢享版"]
        part = dict(self.report, only=scope, rows=[])
        full = g50_summary(self.report)
        checked = g50_summary(part, requested=scope)
        self.assertEqual(checked["sha256"], full["sha256"])
        self.assertEqual((checked["trim_count"], checked["priced_count"]), (2, 0))
        self.assertEqual(len(checked["verified_fields"]), 2)
        self.assertTrue(all(x["seats"] == 7 and x["price_yuan"] is None for x in checked["verified_fields"]))
        self.assertEqual(sum(type(x["price_yuan"]) is int for x in full["verified_fields"]), 4)
        self.assertEqual(g50_summary(part)["status"], "unverified")
        for override in (dict(verified_sha256="wrong"), dict(order_note="不能直接下单"),
                         dict(only=scope[:1]), dict(unpriced=[]), dict(rows=self.report["rows"][:1])):
            self.assertEqual(g50_summary(dict(part, **override), requested=scope)["status"], "unverified")

    def test_wrong_option_total_or_added_trim_is_not_a_receipt_even_with_a_new_digest(self):
        from g50_config import full_digest
        from review_batch import g50_summary
        for field, changed in (("seat_text", "标配 2+2+3（7座），可选 2+3+2（5座）"),
                               ("options", [{"layout": [2, 3, 2], "seats": 5}]), ("optional_seats", 5)):
            data = deepcopy(self.report)
            row = next(x for x in data["rows"] if x["trim"] == "行政版")
            row[field] = changed
            data["verified_sha256"] = full_digest(data["rows"], data["unpriced"])
            self.assertEqual(g50_summary(data)["status"], "unverified")

    def test_price_unknown_is_distinct_from_zero_or_a_five_seat_substitution(self):
        from review_batch import g50_summary
        summary = g50_summary(self.report)
        self.assertEqual((summary["trim_count"], summary["priced_count"]), (6, 4))
        self.assertEqual(set(summary["unpriced_trims"]), {"舒适版", "奢享版"})
        first, second = self.report["unpriced"]
        for patch in (dict(price_yuan=0), dict(price_yuan=155800), dict(balance_yuan=0),
                      dict(optional_layout=[2, 3, 2]), dict(seats=5), dict(optional_seats=7),
                      dict(source=second["source"]), dict(price_text="155800 元")):
            item = dict(self.report, unpriced=[dict(first, **patch), second])
            self.assertEqual(g50_summary(item)["status"], "unverified")
        for removed in ([], [first], [first, first]):
            self.assertEqual(g50_summary(dict(self.report, unpriced=removed))["status"], "unverified")

    def test_digest_excludes_budget_but_checks_all_row_balances(self):
        from review_batch import g50_summary
        result = g50_summary(self.report)
        self.assertEqual(result["status"], "ok")
        self.report["budget_yuan"] += 1
        self.assertEqual(g50_summary(self.report)["status"], "unverified")
        for row in self.report["rows"]:
            row["balance_yuan"] += 1
        self.assertEqual(g50_summary(self.report)["sha256"], result["sha256"])

    def test_changed_file_missing_row_option_price_and_order_claim_cannot_certify(self):
        from review_batch import g50_summary
        rows = self.report["rows"]
        for override in [dict(order_status="ok"), dict(status="partial"), dict(rows=rows[:-1]),
                         dict(rows=[*rows, rows[0]]), dict(sources=self.report["sources"][:-1]),
                         dict(rows=[dict(rows[0], option_net_yuan=0), *rows[1:]])]:
            self.assertEqual(g50_summary(dict(self.report, **override))["status"], "unverified")

    def test_partial_g50_blocks_dependent_followup(self):
        data = dict(entries={"skill": "a", "expert": "b"}, live_inputs=["g50.config"],
                    inputs={"g50.config": "g", "guide": "v"}, runs=[],
                    cases=[dict(id="g", question="g", checks=["核对"], depends=["g50.config"]),
                           dict(id="next", question="n", checks=["核对"], depends=["guide"], parent_case="g")])
        with patch("review_batch.check_g50", return_value=dict(self.report, status="partial")):
            result = inspect_batch(data, refresh=True)
        self.assertEqual(result["plan"]["counts"], {"blocked": 4})


class MarketReviewTests(unittest.TestCase):
    def setUp(self):
        from test_market_seats import check, hua, jet
        self.pages = {**hua(), **jet()}
        self.report = check(self.pages, min_seats=6)
        keys = ["huajing.config", "l7.plain", "l7.new"]
        self.data = dict(entries={"skill": "a", "expert": "b"}, live_inputs=keys,
                         inputs=dict.fromkeys(keys), runs=[],
                         cases=[dict(id=k, question=k, checks=["核对"], depends=[k]) for k in keys])

    def test_share_one_request_and_block_only_the_failed_entry(self):
        import market_seats as m
        urls = [m.DETAIL, *(m.CONFIG + code for code, _ in m.L7.values())]
        for key, url in zip(self.data["live_inputs"], urls, strict=True):
            with self.subTest(failure=key), patch.object(m, "fetch", side_effect=lambda u: (
                    ("", "未返回") if u == url else (self.pages[u], None))) as read:
                result = inspect_batch(self.data, refresh=True)
                self.assertCountEqual([c.args[0] for c in read.call_args_list], self.pages)
                self.assertEqual(result["plan"]["counts"], {"blocked": 2, "untested": 4})
                self.assertEqual({r["case"] for r in result["plan"]["queue"] if r["missing"]}, {key})
                for k, summary in result["sources"].items():
                    if k == key:
                        self.assertEqual(summary["status"], "unverified")
                    else:
                        self.assertEqual(summary["sha256"], market_summary(self.report, k)["sha256"])

    def test_single_brand_does_not_request_the_other_manufacturer(self):
        for keys, series in [(["huajing.config"], "huajing"), (["l7.new", "l7.plain"], "l7")]:
            with patch("review_batch.check_market_seats", return_value=self.report) as check:
                result = refresh_sources(dict(self.data, live_inputs=keys))
                check.assert_called_once_with(series)
                self.assertEqual(list(result), keys)

    def test_only_observed_columns_and_sources_change_the_digest(self):
        from test_market_seats import check
        other = check(self.pages, 150000, seats=6)
        other["checked_at"] = "2025-03-14T15:01:02+08:00"
        for key in self.data["live_inputs"]:
            expected = market_summary(self.report, key)
            self.assertEqual(market_summary(other, key), dict(expected, checked_at=other["checked_at"]))
        item = other["verified"]["山海L7 PLUS"]
        first = market_summary(other, "l7.plain")["sha256"]
        item["rows"][0][2] += 1
        second = market_summary(other, "l7.plain")["sha256"]
        self.assertNotEqual(first, second)
        item["rows"][0][:2] = ["160km电七座测试0版", 7]
        third = market_summary(other, "l7.plain")["sha256"]
        self.assertNotEqual(second, third)
        item["position"] += " 新表"
        self.assertNotEqual(third, market_summary(other, "l7.plain")["sha256"])
        self.assertEqual(market_summary(other, "l7.new")["sha256"], market_summary(self.report, "l7.new")["sha256"])

    def test_missing_column_or_wrong_generation_never_confirms_a_table(self):
        from market_seats import HUA, L7
        for key, title in zip(self.data["live_inputs"], [HUA, *L7], strict=True):
            for change in (lambda v: v["rows"].pop(), lambda v: v["rows"][0].pop(1),
                           lambda v: v["rows"][0].__setitem__(1, 6),
                           lambda v: v["rows"].__setitem__(0, v["rows"][1]),
                           lambda v: v.update(position=""), lambda v: v.update(power="纯电"),
                           lambda v: v["sources"].__setitem__(-1, "https://example.org")):
                report = deepcopy(self.report)
                change(report["verified"][title])
                summary = market_summary(report, key)
                self.assertEqual(summary["status"], "unverified")
                self.assertNotIn("sha256", summary)


class FamilyReviewTests(unittest.TestCase):
    def setUp(self):
        from test_family_seats import jac_pages, read, sgmw_pages
        self.report = read({**jac_pages(), **sgmw_pages()})
        self.jac, self.sgmw = "江淮X8 E家", "星光730"
        for row in self.report["models"][self.jac]["trims"]:
            row["equipment"] = {"选装包": "感应电动尾门", "全景天窗": "●",
                                "副驾电动座椅": "—", "感应电动尾门": "○"}
        keys = ["family.jac", "family.sgmw", "family.seats"]
        self.data = dict(entries={"skill": "a", "expert": "b"}, live_inputs=keys,
                         inputs=dict.fromkeys(keys), runs=[],
                         cases=[dict(id=k, question=k, checks=["核对"], depends=[k]) for k in keys])

    def test_family_keys_share_one_fetch_preserve_time_and_legacy_digest(self):
        original = digest(self.report)
        with patch("review_batch.check_family_seats", return_value=self.report) as check:
            first = refresh_sources(self.data)
            check.assert_called_once_with()
            self.assertEqual(digest(self.report), original)
            self.assertEqual(first["family.seats"], source_summary(self.report))
            self.assertTrue(all(r["status"] == "ok" for r in first.values()))
            self.assertEqual({r["checked_at"] for r in first.values()}, {self.report["checked_at"]})
            self.report["checked_at"] = "2025-03-14T15:01:02+08:00"
            second = refresh_sources(self.data)
            self.assertEqual(check.call_count, 2)
            for key in self.data["live_inputs"]:
                self.assertEqual(second[key], dict(first[key], checked_at=self.report["checked_at"]))
            self.report["models"][self.sgmw]["trims"][0]["base"] += 1
            third = refresh_sources(self.data)
            self.assertEqual(third["family.jac"], second["family.jac"])
            for key in ("family.sgmw", "family.seats"):
                self.assertNotEqual(third[key]["sha256"], second[key]["sha256"])

    def test_only_affected_family_cases_block_when_other_brand_fails(self):
        for name, live in [(self.sgmw, "family.jac"), (self.jac, "family.sgmw")]:
            with self.subTest(unavailable=name):
                report = deepcopy(self.report)
                report["status"] = "unverified"
                report["models"][name]["status"] = "unverified"
                with patch("review_batch.check_family_seats", return_value=report):
                    result = inspect_batch(self.data, refresh=True)
                self.assertEqual(result["plan"]["counts"], {"blocked": 4, "untested": 2})
                self.assertEqual(result["sources"][live], family_summary(self.report, live))
                self.assertEqual({r["case"] for r in result["plan"]["queue"] if not r["missing"]}, {live})

    def test_family_partial_model_links_clock_and_row_fields_remain_pending(self):
        for key, name in [("family.jac", self.jac), ("family.sgmw", self.sgmw)]:
            for mutate in (lambda r: r.pop("checked_at"), lambda r: r["models"].pop(name),
                           lambda r: r["models"][name].pop("directory"),
                           lambda r: r["models"][name].update(source="https://example.org"),
                           lambda r: r["models"][name]["trims"].clear(),
                           lambda r: r["models"][name]["trims"][0].pop("seats"),
                           lambda r: r["models"][name]["trims"][0].update(base=0)):
                report = deepcopy(self.report)
                mutate(report)
                for item in (key, "family.seats"):
                    result = family_summary(report, item)
                    self.assertEqual(result["status"], "unverified")
                    self.assertNotIn("sha256", result)
        self.report["models"][self.jac]["trims"].pop()
        self.assertEqual(family_summary(self.report, "family.jac")["status"], "unverified")
        trims = self.report["models"][self.sgmw]["trims"]
        vehicles = {"car": dict(model=self.sgmw, brand="五菱", trims=[r["trim"] for r in trims])}
        self.assertEqual(family_summary(self.report, "family.sgmw", vehicles)["status"], "ok")
        trims.pop()
        self.assertEqual(family_summary(self.report, "family.sgmw", vehicles)["status"], "unverified")

    def test_jac_seat_read_does_not_certify_missing_or_inconsistent_equipment(self):
        for edit in (dict(equipment=None), dict(fee=0), dict(fee=1199), dict(base=9999),
                     dict(equipment={"选装包": "感应电动尾门", "感应电动尾门": "●",
                                     "全景天窗": "●", "副驾电动座椅": "—"})):
            report = deepcopy(self.report)
            report["models"][self.jac]["trims"][0].update(edit)
            self.assertEqual(family_summary(report, "family.jac")["status"], "unverified")
            self.assertEqual(family_summary(report, "family.sgmw")["status"], "ok")
        for row in self.report["models"][self.jac]["trims"]:
            row["equipment"] = None
        self.assertEqual(family_summary(self.report, "family.seats"), source_summary(self.report))
        self.assertEqual(family_summary(self.report, "family.jac")["status"], "unverified")


class PassengerReviewTests(unittest.TestCase):
    def setUp(self):
        from test_wuling_passenger import check, sample
        from review_batch import PASSENGER_BUDGET

        def change(key, rows, meta):
            if key == 334:
                meta["isOnSale"] = 0
            if key == 278:
                meta["minPrice"] -= 1
            if key == 331:
                rows[0][2] += "营运版"

        self.report = check(sample(change), PASSENGER_BUDGET, min_seats=1)
        self.key = "family.passenger"
        self.data = dict(entries={"skill": "a", "expert": "b"}, live_inputs=[self.key],
                         inputs={self.key: "previous"}, runs=[],
                         cases=[dict(id="columns", question="同名版型能坐几人？", checks=["核对"], depends=[self.key])])

    def test_independent_refresh_and_canonical_columns_preserve_observed_holds(self):
        original = digest(self.report)
        with patch("review_batch.check_family_seats") as shared, patch(
                "wuling_passenger.check", return_value=self.report) as read:
            result = inspect_batch(self.data, refresh=True)
            shared.assert_not_called()
            read.assert_called_once_with(999999, min_seats=1)
        self.assertEqual(digest(self.report), original)
        summary = result["sources"][self.key]
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["pending_models"], ["五菱扬光L", "五菱宏光增程版"])
        self.assertEqual(summary["pending_columns"], 5)
        self.assertEqual(result["changes"][self.key]["observed"], digest([summary["source"], summary["sha256"]]))
        self.report["checked_at"] = "2026-01-02T00:00:00+08:00"
        self.report["scope"] = "different reader guidance"
        self.report["models"]["五菱扬光"]["eligible"].reverse()
        self.assertEqual(family_summary(self.report, self.key), dict(summary, checked_at=self.report["checked_at"]))
        for model, bucket, field, value in [("五菱扬光", "eligible", "seats", 8),
                                            ("五菱扬光L", "pending", "yuan", 100003),
                                            ("五菱宏光增程版", "pending", "trim", "增程式混动 123KM 新版")]:
            report = deepcopy(self.report)
            report["models"][model][bucket][0][field] = value
            self.assertNotEqual(family_summary(report, self.key)["sha256"], summary["sha256"])
        a, b = self.report["models"]["五菱扬光"]["eligible"]
        a["column"], b["column"] = b["column"], a["column"]
        self.assertNotEqual(family_summary(self.report, self.key)["sha256"], summary["sha256"])

    def test_passenger_audit_binds_brake_marks_to_the_correct_column(self):
        original = family_summary(self.report, self.key)["sha256"]
        first, second = self.report["models"]["五菱扬光"]["eligible"]
        first["brakes"], second["brakes"] = second["brakes"], first["brakes"]
        self.assertNotEqual(family_summary(self.report, self.key)["sha256"], original)
        first["brakes"]["前盘后盘式制动"] = "标配"
        self.assertEqual(family_summary(self.report, self.key)["status"], "unverified")

    def test_package_cannot_claim_items_are_individually_orderable(self):
        from review_batch import PASSENGER_BUDGET, passenger_summary
        from test_wuling_passenger import PassengerTests, check
        for key, value in (("standalone_availability", "可选"), ("bundle_required", "必须"),
                           ("standalone_price_yuan", 0)):
            report = check(PassengerTests.option_pages(), PASSENGER_BUDGET, min_seats=1)
            row, = [r for r in report["models"]["五菱扬光"]["eligible"] if r["package"]]
            row["package"][key] = value
            self.assertEqual(passenger_summary(report)["status"], "unverified")

    def test_package_price_and_footnote_both_trigger_review(self):
        from review_batch import PASSENGER_BUDGET, passenger_summary
        from test_wuling_passenger import PassengerTests, check
        def read(**fields):
            report = check(PassengerTests.option_pages(**fields), PASSENGER_BUDGET, min_seats=1)
            return passenger_summary(report)["sha256"]
        self.assertNotEqual(read(), read(label="舒适选装包（1751元）"))
        self.assertNotEqual(read(), read(note="123km 9座测试版 舒适选装包：包含通风+后盘式制动"))

    def test_bad_columns_counts_directory_or_unavailable_model_block_reuse(self):
        for change in (lambda r, m, row: r.update(directory="https://example.org/"),
                       lambda r, m, row: r.pop("checked_at"),
                       lambda r, m, row: r.update(unverified_models=1),
                       lambda r, m, row: r["filters"].update(min_seats=6),
                       lambda r, m, row: r["models"].pop("五菱扬光Pro"),
                       lambda r, m, row: r["counts"].update(pending=0),
                       lambda r, m, row: m.update(source="https://example.org/"),
                       lambda r, m, row: m.update(status="unverified"),
                       lambda r, m, row: m.update(power="增程"),
                       lambda r, m, row: m["reasons"].clear(),
                       lambda r, m, row: m["pending"].pop(),
                       lambda r, m, row: row.update(column=2),
                       lambda r, m, row: row.update(column=3),
                       lambda r, m, row: row.update(column=True),
                       lambda r, m, row: row.update(trim=""),
                       lambda r, m, row: row.update(trim="123km 八 座测试版"),
                       lambda r, m, row: row.update(seats=True),
                       lambda r, m, row: row.update(yuan=0)):
            report = deepcopy(self.report)
            model = report["models"]["五菱扬光L"]
            change(report, model, model["pending"][0])
            with self.subTest(change=change):
                failed = family_summary(report, self.key)
                self.assertEqual(failed["status"], "unverified")
                self.assertNotIn("sha256", failed)

    def test_network_failure_blocks_only_passenger_cases_without_erasing_pass(self):
        from test_family_seats import jac_pages, read, sgmw_pages
        shared = read({**jac_pages(), **sgmw_pages()})
        self.data["live_inputs"].append("family.sgmw")
        self.data["inputs"]["family.sgmw"] = "previous"
        self.data["cases"].append(dict(id="other", question="车身结构？", checks=["核对"], depends=["family.sgmw"]))
        with patch("review_batch.check_family_seats", return_value=shared), patch(
                "review_batch.check_wuling_passenger", return_value=self.report) as reader:
            first = inspect_batch(self.data, refresh=True)
            for k, change in first["changes"].items():
                self.data["inputs"][k] = change["observed"]
            cell = next(row for row in first["plan"]["queue"] if row["case"] == "columns")
            self.data["runs"].append(dict(id="pass", case=cell["case"], entry=cell["entry"],
                                          fingerprint=cell["fingerprint"], evidence="fixture", outcome="passed",
                                          build="test"))
            reader.side_effect = OSError("offline")
            failed = inspect_batch(self.data, refresh=True)
            self.assertIsNone(failed["changes"][self.key]["observed"])
            self.assertEqual(failed["plan"]["counts"], {"blocked": 2, "untested": 2})
            self.assertEqual({row["case"] for row in failed["plan"]["queue"] if row["missing"]}, {"columns"})
            reader.side_effect = None
            restored = inspect_batch(self.data, refresh=True)
            self.assertEqual(len(restored["plan"]["passed"]), 1)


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

    def test_wuling_same_brand_distinct_trims_and_failure_scope(self):
        pages = {}
        for model in ("miniev", "xingguangs"):
            key = model + ".config"
            self.data["live_inputs"].append(key)
            self.data["inputs"][key] = None
            self.data["cases"].append(dict(id=model, question=model, checks=["check"], depends=[key]))
            pages[model] = dict(status="ok", source="https://example.org/" + model, trims={"a": 49000},
                                catalog=dict(source="https://example.org/catalog", status="ok", high=50000))
        with patch("review_batch.check_wuling_config", side_effect=pages.__getitem__) as reader:
            self.baseline()
            self.assertCountEqual([c.args[0] for c in reader.call_args_list], pages)
            pages["miniev"]["catalog"]["high"] += 1000
            updated = inspect_batch(self.data, refresh=True)
            self.assertEqual(set(updated["changes"]), {"miniev.config"})
            self.assertEqual(updated["sources"]["miniev.config"]["catalog"]["status"], "ok")
            pages["xingguangs"]["status"] = "unverified"
            report = inspect_batch(self.data, refresh=True)
            self.assertEqual({(r["case"], r["status"]) for r in report["plan"]["queue"]},
                             {("miniev", "retest"), ("xingguangs", "blocked")})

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
