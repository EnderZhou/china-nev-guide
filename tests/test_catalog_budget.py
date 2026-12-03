from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from catalog_budget import REF, invoice_price_ceiling, load_budget_catalog, load_catalog, main, shortlist, trim_key


class CatalogBudgetTests(unittest.TestCase):
    def setUp(self):
        self.trims = list(load_catalog())

    def test_single_invoice_distinguishes_estimated_and_excluded_tax(self):
        cases = (
            ("none", "未计购置税", "140,300.00", "15,300.00"),
            ("half_2026_2027", "估算购置税 ￥6,053.10", "146,353.10", "21,353.10"),
            ("full", "估算购置税 ￥12,106.19", "152,406.19", "27,406.19"),
        )
        for mode, tax_label, total, overage in cases:
            with self.subTest(mode=mode):
                output = StringIO()
                args = ["catalog_budget.py", "125000", "--invoice-price", "136800",
                        "--reserve", "3500", "--tax", mode, "--invoice-date", "2026-11-29"]
                with patch.object(sys, "argv", args), redirect_stdout(output):
                    main()
                self.assertIn(tax_label, output.getvalue())
                self.assertIn(f"合计 ￥{total}", output.getvalue())
                self.assertIn(f"超出 ￥{overage}", output.getvalue())

    def test_new_lafa5_budget_excludes_older_preview_prices(self):
        rows = list(shortlist(load_budget_catalog(), 110000, powertrain="纯电"))
        self.assertEqual([(trim.name, trim.price) for trim, *_ in rows if trim.model == "Lafa5"],
                         [("2027 款 560 Pro", 105800)])
        old = [trim.name for trim in load_budget_catalog(historical_lafa5=True) if trim.model == "Lafa5"]
        self.assertIn("515Pro", old)
        self.assertIn("500Ultra", old)

    def test_lafa5_launch_price_applies_only_to_listed_window_and_model(self):
        baseline = list(load_budget_catalog())
        for order_date in ("2026-11-27", "2026-12-31"):
            with self.subTest(order_date=order_date):
                catalog = list(load_budget_catalog(lafa5_order_date=order_date))
                self.assertEqual([trim for trim in catalog if trim.model != "Lafa5"],
                                 [trim for trim in baseline if trim.model != "Lafa5"])
                rows = list(shortlist(catalog, 110000, powertrain="纯电"))
                self.assertEqual([(trim.name, trim.price, balance) for trim, _, balance, _ in rows
                                  if trim.model == "Lafa5"],
                                 [("2027 款 560 Pro", 102800, 7200), ("2027 款 640 Pro", 108800, 1200)])
        for order_date in ("2026-11-26", "2027-01-01"):
            with self.subTest(order_date=order_date), self.assertRaisesRegex(ValueError, "优惠记录的窗口"):
                list(load_budget_catalog(lafa5_order_date=order_date))

    def test_lafa5_launch_trial_output_discloses_eligibility_and_invoice_assumptions(self):
        stdout = StringIO()
        with patch.object(sys, "argv", ["catalog_budget.py", "110000", "--lafa5-order-date", "2026-12-31",
                                         "--invoice-date", "2027-01-02"]), redirect_stdout(stdout):
            main()
        self.assertIn("2026-12-31 官方下定", stdout.getvalue())
        self.assertIn("预计开票日期：2027-01-02", stdout.getvalue())
        self.assertIn("640 Pro\t车价 ￥108,800", stdout.getvalue())
        self.assertIn("优惠资格及实际订单待核", stdout.getvalue())

    def test_b_series_option_quotes_match_catalog_and_price_components(self):
        evidence = (REF / "november-configurator-offers.md").read_text(encoding="utf-8")
        evidence = evidence.split("### 悦享版短续航与长续航同组选装比价", 1)[1]
        evidence = evidence.split("## 月底以后还能按这个价下单吗", 1)[0]
        catalog = {(trim.model, trim_key(trim.name)): trim.price
                   for trim in self.trims if trim.model in {"B01", "B10"}}
        checked = set()
        for line in evidence.splitlines():
            match = re.match(r"^\| (B01|B10) (\d+ (?:悦享|激光雷达版)) \|", line)
            if not match:
                continue
            model, trim_name = match.groups()
            if trim_name.endswith("悦享"):
                trim_name += "版"
            key = model, trim_key(trim_name)
            self.assertNotIn(key, checked)
            checked.add(key)
            vehicle, comfort, ptc, total = [
                int(cell.strip().replace(",", "")) for cell in line.strip("|").split("|")[1:5]
            ]
            self.assertEqual(vehicle, catalog[key])
            self.assertEqual(comfort, {"B01": 4000, "B10": 10000}[model])
            self.assertEqual(ptc, 1300)
            self.assertEqual(total, vehicle + comfort + ptc)

        for model, name, base, total in re.findall(
            r"(B01|B10) (\d+) 舒享从 ([\d,]+) 元到 ([\d,]+) 元", evidence
        ):
            key = model, trim_key(f"{name}舒享版")
            self.assertNotIn(key, checked)
            checked.add(key)
            self.assertEqual(int(base.replace(",", "")), catalog[key])
            self.assertEqual(int(total.replace(",", "")), catalog[key] + 1300)
        self.assertEqual(checked, catalog.keys())

    def test_catalog_and_seat_evidence(self):
        self.assertEqual(len(self.trims), 65)
        self.assertEqual(len({(t.model, t.name) for t in self.trims}), 65)
        self.assertEqual(sum(t.seats is not None for t in self.trims), 57)
        self.assertEqual({t.seats for t in self.trims if t.model == "C16"}, {5, 6})

    def test_client_acceptance_matrix_tracks_every_catalog_product(self):
        checklist = Path(__file__).with_name("client-test-all-models.md").read_text(encoding="utf-8-sig")
        checklist = checklist.split("## 全车型客户端验收索引", 1)[0]
        rows = re.findall(r"^\| ([A-Za-z][A-Za-z0-9 ]*) \| [^|]+ \| ([^|]+) \|$", checklist, re.MULTILINE)
        expected = {trim.model for trim in self.trims} | {"A10s", "Lafa5 Ultra"}
        self.assertCountEqual([product for product, _ in rows], expected)
        for product, criteria in rows:
            with self.subTest(product=product):
                link = re.search(r"\]\(([^)]+)\)$", criteria)
                self.assertIsNotNone(link, criteria)
                reference = (Path(__file__).parent / link[1]).resolve()
                self.assertEqual(reference.parent, REF.resolve())
                self.assertTrue(reference.is_file(), reference)

    def test_order_rows_match_catalog_guidance_for_each_configurable_trim(self):
        expected = {(trim.model, trim_key(trim.name)): trim.price
                    for trim in self.trims if trim.has_configurator}
        actual = {}
        index = (REF / "official-order-matrix.md").read_text(encoding="utf-8")
        for model, link in re.findall(r"^- \[([A-Z][0-9]{2})，[^\]]+\]\((order-[^)]+)\)",
                                      index, re.MULTILINE):
            table = (REF / link).read_text(encoding="utf-8").split("\n## ", 1)[0]
            rows = [row for row in table.splitlines() if row.startswith("| ")][1:]
            for row in rows:
                filters, name, price, _, _ = (cell.strip() for cell in row.strip("|").split("|"))
                power = "增程" if "增程" in filters else "纯电"
                key = model, trim_key(f"{power} {name}")
                self.assertNotIn(key, actual, row)
                actual[key] = int(price.split("→")[0].strip().replace(",", ""))
        self.assertEqual(actual, expected)

    def test_seats_match_power_and_seat_configuration(self):
        self.assertNotEqual(trim_key("纯电 630尊享版 6座"), trim_key("增程 630尊享版 6座"))
        self.assertEqual(trim_key("从容六座 增程 280尊享版"), trim_key("增程 280尊享版 6座"))

    def test_public_preview_is_distinguished_from_unverified_order_entry(self):
        rows = list(shortlist(self.trims, Decimal("130000")))
        flags = {(t.model, status) for t, _, _, status in rows}
        self.assertIn(("Lafa5", "有配置预览，订购待核"), flags)
        self.assertIn(("T03", "有配置预览，订购待核"), flags)

    def test_seven_seat_shortlist_crosses_series(self):
        rows = list(shortlist(self.trims, Decimal("250000"), min_seats=7))
        result = [(t.model, t.price, t.seats) for t, _, _, status in rows if status == "通过指导价初筛"]
        self.assertEqual(result, [("D19", 239800, 7), ("D19", 249800, 7), ("D99", 249800, 7)])
        self.assertTrue(all(status == "有配置预览，订购待核、座位待核" for t, _, _, status in rows if t.model == "C01"))
        self.assertFalse(any(t.model == "C16" for t, *_ in rows))

    def test_exact_six_seats_excludes_seven_and_keeps_unconfirmed_separate(self):
        rows = list(shortlist(self.trims, 300000, exact_seats=6, powertrain="增程"))
        confirmed = {t.model for t, _, _, _ in rows if t.seats == 6}
        self.assertEqual(confirmed, {"C16", "D19"})
        self.assertTrue(all(t.seats in (6, None) for t, _, _, _ in rows))
        self.assertTrue(any("座位待核" in status for t, _, _, status in rows if t.model == "C01"))

        output = StringIO()
        with patch("sys.argv", ["catalog_budget.py", "300000", "--exact-seats", "6"]), redirect_stdout(output):
            main()
        self.assertIn("座位筛选：仅 6 座", output.getvalue())
        self.assertIn("预算内但座位待核", output.getvalue())

    def test_confirmed_only_reports_one_budget_gap_without_unverified_trims(self):
        output = StringIO()
        args = ["catalog_budget.py", "140000", "--exact-seats", "6", "--confirmed-only"]
        with patch("sys.argv", args), redirect_stdout(output):
            main()
        result = output.getvalue()
        self.assertIn("C16 从容六座 增程 280尊享版", result)
        self.assertIn("超预算 ￥8,800.00。预算上限仍为 ￥140,000.00", result)
        for model in ("T03", "C01", "D19"):
            self.assertNotIn(model, result)

    def test_seventy_thousand_price_and_landing_budget(self):
        price_rows = list(shortlist(self.trims, 70000))
        self.assertEqual([(trim.model, trim.price) for trim, *_ in price_rows], [
            ("T03", 59900), ("A05", 63900), ("A10", 65800),
            ("A05", 67900), ("A10", 69800), ("T03", 69900),
        ])
        landing = list(shortlist(self.trims, 70000, reserve=4000,
                                 tax_mode="half_2026_2027", invoice_date="2026-11-25"))
        self.assertEqual(len(landing), 1)
        trim, tax, balance, status = landing[0]
        self.assertEqual((trim.model, trim.price, tax, balance, status),
                         ("T03", 59900, Decimal("2650.44"), Decimal("3449.56"),
                          "有配置预览，订购待核"))

    def test_cli_shows_what_estimated_total_and_remainder_include(self):
        output = StringIO()
        argv = ["catalog_budget.py", "70000", "--reserve", "4000",
                "--tax", "half_2026_2027", "--invoice-date", "2026-11-25"]
        with patch("sys.argv", argv), redirect_stdout(output):
            main()
        result = output.getvalue()
        self.assertIn("预留费用 ￥4,000.00", result)
        self.assertIn("合计 ￥66,550.44", result)
        self.assertIn("剩余 ￥3,449.56", result)
        self.assertIn("有配置预览，订购待核", result)

    def test_cli_separates_preview_from_configurator_for_novice_budget(self):
        output = StringIO()
        with patch("sys.argv", ["catalog_budget.py", "70000"]), redirect_stdout(output):
            main()
        selectable, pending = output.getvalue().split("预算内但订购待核（按历史指导价）")
        self.assertIn("A05", selectable)
        self.assertIn("A10", selectable)
        self.assertNotIn("T03", selectable)
        self.assertIn("T03", pending)
        self.assertNotIn("A05", pending)

    def test_cli_keeps_preview_only_budget_results_visible(self):
        output = StringIO()
        with patch("sys.argv", ["catalog_budget.py", "60000"]), redirect_stdout(output):
            main()
        result = output.getvalue()
        self.assertIn("预算内但订购待核（按历史指导价）", result)
        self.assertIn("T03", result)
        self.assertIn("在本地目录已核范围内，暂无同时符合本次预算、筛选条件且有官网选配入口", result)

    def test_low_budget_and_reserved_costs(self):
        rows = list(shortlist(self.trims, Decimal("85000"), reserve=Decimal("4500"),
                              tax_mode="half_2026_2027"))
        last_t, tax, remainder, status = rows[-1]
        self.assertEqual((last_t.model, last_t.name, tax, remainder),
                         ("A10", "505悦享版", Decimal("3398.23"), Decimal("301.77")))
        self.assertEqual({t.model for t, *_ in rows}, {"A05", "A10", "T03"})

    def test_full_tax_can_exclude_a_trim_that_fits_the_half_tax_scenario(self):
        candidate = next(t for t in self.trims if t.model == "B10" and t.name == "540舒享版")
        half = list(shortlist([candidate], 105800, tax_mode="half_2026_2027"))
        self.assertEqual(half[0][1:3], (Decimal("4415.93"), Decimal("1584.07")))
        self.assertEqual(list(shortlist([candidate], 105800, tax_mode="full")), [])
        full = list(shortlist([candidate], 110000, tax_mode="full"))
        self.assertEqual(full[0][1:3], (Decimal("8831.86"), Decimal("1368.14")))

    def test_unconfirmed_taxes_cannot_silently_apply(self):
        with self.assertRaises(ValueError):
            list(shortlist(self.trims, Decimal("85000"), tax_mode="auto"))

    def test_invoice_date_limits_the_half_tax_scenario(self):
        expected = list(shortlist(self.trims, 85000, tax_mode="half_2026_2027"))
        for day in ("2026-01-01", "2027-01-01", "2027-12-31"):
            self.assertEqual(list(shortlist(self.trims, 85000, tax_mode="half_2026_2027",
                                            invoice_date=day)), expected)
        for day in ("2025-12-31", "2028-01-01", "2027-02-29"):
            with self.subTest(day=day), self.assertRaises(ValueError):
                list(shortlist(self.trims, 85000, tax_mode="half_2026_2027", invoice_date=day))
        full = list(shortlist(self.trims, 85000, tax_mode="full", invoice_date="2028-01-01"))
        self.assertEqual(full, list(shortlist(self.trims, 85000, tax_mode="full")))

    def test_buying_evidence_routes_cover_every_catalog_trim(self):
        doc = (REF / "buying-evidence.md").read_text(encoding="utf-8")
        counts = {}
        for model, count, target in re.findall(r"^\| ([^|]+?) \| (\d+) \| \[[^]]+\]\(([^)]+)\)", doc, re.MULTILINE):
            self.assertTrue((REF / target.partition("#")[0]).is_file(), target)
            counts[model.removesuffix("（含 A10s）")] = int(count)
        expected = {}
        for trim in self.trims:
            model = "Lafa5／Ultra 2026 款" if trim.model == "Lafa5" else trim.model
            expected[model] = expected.get(model, 0) + 1
        expected["Lafa5／Ultra 2027 款"] = sum(trim.model == "Lafa5" for trim in load_budget_catalog())
        self.assertEqual(counts, expected)

    def test_cli_does_not_show_unverified_seating_as_a_match(self):
        output = StringIO()
        with patch("sys.argv", ["catalog_budget.py", "250000", "--seats", "7"]), redirect_stdout(output):
            main()
        confirmed, unresolved = output.getvalue().split("预算内但座位待核")
        self.assertIn("D19", confirmed)
        self.assertIn("D99", confirmed)
        self.assertNotIn("C01", confirmed)
        self.assertIn("C01", unresolved)

    def test_seven_seat_invoice_price_caps_hold_to_the_next_yuan(self):
        from facts import compute_tax

        doc = (REF / "catalog-budget-examples.md").read_text(encoding="utf-8")
        for price, field in ((235576, "due"), (226000, "original")):
            self.assertIn(f"**{price:,} 元**", doc)
            self.assertLessEqual(price + compute_tax(price)[field] + 4000, 250000)
            next_price = price + 1
            self.assertGreater(next_price + compute_tax(next_price)[field] + 4000, 250000)

    def test_invoice_ceiling_at_and_above_the_tax_reduction_cap(self):
        from facts import compute_tax

        doc = (REF / "catalog-budget-examples.md").read_text(encoding="utf-8")
        for budget, expected in ((360000, 339000), (370000, 348186)):
            with self.subTest(budget=budget):
                ceiling = invoice_price_ceiling(budget, 6000, "half_2026_2027")
                self.assertEqual(ceiling, expected)
                total = ceiling + compute_tax(ceiling)["due"] + 6000
                next_total = ceiling + 1 + compute_tax(ceiling + 1)["due"] + 6000
                self.assertLessEqual(total, budget)
                self.assertGreater(next_total, budget)
                self.assertIn(f"{ceiling:,} 元", doc)
        self.assertIn(f"{total:,.2f} 元", doc)
        self.assertIn(f"{next_total:,.2f} 元", doc)

    def test_family_budget_example_matches_catalog_and_rear_seat_evidence(self):
        doc = (REF / "catalog-budget-examples.md").read_text(encoding="utf-8")
        example = doc.split("## 25 万裸车，要七座", 1)[1]
        d99 = {trim_key(t.name): t for t in self.trims if t.model == "D99"}
        base = d99[trim_key("增程 480 尊享版")]
        upgraded = d99[trim_key("增程 480 智尊版")]
        self.assertEqual((base.seats, upgraded.seats), (7, 7))
        for value in (base.price, upgraded.price, upgraded.price - base.price,
                      upgraded.price - 250000):
            self.assertIn(f"{value:,} 元", example)
        self.assertIn("无 EZE 便捷进出", example)
        family = (REF / "family-test-drive.md").read_text(encoding="utf-8")
        self.assertIn("| D99 纯电及增程尊享版 | 无 |", family)
        self.assertIn("| D99 纯电及增程智尊版、旗舰版 | 标配 |", family)

    def test_powertrain_filter_applies_to_confirmed_and_pending_seats(self):
        for power, expected in (
            ("纯电", [("D19", 249800)]),
            ("增程", [("D19", 239800), ("D99", 249800)]),
        ):
            with self.subTest(power=power):
                rows = list(shortlist(self.trims, 250000, min_seats=7, powertrain=power))
                self.assertEqual([(t.model, t.price) for t, *_ in rows if t.seats == 7], expected)
                self.assertTrue(all(t.powertrain == power for t, *_ in rows))
                self.assertTrue(any(t.model == "C01" and t.seats is None for t, *_ in rows))
                self.assertEqual(any(t.model == "T03" for t, *_ in rows), power == "纯电")

    def test_b10_options_change_budget_result(self):
        version_prices = {t.name: t.price for t in self.trims if t.model == "B10"}
        base = version_prices["540悦享版"]
        with_comfort = base + 10000
        with_both = with_comfort + 1300
        longer_range = version_prices["610悦享版"] + 10000 + 1300
        self.assertLessEqual(with_comfort, 120000)
        self.assertGreater(with_both, 120000)
        doc = (REF / "catalog-budget-examples.md").read_text(encoding="utf-8")
        section = doc.split("## 只买纯电，12 万元车价", 1)[1]
        for cost in (with_comfort, with_both, longer_range):
            self.assertIn(f"**{cost:,} 元**", section)

    def test_b10_option_price_is_used_for_landing_tax_example(self):
        from facts import compute_tax

        doc = (REF / "catalog-budget-examples.md").read_text(encoding="utf-8")
        section = doc.split("## B10 加选装，购置税和落地额会差多少", 1)[1]
        for price in (109800, 121100):
            tax = compute_tax(price)["due"]
            total = price + tax + 4000
            self.assertIn(f"| {price:,} 元 | {tax:,.2f} 元 | {total:,.2f} 元 |", section)

    def test_c01_landing_example_matches_catalog_and_tax_scenarios(self):
        from facts import compute_tax

        trims = [trim for trim in self.trims if trim.model == "C01" and trim.powertrain == "增程"]
        self.assertEqual(sorted(trim.price for trim in trims), [136800, 145800, 155800])
        doc = (REF / "t03-c01-buying.md").read_text(encoding="utf-8")
        example = doc.split("### 如果十五万是落地预算", 1)[1]
        for price, tax_field in ((136800, "due"), (145800, "due"), (136800, "original")):
            total = price + 4000 + compute_tax(price)[tax_field]
            self.assertIn(f"{total:,.2f} 元", example)
            self.assertIn(f"{abs(150000 - total):,.2f} 元", example)
        for ceiling, tax_field in ((139813, "due"), (134130, "original")):
            self.assertIn(f"{ceiling:,} 元", example)
            self.assertLessEqual(ceiling + compute_tax(ceiling)[tax_field] + 4000, 150000)
            above_ceiling = ceiling + 1
            self.assertGreater(above_ceiling + compute_tax(above_ceiling)[tax_field] + 4000, 150000)

    def test_d99_option_summary_matches_all_six_catalog_prices(self):
        doc = (REF / "order-d99.md").read_text(encoding="utf-8")
        table = doc.split("## 六版默认价与已核选装组合", 1)[1].split("\n## ", 1)[0]
        rows = re.findall(r"^\| ((?:增程|纯电) [^|]+?) \| ([\d,]+) 元 \| (.+?) \|$", table, re.M)
        prices = {trim_key(trim.name): trim.price for trim in self.trims if trim.model == "D99"}
        premiums = {
            "尊享": {"科技套装": 6000},
            "智尊": {"仅森野氧舱": 5000, "三项全选": 20000},
            "旗舰": {"森野氧舱": 5000},
        }
        self.assertCountEqual([trim_key(name + "版") for name, _, _ in rows], prices)
        for name, listed_price, options in rows:
            with self.subTest(trim=name):
                base = prices[trim_key(name + "版")]
                self.assertEqual(int(listed_price.replace(",", "")), base)
                self.assertEqual(
                    options, "；".join(f"{option} {base + premium:,} 元"
                                      for option, premium in premiums[name.split()[-1]].items()),
                )

    def test_d99_technology_package_budget_matches_order_and_equity_references(self):
        from facts import compute_tax

        base = next(trim for trim in self.trims if trim.model == "D99"
                    and trim_key(trim.name) == trim_key("增程 480 尊享版"))
        self.assertEqual((base.seats, base.price), (7, 249800))
        order = (REF / "order-d99.md").read_text(encoding="utf-8")
        section = order.split("## 25 万裸车预算，D99 增程 480 尊享七座", 1)[1]
        offers = (REF / "november-configurator-offers.md").read_text(encoding="utf-8")
        indexed = offers.split("### D99 增程 480 尊享的双芯片与科技套装", 1)[1]
        equipped = base.price + 6000
        for doc in (section, indexed):
            self.assertIn(f"{equipped:,} 元", doc)
            self.assertIn("2026-11-30 24:00", doc)
        self.assertIn(f"加科技套装超 {equipped - 250000:,} 元", section)
        self.assertIn("10,000 元卡片标价未再计入", section)
        self.assertGreater(base.price + compute_tax(base.price)["due"] + 4000, 250000)

    def test_d19_seven_seat_option_landing_shortfall(self):
        from facts import compute_tax

        doc = (REF / "order-d19-seven-seats.md").read_text(encoding="utf-8")
        for price, total in (
            (249300, Decimal("264330.97")),
            (248300, Decimal("263286.73")),
            (259300, Decimal("274773.45")),
        ):
            self.assertEqual(price + 4000 + compute_tax(price)["due"], total)
            self.assertIn(f"{total:,.2f} 元", doc)
            self.assertGreater(total, 250000)

    def test_a05_black_roof_landing_estimates_and_invoice_limit(self):
        from facts import compute_tax

        doc = (REF / "order-a05.md").read_text(encoding="utf-8")
        for price, total in ((68900, Decimal("75948.67")), (70900, Decimal("78037.17"))):
            with self.subTest(price=price):
                self.assertEqual(price + 4000 + compute_tax(price)["due"], total)
                self.assertIn(f"{total:,.2f} 元", doc)
                self.assertIn(f"{total - 70000:,.2f} 元", doc)
        ceiling = invoice_price_ceiling(70000, 4000, "half_2026_2027")
        self.assertEqual(ceiling, 63203)
        self.assertIn(f"{ceiling:,} 元", doc)

    def test_a05s_comparison_uses_a05_prices_and_features(self):
        prices = {trim.name: trim.price for trim in self.trims if trim.model == "A05"}
        base = prices["510激光雷达版"]
        upgraded = prices["510S"]
        text = (REF / "order-a05.md").read_text(encoding="utf-8")
        section = text.split("## A05S 贵", 1)[1]
        for value in (base, upgraded, upgraded - base):
            self.assertIn(f"{value:,} 元", section)
        for feature in ("53 kWh", "约 16 分钟", "主副驾座椅通风", "前排扩大到前后排", "carTypeId=24"):
            self.assertIn(feature, section)
        self.assertEqual(len(prices), 5)
