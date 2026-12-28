"""Verify the current release's skill entry points and bundled purchase evidence."""
import hashlib
from io import BytesIO
import json
import os
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SKILL = "china-nev-guide"
SOURCE = ROOT / "source" / SKILL
VERSION = json.loads((ROOT / "expert-config.json").read_text(encoding="utf-8"))["version"]
ARTIFACT_ROOT = Path(os.environ.get("NEV_CANDIDATE_ROOT", ROOT))
RELEASE = ARTIFACT_ROOT / "packages" / ("v" + VERSION)


sys.path.insert(0, str(ROOT / "scripts"))
from build_packages import check_reference_links


def bind_columns(row):
    """The fixture's table header, including the selected option combination."""
    keys = dict(model="测试车系", trim=row["trim"], lookup_id="fixture-turn")
    bound = dict(row, **keys, official_hosts=["example.com"])
    for field in ("price", "seats"):
        bound[field] = dict(row[field], **keys)
    if "required_options" in row:
        options = row["required_options"]
        combo = [f"选装{i}" for i in range(len(options))]
        bound["combination"] = combo
        bound["required_options"] = [
            dict(value, **keys, option=name, combination=combo) for name, value in zip(combo, options)
        ]
    return bound


class PackageTests(unittest.TestCase):
    def test_published_notes_exclude_private_session_references(self):
        def check(label, text):
            notes = re.sub(r"https?://[^\s\])）>]+", "", text)
            for pattern in (r"(?<![0-9a-f])[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?![0-9a-f])",
                            r"(?:会话|任务|session|task)(?:编号|号|[ _-]?id)?[ ：:#\x60（(]*[0-9a-f]{8}(?![a-z0-9])"):
                self.assertIsNone(re.search(pattern, notes, re.I), label)
        check("client history", (ROOT / "tests/client-test-all-models.md").read_text(encoding="utf-8"))
        for suffix in ("", "-workbuddy-skill", "-workbuddy"):
            with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as package:
                for file in package.namelist():
                    if file.endswith((".md", ".json", ".yaml")):
                        check(file, package.read(file).decode("utf-8"))

    def test_store_hotline_conflicts_do_not_distribute_obsolete_contact_numbers(self):
        for suffix, prefix in (("", ""), ("-workbuddy-skill", ""), ("-workbuddy", f"skills/{SKILL}/")):
            with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as package:
                for filename in ("sources.json", "ownership-and-order.md"):
                    text = package.read(prefix + "references/" + filename).decode("utf-8")
                    if filename == "ownership-and-order.md":
                        self.assertNotIn("按标签理解", text)
                        self.assertNotRegex(text, r"400[- ]?\d{3}[- ]?\d{4}")
                    notes = [line for line in text.splitlines() if "销售热线" in line and "不一致" in line]
                    self.assertTrue(notes, filename)
                    self.assertFalse(any(re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)", line) for line in notes),
                                     f"{filename} 的冲突示例仍含手机号")

    def test_live_reader_paths_and_retrieval_in_three_packages(self):
        from find_sources import locate
        for suffix, prefix in (("", ""), ("-workbuddy-skill", ""), ("-workbuddy", f"skills/{SKILL}/")):
            with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as package, TemporaryDirectory() as tmp:
                package.extractall(tmp)
                root = Path(tmp) / prefix
                for query, topic, script in (("零跑A10", "售后", "leapmotor_store.py"),
                                             ("长安启源Q05", "配置", "q05_config.py"),
                                             ("海狮05", "权益", "byd_order.py"),
                                             ("大通G50", "配置", "g50_config.py"),
                                             ("海狮06 EV", "选装", "review_byd_config.py"),
                                             ("华境S", "配置", "market_seats.py"),
                                             ("捷途山海L7 PLUS", "配置", "market_seats.py"),
                                             ("江淮X8", "配置", "family_seats.py"),
                                             ("家兴版", "选装", "family_seats.py"),
                                             ("江淮X8 E家", "选装", "family_seats.py"),
                                             ("五菱星光730", "配置", "family_seats.py"),
                                             ("五菱扬光", "配置", "wuling_passenger.py"),
                                             ("宏光增程版", "订单", "wuling_passenger.py"),
                                             ("奇瑞QQ3", "配置", "qq3_config.py"),
                                             ("吉利星愿", "配置", "xingyuan_config.py"),
                                             ("Model Y L", "分期", "modely_offer.py"),
                                             ("特斯拉Model Y L", "权益", "modely_offer.py"),
                                             ("比亚迪宋Ultra DM-i", "选装", "byd_order.py"),
                                             ("宋Ultra", "订单", "byd_order.py"),
                                             ("比亚迪宋 Ultra EV", "配置", "byd_order.py"),
                                             ("宏光 MINI EV", "配置", "wuling_config.py"),
                                             ("五菱星光S", "订单", "wuling_config.py"),
                                             ("极狐贝塔T1", "权益", "arcfox_lease.py"),
                                             ("宋Pro", "权益", "byd_order.py")):
                    hit = locate(root / "references", query, topic, 1)["hits"][0]
                    self.assertIn(script, hit["preview"])
                    self.assertTrue(hit["links"])
                    self.assertEqual((root / "scripts" / script).read_text(encoding="utf-8"),
                                     (ROOT / "scripts" / script).read_text(encoding="utf-8"))

    def test_workbuddy_sales_reader_rejects_incomplete_or_mismatched_month(self):
        row = {"year": 2026, "month": 10, "rank": 1, "series_id": 123, "series_name": "Fixture",
               "brand_name": "Fixture", "retail_sales": 50, "energy_type": 1}
        first_page = {"code": 1, "page": 1, "total": 2, "data": [row]}
        second = dict(row, rank=1, series_id=124)
        second_page = {"code": 1, "page": 2, "total": 2, "data": [second]}
        for suffix, prefix in (
            ("-workbuddy-skill.zip", ""),
            ("-workbuddy.zip", f"skills/{SKILL}/"),
        ):
            with self.subTest(archive=suffix):
                with ZipFile(RELEASE / (SKILL + suffix)) as archive:
                    code = archive.read(prefix + "scripts/sales_rank.py")
                namespace = {"__name__": "sales_rank"}
                exec(compile(code, "sales_rank.py", "exec"), namespace)
                namespace["PAGE_SIZE"] = 1

                def read(*pages):
                    responses = iter(pages)
                    namespace["urlopen"] = lambda url, timeout: BytesIO(json.dumps(next(responses)).encode())
                    return namespace["rankings"](2026, 10)

                self.assertEqual([item["rank"] for item in read(first_page, second_page)["rows"]], [1, 1])
                self.assertEqual(read(dict(first_page, total=0, data=[]))["rows"], [])
                for bad_page in (dict(second_page, data=[]), dict(second_page, data=[row]),
                                 dict(second_page, data=[dict(second, month=9)])):
                    with self.assertRaises(ValueError):
                        read(first_page, bad_page)

    def test_workbuddy_avatr_reader_preserves_model_code_and_trim_values(self):
        data = {
            "carConfigVO": {"carTypeCode": "012", "configName": "AVATR 012"},
            "paramGroupVOList": [{
                "groupName": "Overview",
                "paramVOList": None,
                "childrenGroupVOList": [{
                    "groupName": "Price",
                    "paramVOList": [{"paramId": "price", "paramName": "List price"}],
                    "childrenGroupVOList": None,
                }],
            }],
            "subCarVOList": [
                {"carSubTypeName": "First trim", "paramValueVOMap": {"price": {"paramValueText": "700,000"}}},
                {"carSubTypeName": "Second trim", "paramValueVOMap": {}},
            ],
        }
        payload = {"props": {"pageProps": {"initData": data}}}
        html = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(payload) + '</script>'
        for suffix, prefix in (
            ("-workbuddy-skill.zip", ""),
            ("-workbuddy.zip", f"skills/{SKILL}/"),
        ):
            with self.subTest(archive=suffix):
                with ZipFile(RELEASE / (SKILL + suffix)) as archive:
                    code = archive.read(prefix + "scripts/avatr_config.py")
                namespace = {"__name__": "avatr_config"}
                exec(compile(code, "avatr_config.py", "exec"), namespace)
                read = namespace["read_configuration"]
                result = read(html, "012")
                self.assertEqual(result["model"], "AVATR 012")
                self.assertEqual(result["trims"][0]["fields"], [
                    {"group": "Price", "name": "List price", "value": {"paramValueText": "700,000"}},
                ])
                self.assertEqual(result["trims"][1]["fields"], [])
                with self.assertRaises(ValueError):
                    read(html, "12")

    def test_workbuddy_aion_reader_aligns_groups_and_rejects_wrong_model(self):
        payload = {
            "data": {
                "carName": "i60",
                "tHead": [{"modelName": name} for name in ("EV 1", "EV 2", "REEV")],
                "tBody": [{"type": "Battery", "tdList": [
                    [{"text": "Fast charge"}, {"text": "22", "colspan": "2"}, {"text": "15", "colspan": 1}],
                    [{"text": "Incomplete"}, {"text": "-", "colspan": 1}],
                ]}],
            },
        }
        for suffix, prefix in (
            ("-workbuddy-skill.zip", ""),
            ("-workbuddy.zip", f"skills/{SKILL}/"),
        ):
            with self.subTest(archive=suffix):
                with ZipFile(RELEASE / (SKILL + suffix)) as archive:
                    code = archive.read(prefix + "scripts/aion_config.py")
                namespace = {"__name__": "aion_config"}
                exec(compile(code, "aion_config.py", "exec"), namespace)
                align = namespace["align_configuration"]
                result = align(payload, "i60")["groups"][0]
                self.assertEqual(result["rows"], [{"label": "Fast charge", "values": ["22", "22", "15"]}])
                self.assertEqual(result["unaligned"], [{"label": "Incomplete", "cells": [{"text": "-", "colspan": 1}]}])
                with self.assertRaises(ValueError):
                    align(payload, "N60")

    def test_workbuddy_release_uses_cross_brand_display_names(self):
        with ZipFile(RELEASE / (SKILL + "-workbuddy.zip")) as archive:
            expert = json.loads(archive.read(".codebuddy-plugin/plugin.json"))
            self.assertEqual(expert["displayName"]["zh"], "中国新能源汽车导购专家")
            self.assertEqual(expert["profession"]["zh"], "中国新能源汽车导购专家")
        with ZipFile(RELEASE / (SKILL + "-workbuddy-skill.zip")) as archive:
            entry = archive.read("SKILL.md").decode("utf-8")
            front_matter = entry.split("---", 2)[1]
            self.assertRegex(front_matter, r"(?m)^display_name:\s*[\"']?中国新能源汽车导购专家[\"']?\s*$")

    def test_workbuddy_archives_screen_trims_with_current_evidence(self):
        entry = "scripts/screen_verified_trims.py"
        evidence = {"kind": "current_official_body", "url": "https://example.com", "excerpt": "fixture"}
        payload = {
            "budget": 150_000,
            "seats": 5,
            "trims": [
                {"trim": name, "price": dict(evidence, value=price, excerpt=price_excerpt), "seats": dict(
                    evidence, value=seats, kind=kind,
                    excerpt=seat_excerpt,
                )}
                for name, price, seats, kind, seat_excerpt, price_excerpt in (
                    ("at_limit", 150_000, 5, "current_official_body", "座位数\n(个)\n5", "指导价/万元 15"),
                    ("body_structure", 78_800, 5, "current_official_body", "车身结构 5门5座轿车", "上市指导价 7.88 万"),
                    ("over_limit", 150_001, 5, "current_official_body", "座位数：5", "建议零售价 150,001"),
                    ("four_seats", 90_000, 4, "current_official_body", "车身结构 5门4座", "指导价 90000 元"),
                    ("over_limit_seats_unknown", 179_900, 5, "history", "座位数：5", "建议零售价 179900 元"),
                    ("four_seats_price_unknown", 90_000, 4, "current_official_body", "4门4座", "指导价 9 万起"),
                    ("historical", 90_000, 5, "history", "座位数：5", "指导价 9 万"),
                    ("snippet", 90_000, 5, "search_snippet", "座位数：5", "指导价 9 万"),
                    ("seatbelt", 123_800, 5, "current_official_body", "座椅安全带未系提醒（前2后3）", "零售价 123,800"),
                    ("mismatch", 90_000, 5, "current_official_body", "车身结构 5门4座", "指导价 9 万"),
                    ("wrong_price", 90_000, 5, "current_official_body", "座位数：5", "指导价 9.1 万"),
                    ("price_range", 90_000, 5, "current_official_body", "座位数：5", "指导价 9万–12万"),
                    ("price_columns", 56_800, 5, "current_official_body", "座位数：5", "上市价5.68万5.98万6.38万"),
                    ("baas_quote", 145_000, 5, "current_official_body", "座位数：5", "BaaS租电 官方指导价 145000 元"),
                    ("rental_suffix", 140_000, 5, "current_official_body", "座位数：5", "官方指导价 140000 元（电池租用）"),
                    ("starting_price_over", 151_900, 5, "current_official_body", "座位数：5", "官方订单列价 151,900起"),
                    ("starting_price_equal", 150_000, 5, "current_official_body", "座位数：5", "建议零售价 150,000 元起"),
                    ("starting_price", 90_000, 5, "current_official_body", "座位数：5", "指导价 9 万起"),
                    ("occupants", 90_000, 5, "current_official_body", "乘员数（人）5", "指导价 9 万"),
                    ("occupant_choices", 90_000, 5, "current_official_body", "乘员数（人）5，6", "指导价 9 万"),
                    ("seat_choices", 90_000, 5, "current_official_body", "核定载人数：5／7", "指导价 9 万"),
                    ("seat_columns", 90_000, 5, "current_official_body", "座位数 5\n7", "指导价 9 万"),
                    ("body_choices", 90_000, 5, "current_official_body", "5门5座或7座", "指导价 9 万"),
                    ("slash_prices", 90_000, 5, "current_official_body", "座位数：5", "指导价 9 万／11 万"),
                )
            ],
        }
        payload["trims"] = [bind_columns(row) for row in payload["trims"]]
        for suffix, prefix in (
            ("-workbuddy-skill.zip", ""),
            ("-workbuddy.zip", f"skills/{SKILL}/"),
        ):
            with self.subTest(archive=suffix), TemporaryDirectory() as directory:
                with ZipFile(RELEASE / (SKILL + suffix)) as archive:
                    script = archive.extract(prefix + entry, directory)
                input_path = Path(directory) / "input.json"
                input_path.write_text(json.dumps(payload), encoding="utf-8")
                output = json.loads(subprocess.check_output([sys.executable, script, str(input_path)]))
                self.assertEqual([row["trim"] for row in output["eligible"]], ["at_limit", "body_structure", "occupants"])
                self.assertEqual(output["eligible"][0]["budget_remaining"], 0)
                self.assertEqual([row["price_label"] for row in output["eligible"]], ["指导价", "上市指导价", "指导价"])
                self.assertEqual([row["trim"] for row in output["pending"]], [
                    "historical", "snippet", "seatbelt", "mismatch", "wrong_price", "price_range",
                    "price_columns", "baas_quote", "rental_suffix", "starting_price_equal", "starting_price", "occupant_choices", "seat_choices", "seat_columns", "body_choices", "slash_prices",
                ])
                self.assertEqual([row["trim"] for row in output["excluded"]], ["over_limit", "four_seats",
                                  "over_limit_seats_unknown", "four_seats_price_unknown", "starting_price_over"])
                self.assertEqual(output["excluded"][-1]["minimum_budget_overage"], 1_900)
                self.assertNotIn("budget_remaining", output["excluded"][-1])

    def test_workbuddy_archives_include_required_options_in_budget(self):
        evidence = {"kind": "current_official_body", "url": "https://example.com"}
        option = dict(evidence, value=1500, excerpt="组合选装价1500元")
        trims = [
            {
                "trim": name,
                "price": dict(evidence, value=price, excerpt=f"官方指导价 {price} 元"),
                "seats": dict(evidence, value=5, excerpt="座位数（个）5"),
                "required_options": options,
            }
            for name, price, options in (
                ("305", 59_900, [option]),
                ("405", 69_900, [option]),
                ("verified_free", 70_000, [dict(option, value=0, excerpt="选装价 0 元")]),
                ("unsupported_free", 70_000, [dict(option, value=0, excerpt="疑似免费")]),
                ("unknown_option", 59_900, []),
                ("unverified_option", 59_900, [dict(option, kind="history")]),
            )
        ]
        for suffix, prefix in (
            ("-workbuddy-skill.zip", ""),
            ("-workbuddy.zip", f"skills/{SKILL}/"),
        ):
            with self.subTest(archive=suffix), TemporaryDirectory() as directory:
                with ZipFile(RELEASE / (SKILL + suffix)) as archive:
                    script = archive.extract(prefix + "scripts/screen_verified_trims.py", directory)
                input_path = Path(directory) / "input.json"
                input_path.write_text(
                    json.dumps({"budget": 70_000, "seats": 5, "trims": list(map(bind_columns, trims))}), encoding="utf-8"
                )
                output = json.loads(subprocess.check_output([sys.executable, script, str(input_path)]))
                self.assertEqual(
                    [(row["trim"], row["configured_price"], row["budget_remaining"]) for row in output["eligible"]],
                    [("305", 61_400, 8_600), ("verified_free", 70_000, 0)],
                )
                self.assertEqual(
                    [(row["trim"], row["configured_price"], row["budget_remaining"]) for row in output["excluded"]],
                    [("405", 71_400, -1_400)],
                )
                self.assertEqual([row["trim"] for row in output["pending"]], ["unsupported_free", "unknown_option", "unverified_option"])

                base, comfort, heater = 115_800, 10_000, 1_300
                b10 = dict(
                    trims[0],
                    trim="B10 610",
                    price=dict(evidence, value=base, excerpt=f"官方指导价 {base} 元"),
                    required_options=[
                        dict(evidence, value=comfort, excerpt=f"选装价 {comfort} 元"),
                        dict(evidence, value=heater, excerpt=f"选装价 {heater} 元", kind="history"),
                    ],
                )
                for kind in ("history", "current_official_body"):
                    with self.subTest(heater_evidence=kind):
                        b10["required_options"][1]["kind"] = kind
                        input_path.write_text(
                            json.dumps({"budget": 127_000, "seats": 5, "trims": [bind_columns(b10)]}), encoding="utf-8"
                        )
                        output = json.loads(subprocess.check_output([sys.executable, script, str(input_path)]))
                        if kind == "history":
                            self.assertEqual([t["trim"] for t in output["pending"]], ["B10 610"])
                            self.assertEqual(output["pending"][0]["price_label"], "官方指导价")
                            self.assertNotIn("configured_price", output["pending"][0])
                        else:
                            self.assertEqual(output["excluded"][0]["configured_price"], 127_100)
                            self.assertEqual(output["excluded"][0]["budget_remaining"], -100)

    def test_build_rejects_missing_file_or_section(self):
        target = {"reference.md": "## 分期比较".encode("utf-8")}
        check_reference_links(dict(target, **{"SKILL.md": "[报价](reference.md#分期比较)".encode("utf-8")}))
        for link, failure in (("missing.md", "missing file"), ("reference.md#一键比价", "missing section")):
            with self.subTest(link=link), self.assertRaisesRegex(ValueError, failure):
                check_reference_links(dict(target, **{"SKILL.md": f"[报价]({link})".encode("utf-8")}))


    def test_both_workbuddy_entries_match_the_standard_skill(self):
        with ZipFile(RELEASE / f"{SKILL}.zip") as standard, \
                ZipFile(RELEASE / f"{SKILL}-workbuddy-skill.zip") as standalone, \
                ZipFile(RELEASE / f"{SKILL}-workbuddy.zip") as expert:
            plugin = json.loads(expert.read(".codebuddy-plugin/plugin.json"))
            self.assertEqual(plugin["skills"], [f"./skills/{SKILL}"])
            prefix = f"skills/{SKILL}/"
            self.assertCountEqual(standard.namelist(), standalone.namelist())
            self.assertCountEqual(standard.namelist(), [
                name[len(prefix):] for name in expert.namelist() if name.startswith(prefix)
            ])
            self.assertEqual(expert.read(plugin["avatar"]), standard.read("avatar.png"))
            market = json.loads((ROOT / "workbuddy-market.json").read_text(encoding="utf-8"))
            for name in standard.namelist():
                with self.subTest(name=name):
                    expected = standard.read(name)
                    self.assertEqual(expert.read(prefix + name), expected)
                    if name == "SKILL.md":
                        header, body = expected.split(b"\n---\n", 1)
                        fields = [f"{k}: {json.dumps(v, ensure_ascii=False)}".encode() for k, v in market.items()]
                        expected = b"\n".join([header, *fields, b"---", body])
                    self.assertEqual(standalone.read(name), expected)

    def test_release_checksums_and_complete_reference_payload(self):
        archives = {
            SKILL + ".zip": "",
            SKILL + "-workbuddy-skill.zip": "",
            SKILL + "-workbuddy.zip": f"skills/{SKILL}/",
        }
        checksum_rows = (ARTIFACT_ROOT / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines()
        references = {
            path.relative_to(SOURCE).as_posix(): path.read_bytes()
            for path in (SOURCE / "references").iterdir()
            if path.is_file() and path.suffix in {".md", ".json"}
        }
        self.assertTrue(references)
        for name, prefix in archives.items():
            with self.subTest(package=name):
                path = RELEASE / name
                key = path.relative_to(ARTIFACT_ROOT).as_posix()
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                rows = [row for row in checksum_rows if row.endswith("  " + key)]
                self.assertEqual(rows, [f"{digest}  {key}"])
                report = json.loads(path.with_suffix(".zip.report.json").read_text(encoding="utf-8"))
                self.assertEqual((report["version"], report["zip"], report["sha256"]), (VERSION, name, digest))
                with ZipFile(path) as archive:
                    bundled = [
                        member[len(prefix):] for member in archive.namelist()
                        if member.startswith(prefix + "references/")
                    ]
                    self.assertCountEqual(bundled, references.keys())
                    for relative, expected in references.items():
                        self.assertEqual(archive.read(prefix + relative), expected, relative)

    def test_packaged_buying_tools_run_from_extracted_archives(self):
        for suffix in ("", "-workbuddy-skill", "-workbuddy"):
            with self.subTest(format=suffix), TemporaryDirectory() as directory:
                extracted = Path(directory)
                with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as archive:
                    archive.extractall(extracted)
                skill = extracted / "skills" / SKILL if suffix == "-workbuddy" else extracted
                result = subprocess.run(
                    [sys.executable, "-X", "utf8", str(skill / "scripts/catalog_budget.py"),
                     "70000", "--reserve", "4000", "--tax", "half_2026_2027",
                     "--invoice-date", "2026-11-25"],
                    cwd=extracted, capture_output=True, encoding="utf-8", check=True,
                )
                self.assertIn("合计 ￥66,550.44", result.stdout)
                self.assertIn("有配置预览，订购待核", result.stdout)
                exact_seats = subprocess.run(
                    [sys.executable, "-X", "utf8", str(skill / "scripts/catalog_budget.py"),
                     "250000", "--exact-seats", "6", "--powertrain", "增程"],
                    cwd=extracted, capture_output=True, encoding="utf-8", check=True,
                )
                self.assertIn("座位筛选：仅 6 座", exact_seats.stdout)
                confirmed, marker, pending = exact_seats.stdout.partition("预算内但座位待核")
                self.assertTrue(marker)
                confirmed_models = [line.split("\t")[0] for line in confirmed.splitlines() if "\t" in line]
                self.assertEqual(confirmed_models, ["C16", "C16", "D19", "D19"])
                self.assertNotIn("七座", confirmed)
                c01_316 = next(line for line in pending.splitlines()
                               if line.startswith("C01\t增程 316尊享版\t"))
                self.assertIn("车价 ￥155,800", c01_316)
                self.assertIn("有配置预览，订购待核、座位待核", c01_316)
                budget_command = [sys.executable, "-X", "utf8", str(skill / "scripts/catalog_budget.py")]
                for historical, expected in (
                    (False, ["2027 款 560 Pro"]),
                    (True, ["515Plus", "515Pro"]),
                ):
                    with self.subTest(historical_lafa5=historical):
                        flags = ["--historical-lafa5"] if historical else ["--exact-seats", "5"]
                        lafa_budget = subprocess.run(
                            [*budget_command, "110000", *flags],
                            cwd=extracted, capture_output=True, encoding="utf-8", check=True,
                        ).stdout
                        rows = [line.split("\t") for line in lafa_budget.splitlines() if line.startswith("Lafa5\t")]
                        self.assertEqual([row[1] for row in rows], expected)
                        if not historical:
                            self.assertIn("2027 款 560 Pro\t车价 ￥105,800", lafa_budget)
                            self.assertIn("通过指导价初筛", rows[0])
                            self.assertNotIn("座位待核", rows[0])
                        else:
                            self.assertTrue(all("ev-lafa5.md" in row[-1] for row in rows))
                            self.assertTrue(all("carTypeId=18" not in row[-1] for row in rows))
                launch_budget = subprocess.run(
                    [*budget_command, "110000", "--lafa5-order-date", "2026-11-28"],
                    cwd=extracted, capture_output=True, encoding="utf-8", check=True,
                ).stdout
                self.assertIn("2027 款 640 Pro\t车价 ￥108,800", launch_budget)
                self.assertIn("优惠资格及实际订单待核", launch_budget)
                quoted = subprocess.run(
                    [sys.executable, "-X", "utf8", str(skill / "scripts/catalog_budget.py"),
                     "125000", "--invoice-price", "121100", "--reserve", "4000",
                     "--tax", "half_2026_2027", "--invoice-date", "2026-11-25"],
                    cwd=extracted, capture_output=True, encoding="utf-8", check=True,
                )
                self.assertIn("合计 ￥130,458.41", quoted.stdout)
                self.assertIn("超出 ￥5,458.41", quoted.stdout)
                for tax, expected in (("half_2026_2027", "2,650.44"), ("full", "5,300.88")):
                    stock_tax = subprocess.run(
                        [*budget_command, "70000", "--invoice-price", "59900", "--tax", tax,
                         "--invoice-date", "2026-11-28"],
                        cwd=extracted, capture_output=True, encoding="utf-8", check=True,
                    ).stdout
                    self.assertIn(f"购置税 ￥{expected}", stock_tax)
                for tax, expected in (("half_2026_2027", "139,813"), ("full", "134,130")):
                    cap = subprocess.run(
                        [sys.executable, "-X", "utf8", str(skill / "scripts/catalog_budget.py"),
                         "150000", "--invoice-ceiling", "--reserve", "4000",
                         "--tax", tax, "--invoice-date", "2026-11-25"],
                        cwd=extracted, capture_output=True, encoding="utf-8", check=True,
                    )
                    self.assertIn(f"最高含税开票价（整元） ￥{expected}", cap.stdout)
                quotes = subprocess.run(
                    [sys.executable, "-X", "utf8", str(skill / "scripts/quote_compare.py"),
                     str(skill / "references/quote-comparison-example.json")],
                    cwd=extracted, capture_output=True, encoding="utf-8", check=True,
                )
                self.assertIn("分期减现金（已知） ￥5,000.00", quotes.stdout)
                self.assertIn("分期减现金（已知项目） ￥-1,000.00", quotes.stdout)
                self.assertIn("现金已核净支出较低", quotes.stdout)
                timing_quote = extracted / "delivery-timing-test.json"
                timing_quote.write_text(json.dumps({
                    "same_configuration": True,
                    "cash": {"lines": [{"bucket": "today", "role": "purchase", "amount": 100000}], "unquoted": []},
                    "credit": {"repayment_timing": "monthly", "term_months": 24, "balloon": 0, "lines": [
                        {"bucket": "delivery_timing_unknown", "role": "down_payment", "amount": 52000},
                        {"bucket": "delivery_timing_unknown", "amount": 2000},
                        {"bucket": "future", "amount": 2000, "count": 24, "loan_repayment": True},
                    ], "unquoted": []},
                    "loan_rate_estimate": {"net_proceeds": 46000, "monthly_payments": [2000] * 24},
                }), encoding="utf-8")
                timing = subprocess.run(
                    [sys.executable, "-X", "utf8", str(skill / "scripts/quote_compare.py"), str(timing_quote)],
                    cwd=extracted, capture_output=True, encoding="utf-8", check=True,
                )
                self.assertIn("与提车日的先后待核 ￥54,000.00", timing.stdout)
                self.assertIn("总支出 ￥102,000.00", timing.stdout)
                self.assertIn("复利年化：4.20%", timing.stdout)

    def test_packaged_installment_check_separates_count_and_amount(self):
        for suffix in ("", "-workbuddy-skill", "-workbuddy"):
            with self.subTest(format=suffix), TemporaryDirectory() as directory:
                root = Path(directory)
                with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as archive:
                    archive.extractall(root)
                script, = root.rglob("quote_compare.py")
                result = subprocess.check_output(
                    [sys.executable, "-X", "utf8", str(script), "--check-installments",
                     "17", "15", "39100.47", "39000"], cwd=root, encoding="utf-8")
                first = subprocess.check_output(
                    [sys.executable, "-X", "utf8", str(script), "--check-installments",
                     "?", "17", "39000", "39000"], cwd=root, encoding="utf-8")
                self.assertIn("合同期数待核", first)
                second = subprocess.check_output(
                    [sys.executable, "-X", "utf8", str(script), "--compare-payments",
                     "18*1500", "17*1480,1*1840"], cwd=root, encoding="utf-8")
                amounts = subprocess.check_output(
                    [sys.executable, "-X", "utf8", str(script), "--listed-cost",
                     "14200", "8*2400", "0", "37000"], cwd=root, encoding="utf-8")
                for expected in ("19,200", "33,400", "3,600", "两项均少付", "提车少付22,800.00元"):
                    self.assertIn(expected, amounts)
                self.assertIn("表二多340.00元", second)
                self.assertIn("表二少20.00元", second)
                self.assertIn("少列2期", result)
                self.assertIn("高于净放款100.47元", result)
                self.assertIn("全期支出和付款优劣待核", result)
                self.assertNotIn("打平", result)

    def test_packaged_catalog_keeps_current_and_historical_lafa5_separate(self):
        for suffix in ("", "-workbuddy-skill", "-workbuddy"):
            with self.subTest(format=suffix), TemporaryDirectory() as directory:
                root = Path(directory)
                with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as archive:
                    archive.extractall(root)
                script = next(root.rglob("catalog_budget.py"))
                for options, count, lafa_count, pending in (
                    ((), 63, 5, 8),
                    (("--historical-lafa5",), 65, 7, 15),
                ):
                    with self.subTest(options=options):
                        output = subprocess.check_output(
                            [sys.executable, "-X", "utf8", str(script), "400000", *options],
                            encoding="utf-8",
                        )
                        rows = [line for line in output.splitlines() if "\t车价 " in line]
                        lafa = [line for line in rows if line.startswith("Lafa5\t")]
                        self.assertEqual(len(rows), count)
                        self.assertEqual(len(lafa), lafa_count)
                        self.assertEqual(any("630 Ultra" in line for line in lafa), not options)
                        self.assertEqual(sum("订购待核" in line for line in rows), pending)

    def test_lafa5_published_landing_table_matches_packaged_calculator(self):
        for suffix in ("", "-workbuddy-skill", "-workbuddy"):
            with self.subTest(format=suffix), TemporaryDirectory() as directory:
                root = Path(directory)
                with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as archive:
                    archive.extractall(root)
                skill = root / "skills" / SKILL if suffix == "-workbuddy" else root
                evidence = (skill / "references/order-lafa5.md").read_text(encoding="utf-8")
                _, _, tables = evidence.partition("### 四款 Pro／Max 实测组合对照")
                options, _, landing = tables.partition("### 12.5 万元落地")
                landing = landing.partition("### 630 Ultra")[0]
                trims = ("560 Pro", "560 Max", "640 Pro", "640 Max")
                command = [sys.executable, "-X", "utf8", str(skill / "scripts/catalog_budget.py"),
                           "125000", "--reserve", "4000", "--invoice-date", "2026-11-27"]
                for trim in trims:
                    with self.subTest(trim=trim):
                        option_row, = [row for row in options.splitlines() if row.startswith(f"| {trim} |")]
                        landing_row, = [row for row in landing.splitlines() if row.startswith(f"| {trim} |")]
                        price = option_row.strip("|").split("|")[-1].strip().replace(",", "")
                        _, tax, total, difference = (cell.strip() for cell in landing_row.strip("|").split("|"))
                        direction, amount = difference.split()
                        output = subprocess.check_output(
                            [*command, "--tax", "half_2026_2027", "--invoice-price", price],
                            cwd=root, encoding="utf-8",
                        )
                        self.assertIn(f"购置税 ￥{tax}", output)
                        self.assertIn(f"合计 ￥{total}", output)
                        label = {"余": "剩余", "超": "超出"}[direction]
                        self.assertIn(f"{label} ￥{amount}", output)
                output = subprocess.check_output(
                    [*command, "--tax", "full", "--invoice-price", "114100"], cwd=root, encoding="utf-8",
                )
                self.assertIn("合计 ￥128,197.35", output)
                self.assertIn("超出 ￥3,197.35", output)
                self.assertIn("落地约 128,197.35 元，超 3,197.35 元", landing)

    def test_packaged_trade_in_quote_keeps_gross_and_conditional_net_separate(self):
        trade_income = [
            {"bucket": "pending_trade_in", "amount": 20000},
            {"bucket": "pending_rebate", "amount": 8000},
        ]
        scenario = {
            "same_configuration": True,
            "cash": {"lines": [{"bucket": "today", "role": "purchase", "amount": 100000}, *trade_income],
                     "unquoted": []},
            "credit": {"repayment_timing": "monthly", "term_months": 20, "balloon": 0, "lines": [
                {"bucket": "today", "role": "down_payment", "amount": 50000},
                {"bucket": "future", "amount": 2500, "count": 20, "loan_repayment": True},
                *trade_income,
            ], "unquoted": []},
            "loan_rate_estimate": {"net_proceeds": 50000, "monthly_payments": [2500] * 20},
        }
        for suffix in ("", "-workbuddy-skill", "-workbuddy"):
            with self.subTest(format=suffix), TemporaryDirectory() as directory:
                extracted = Path(directory)
                with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as archive:
                    archive.extractall(extracted)
                skill = extracted / "skills" / SKILL if suffix == "-workbuddy" else extracted
                fixture = extracted / "trade-in-test.json"
                fixture.write_text(json.dumps(scenario), encoding="utf-8")
                result = subprocess.run(
                    [sys.executable, "-X", "utf8", str(skill / "scripts/quote_compare.py"), str(fixture)],
                    cwd=extracted, capture_output=True, encoding="utf-8", check=True,
                )
                _, _, credit = result.stdout.partition("\n分期\n")
                self.assertIn("提车当天 ￥50,000.00", credit)
                self.assertIn("提车后 ￥50,000.00", credit)
                self.assertIn("总支出 ￥100,000.00", credit)
                self.assertIn("待到补贴 ￥8,000.00", credit)
                self.assertIn("待到旧车卖价 ￥20,000.00", credit)
                self.assertIn("仅假设待到账补贴与旧车卖价全到账 ￥72,000.00", credit)
                self.assertIn("复利年化：0.00%", credit)
                self.assertIn("分期减现金（已知项目） ￥0.00", credit)

    def test_packaged_a10_quotation_counts_fee_on_zero_interest_offer(self):
        scenario = {
            "same_configuration": True,
            "cash": {"lines": [{"bucket": "today", "role": "purchase", "amount": 75800}], "unquoted": []},
            "credit": {"repayment_timing": "monthly", "term_months": 20,
                       "net_proceeds": 39400, "balloon": 0, "lines": [
                {"bucket": "today", "role": "down_payment", "amount": 30800},
                {"bucket": "today", "amount": 5000},
                {"bucket": "today", "amount": 600},
                {"bucket": "future", "amount": 2000, "count": 20, "loan_repayment": True},
            ], "unquoted": []},
        }
        for suffix in ("", "-workbuddy-skill", "-workbuddy"):
            with self.subTest(format=suffix), TemporaryDirectory() as directory:
                root = Path(directory)
                with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as archive:
                    archive.extractall(root)
                script = next(root.rglob("quote_compare.py"))
                quote = root / "quote.json"
                quote.write_text(json.dumps(scenario), encoding="utf-8")
                result = subprocess.check_output(
                    [sys.executable, "-X", "utf8", str(script), str(quote)], encoding="utf-8",
                )
                cash, _, credit = result.partition("\n分期\n")
                self.assertIn("总支出 ￥75,800.00", cash)
                self.assertIn("提车当天 ￥36,400.00", credit)
                self.assertIn("提车后 ￥40,000.00", credit)
                self.assertIn("总支出 ￥76,400.00", credit)
                self.assertIn("分期减现金（已知） ￥600.00", credit)

    def test_packaged_lafa5_dual_options_deposit_and_financing_fee(self):
        common = [
            {"bucket": "paid_before", "amount": 5000},
            {"bucket": "today", "amount": 6000},
        ]
        scenario = {
            "same_configuration": True,
            "cash": {"lines": [*common, {"bucket": "today", "role": "purchase", "amount": 109100}], "unquoted": []},
            "credit": {"repayment_timing": "monthly", "term_months": 24,
                       "net_proceeds": 78800, "balloon": 0, "lines": [
                *common,
                {"bucket": "today", "role": "down_payment", "amount": 29100},
                {"bucket": "today", "amount": 1200},
                {"bucket": "future", "amount": 3333.33, "count": 23, "loan_repayment": True},
                {"bucket": "future", "amount": 3333.41, "loan_repayment": True},
            ], "unquoted": []},
        }
        for suffix in ("", "-workbuddy-skill", "-workbuddy"):
            with self.subTest(format=suffix), TemporaryDirectory() as directory:
                root = Path(directory)
                with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as archive:
                    archive.extractall(root)
                script = next(root.rglob("quote_compare.py"))
                quote = root / "quote.json"
                quote.write_text(json.dumps(scenario), encoding="utf-8")
                result = subprocess.check_output(
                    [sys.executable, "-X", "utf8", str(script), str(quote)], encoding="utf-8",
                )
                cash, _, credit = result.partition("\n分期\n")
                self.assertIn("提车当天 ￥115,100.00", cash)
                self.assertIn("总支出 ￥120,100.00", cash)
                self.assertIn("提车当天 ￥36,300.00", credit)
                self.assertIn("提车后 ￥80,000.00", credit)
                self.assertIn("总支出 ￥121,300.00", credit)
                self.assertIn("分期减现金（已知） ￥1,200.00", credit)

    def test_packaged_lafa5_zero_interest_and_unquoted_option(self):
        for suffix in ("", "-workbuddy-skill", "-workbuddy"):
            with self.subTest(format=suffix), TemporaryDirectory() as directory:
                root = Path(directory)
                with ZipFile(RELEASE / f"{SKILL}{suffix}.zip") as archive:
                    archive.extractall(root)
                skill = root / "skills" / SKILL if suffix == "-workbuddy" else root
                quote = root / "lafa5-640-pro.json"
                scenario = {
                    "same_configuration": True,
                    "cash": {"lines": [{"bucket": "today", "role": "purchase", "amount": 108800}], "unquoted": []},
                    "credit": {"repayment_timing": "monthly", "term_months": 24, "balloon": 0, "lines": [
                        {"bucket": "today", "role": "down_payment", "amount": 28800},
                        {"bucket": "future", "amount": "3333.33", "count": 23, "loan_repayment": True},
                        {"bucket": "future", "amount": "3333.41", "loan_repayment": True},
                    ], "unquoted": []},
                    "loan_rate_estimate": {
                        "net_proceeds": 80000,
                        "monthly_payments": ["3333.33"] * 23 + ["3333.41"],
                    },
                }
                command = [sys.executable, "-X", "utf8", str(skill / "scripts/quote_compare.py"), str(quote)]
                quote.write_text(json.dumps(scenario), encoding="utf-8")
                output = subprocess.check_output(command, cwd=root, encoding="utf-8")
                self.assertIn("提车当天 ￥28,800.00", output)
                self.assertIn("提车后 ￥80,000.00", output)
                self.assertIn("已核净支出相同", output)
                self.assertIn("复利年化：0.00%", output)
                self.assertNotIn("最终融资成本待核", output)

                term = scenario["credit"].pop("term_months")
                quote.write_text(json.dumps(scenario), encoding="utf-8")
                output = subprocess.check_output(command, cwd=root, encoding="utf-8")
                self.assertIn("合同期数待核", output)
                self.assertIn("总支出（已知小计） ￥108,800.00", output)
                self.assertIn("复利年化：0.00%", output)
                self.assertIn("最终融资成本待核", output)
                self.assertNotIn("已核净支出相同", output)
                scenario["credit"]["term_months"] = term

                scenario["cash"]["lines"][0]["amount"] = 109800
                scenario["same_configuration"] = False
                quote.write_text(json.dumps(scenario), encoding="utf-8")
                output = subprocess.check_output(command, cwd=root, encoding="utf-8")
                self.assertIn("配置不同或尚未确认一致", output)
                self.assertNotIn("已核净支出相同", output)
                self.assertIn("￥-1,000.00", output)
                self.assertNotIn("才打平", output)
                del scenario["same_configuration"]
                scenario["cash"]["lines"][0]["amount"] = 108800
                quote.write_text(json.dumps(scenario), encoding="utf-8")
                output = subprocess.check_output(command, cwd=root, encoding="utf-8")
                self.assertIn("配置不同或尚未确认一致", output)
                self.assertNotIn("已核净支出相同", output)
                self.assertNotIn("贷款还款表合计", output)

                scenario["same_configuration"] = True
                payments = scenario["loan_rate_estimate"]["monthly_payments"]
                payments.reverse()
                quote.write_text(json.dumps(scenario), encoding="utf-8")
                output = subprocess.check_output(command, cwd=root, encoding="utf-8")
                self.assertIn("第1笔还款金额与报价不一致", output)
                self.assertIn("最终融资成本待核", output)
                self.assertNotIn("已核净支出相同", output)
                payments.reverse()
                scenario["credit"]["unquoted"] = ["舒适套装实际增价"]
                quote.write_text(json.dumps(scenario, ensure_ascii=False), encoding="utf-8")
                output = subprocess.check_output(command, cwd=root, encoding="utf-8")
                self.assertIn("待报价 舒适套装实际增价", output)
                self.assertIn("最终融资成本须核对", output)
                annual_line = next(line for line in output.splitlines() if "复利年化" in line)
                self.assertIn("最终融资成本待核", annual_line)

                self.assertIn("存在待报价金额，仅比较已知小计", output)
                scenario["credit"]["unquoted"] = []
                scenario["credit"]["lines"][1]["count"] = 22
                quote.write_text(json.dumps(scenario), encoding="utf-8")
                output = subprocess.check_output(command, cwd=root, encoding="utf-8")
                annual_line = next(line for line in output.splitlines() if "复利年化" in line)
                self.assertIn("最终融资成本待核", annual_line)
                self.assertIn("分期报价的已标记贷款还款 ￥76,666.67", output)
                self.assertIn("报价已列金额比还款表少 ￥3,333.33", output)

                scenario["credit"]["lines"][1]["count"] = 24
                quote.write_text(json.dumps(scenario), encoding="utf-8")
                output = subprocess.check_output(command, cwd=root, encoding="utf-8")
                self.assertIn("报价已列金额比还款表多 ￥3,333.33", output)
                self.assertIn("贷款还款与报价不一致，仅比较已知小计", output)
                self.assertNotIn("分期已核净支出较低", output)

                scenario["credit"]["lines"][1]["count"] = 22
                for line in scenario["credit"]["lines"][1:]:
                    del line["loan_repayment"]
                scenario["cash"]["lines"].append({"bucket": "pending_rebate", "amount": 4000})
                quote.write_text(json.dumps(scenario), encoding="utf-8")
                output = subprocess.check_output(command, cwd=root, encoding="utf-8")
                self.assertIn("分期报价的提车后已列款项 ￥76,666.67", output)
                self.assertIn("贷款还款与报价不一致，仅比较已知小计", output)
                self.assertNotIn("分期已核净支出较低", output)
                self.assertIn("两方案的待到账补贴均全额到账时，分期减现金（已知项目） ￥666.67", output)
                self.assertNotIn("才打平", output)
                self.assertNotIn("才能追平", output)

    def test_release_formats_ship_reachable_purchase_evidence(self):
        names = (SKILL, SKILL + "-workbuddy-skill", SKILL + "-workbuddy")
        evidence = {
            "t03-c01-buying.md": ("59,900", "69,900", "148,800", "145,800",
                                  "T03-polymerization.html", "C01-aggregation.html",
                                  "比 T03 310 多 4,000 元", "曾提示暂不提供",
                                  "316 尊享超 5,800 元"),
            "order-lafa5.md": ("PTC 被清除", "曜晶黑（价格已包含）和 PTC 1,300 元", "页面清除了两项选装", "低风阻轮毂、驭风紫、舒适套装 4,000 元和 PTC 1,300 元", "560 公里 | 60.8 kWh | 无 | 约 21 分钟", "630 公里 | 69.7 kWh | 有 | 约 16 分钟", "560、640 的 Pro 和 Max 差在哪", "五款均列 50 英寸 AR-HUD", "560 Pro | 102,800 | 106,800 | 108,100", "560 Max | 112,800 | 116,800 | 118,100", "640 Max | 118,800 | 122,800 | 124,100", "130,100 元", "133,100 元", "撞色安全带", "114,100 元", "123,100 元", "两项均显示已添加", "630 Ultra | 131,800 | 128,800", "640 Pro | 111,800 | 108,800", "排除 Ultra", "102,800", "carCode=Lafa5&", "carCode=Lafa5_Ultra&",
                              "锁单当天再付 4,901 元", "实际定金总额应读新款正式订单"),
            "official-offer-terms.md": ("1,791.67 元", "A10-subscribe-rules.html",
                                        "礼包通过交付后下发的商城兑换券领取", "交付后 180 天内仍未注册",
                                        "先付定金后贷款没批", "leapmotor.cn/user-agreement.html",
                                        "设备券不含安装", "超长部分是 12 米",
                                        "施工自付为 1,000＋12×50＋300＝**1,900 元**",
                                        "自付为 12×50＋300＝**900 元**"),
            "november-configurator-offers.md": ("B01 590 悦享版 | 103,800 | 4,000 | 1,300 | 109,100 | 标注 2026-11-30 24:00 前定购",
                                               "B10 540 悦享版 | 109,800 | 10,000 | 1,300 | 121,100 | 本次未显示截止",
                                               "590 激光雷达版 | 113,800 | 4,000 | 1,300 | 119,100",
                                               "670 激光雷达版 | 119,800 | 4,000 | 1,300 | 125,100",
                                               "540 激光雷达版 | 119,800 | 10,000 | 1,300 | 131,100",
                                               "610 激光雷达版 | 125,800 | 10,000 | 1,300 | 137,100",
                                               "590 舒享从 95,800 元到 97,100 元", "540 舒享从 99,800 元到 101,100 元",
                                               "B01 670 悦享 | 109,800 | 4,000 | 1,300 | 115,100 | 11 月 30 日 24:00 前定购",
                                               "B10 610 悦享 | 115,800 | 10,000 | 1,300 | 127,100 | 本次未显示",
                                               "121,100", "当前应付金额待报价",
                                                "B10 540 悦享版样本没有显示下定截止", "111,100 元条件算例", "才可试算为 156,850 元"),
            "trade-in.md": (
                "新车登记日期超出该批材料窗口", "购置税减半仍按新车发票日期",
                "上海开票后才能摇号吗", "9,688 元", "广州购新补贴和置换怎么选",
                "不可同车叠加", "5,584 元", "福州先买车后卖旧车行吗",
            ),
            "charging-and-range.md": (
                "lp_charge_instruction.pdf", "2019-10-31", "工程", "自付 **920 元**",
                "设备不含安装", "济南充电桩报装服务指南",
            ),
            "purchase-cost.md": (
                "| 原应纳税额（元） | 减税额（元） | 估算购置税（元） | 是否触及减税上限 |",
                "| 12.58 | 111327.43 | 11132.74 | 5566.37 | 5566.37 | 否（估算税额＝原税×50%） |",
                "第二十六批第三部分第 1258 项", "FZ7000BEV09", "第二十七至第三十七批",
                "FZ7000BEVC01R、FZ7000BEVC01S", "FZ6450BEVB10P", "5,300.88 元", "电子减免税标识",
                "2027 年之前已经购买的车也适用新规", "纯电动乘用车仍不征车船税", "150 元",
                "仅凭 C11 增程的零售名称，2026 年免税资格待核", "20251013090258979.shtml",
                "本节车船税资料核对日为 2026-11-28", "当年应缴与已代收金额",
            ),
            "quote-comparison.md": ("报价仅列 76,666.67 元", "暂缓判断全款或分期哪个更省", "157,200 元", "148,000 元", "2.38%",
                                    "最后一期实付替换原先估算的当期月供",
                                    "2026 年 8 月 1 日", "综合融资成本明示表", "docId=1251645"),
            "recalls.md": ("104,800 元", "122,800 元", "120,500 元"),
        }
        order_evidence = {
            "order-c10.md": ("136,350", "130,350", "20 英寸运动轮毂", "18 英寸低风阻轮毂",
                             "10 点按摩", "基础座椅配置按未选套装"),
            "order-c16.md": ("158,350", "153,350", "carCode=2027C16"),
            "order-d19.md": ("248,300", "259,300", "carCode=D19V4", "14,000 元选装基金的例外", "10,500 元优惠"),
            "order-d19-seven-seats.md": ("243,300 元 | 249,300 元", "253,300 元 | 259,300 元",
                                         "七座两套的选装原价及各自减让也待核"),
            "order-d99.md": ("299,800", "2026-11-30 24:00", "芯片显示“价格已包含”", "299,800 元已含双芯片，芯片额外加价为 0 元",
                             "carCode=2026D99", "57,379 元综合权益", "255,800 元",
                             "21.4 英寸 3K 电动娱乐屏", "11.4 L 冷暖冰箱", "10,000 元卡片标价未再计入"),
        }
        for name in names:
            with self.subTest(package=name), ZipFile(
                RELEASE / (name + ".zip")
            ) as archive:
                self.assertIsNone(archive.testzip())
                members = set(archive.namelist())
                prefix = f"skills/{SKILL}/" if name == names[-1] else ""
                entry = archive.read(prefix + "SKILL.md").decode("utf-8")
                self.assertIn(f'version: "{VERSION}"', entry)
                if name == names[-1]:
                    prompt = archive.read(f"agents/{name}.md").decode("utf-8")
                    self.assertIn("压缩到约 160 至 240 字", prompt)
                    self.assertIn("逐项核对等号两边", prompt)
                self.assertIn("直接链接对应版型的官方配置器", entry)
                self.assertIn("目标为 160 至 240 字", entry)
                self.assertIn("链接只计显示文字", entry)
                self.assertIn("保留车型代码和查询参数", entry)
                self.assertIn(
                    "[当期分期核对步骤](references/buying-evidence.md#查当期分期先拿到同一笔订单的两份资料)",
                    entry,
                )
                buying = archive.read(prefix + "references/buying-evidence.md").decode("utf-8")
                steps = buying.split("## 查当期分期，先拿到同一笔订单的两份资料", 1)[1]
                for phrase in ("零跑官方 App", "官方门店入口", "具名贷款机构",
                               "综合融资成本明示表", "逐期还款表", "厂家新单还是指定现车"):
                    self.assertIn(phrase, steps)
                for filename, phrases in evidence.items():
                    relative = f"references/{filename}"
                    if filename == "order-lafa5.md":
                        self.assertIn(f"]({relative}#560640-的-pro-和-max-差在哪)", entry)
                    else:
                        self.assertIn(f"]({relative})", entry)
                    data = archive.read(prefix + relative)
                    self.assertEqual(data, (SOURCE / relative).read_bytes())
                    for phrase in phrases:
                        self.assertIn(phrase, data.decode("utf-8"))
                index_file = "references/official-order-matrix.md"
                self.assertIn(f"]({index_file})", entry)
                order_index = archive.read(prefix + index_file).decode("utf-8")
                for filename, phrases in order_evidence.items():
                    self.assertIn(f"]({filename})", order_index)
                    relative = f"references/{filename}"
                    data = archive.read(prefix + relative)
                    self.assertEqual(data, (SOURCE / relative).read_bytes())
                    for phrase in phrases:
                        self.assertIn(phrase, data.decode("utf-8"))
                links_by_member = check_reference_links({
                    member: archive.read(member) for member in members
                    if member.startswith(prefix)
                })
                reachable = set()
                pending = [prefix + "SKILL.md"]
                while pending:
                    member = pending.pop()
                    if member in reachable:
                        continue
                    reachable.add(member)
                    pending.extend(links_by_member.get(member, ()))
                for filename in (
                    "buying-evidence.md", "recalls.md", "trade-in.md", "quote-comparison.md",
                    "catalog-budget-examples.md", "order-lafa5.md", "options-a10.md"
                ):
                    self.assertIn(prefix + "references/" + filename, reachable)
                if prefix:
                    config = json.loads(archive.read(".codebuddy-plugin/plugin.json"))
                    self.assertEqual(config["version"], VERSION)
                    self.assertEqual(config["skills"], ["./" + prefix.rstrip("/")])
                    agent = archive.read(config["agents"][0].removeprefix("./")).decode()
                    self.assertIn("在正文用 Markdown 超链接提供官方配置器和对应活动细则", agent)
