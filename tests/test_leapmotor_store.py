"""Only synthetic public card markup. No calls to a live directory."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import leapmotor_store as reader


CITY, NAME = "样城", "样城体验中心示例店"


def row(label, text):
    return f'<div class="rate-item"><span class="item-left">{label}：</span> <span>{text}</span></div>'


def card(name=NAME, labels="体验中心", service=False):
    return ('<div class="b-address-item"><div class="title"><div class="store">'
            f'<div>{name}</div></div></div>'
            + row("门店类型", labels) + row("营业时间", "全天")
            + row("门店地址", "示例省样城市不要复制街") + row("销售热线", "000-0000")
            + (row("服务热线", "000-1111") if service else "")
            + '<div class="list-bottom"><a>预约试驾</a></div></div>')


def page(body, city=CITY):
    return ('<title>零跑汽车</title><div class="b-address-list">'
            f'<div class="choosePrivice">{city}市<div class="icon-down"></div></div>'
            f'<div class="b-address-box getscroll"><div>{body}</div></div></div>')


def check(html):
    with patch.object(reader, "browser", return_value="test"), patch.object(reader, "render", return_value=html):
        return reader.check_store(CITY, NAME)


class StoreTests(unittest.TestCase):
    def test_neighboring_service_card_and_test_drive_are_not_service_proof(self):
        other = card(NAME + "分店", "服务中心 | 交付中心", True)
        for html in [page(other + card()), page(card() + other)]:
            data = check(html)
            self.assertTrue(reader.valid_report(data))
            self.assertEqual(data["labels"], ["体验中心"])
            self.assertTrue(data["sales_contact_listed"])
            self.assertFalse(data["service_contact_listed"])
            self.assertEqual(data["service_status"], "unverified")
            self.assertEqual(data["appointment_status"], "unverified")
            self.assertEqual((data["store"], data["city"]), (NAME, CITY))
            self.assertNotIn("不要复制", json.dumps(data, ensure_ascii=False))
            self.assertNotIn("000-", json.dumps(data))

    def test_service_label_and_hotline_do_not_verify_model_eligibility(self):
        data = check(page(card(labels="体验中心 | 服务中心 | 交付中心", service=True)))
        self.assertTrue(reader.valid_report(data))
        self.assertEqual(data["labels"], ["体验中心", "服务中心", "交付中心"])
        self.assertTrue(data["service_contact_listed"])
        self.assertEqual(data["service_status"], "unverified")
        self.assertEqual(data["appointment_status"], "unverified")

    def test_city_name_card_boundaries_and_missing_fields_are_required(self):
        source = card()
        for html in [
            "", page(""), page(source, "别城"), page(card(NAME + "分店")),
            page(source + source), page(source + source.replace("门店地址", "其他字段")),
            page(source.replace("样城市", "别城市")), page(source.replace("门店地址", "所在区域")),
            page(source.replace("门店类型", "门店介绍")), page(source.replace("营业时间", "待核")),
            page(source.replace("000-0000", "")), page(source.replace("销售热线", "其他字段")),
            page(source.replace('class="b-address-item"', 'hidden class="b-address-item"')),
            page(source).replace(
                '<div class="list-bottom">', row("门店类型", "服务中心") + '<div class="list-bottom">'),
            page(card(labels="未知标签")), page(card(labels="体验中心 | 体验中心")),
            page(source).replace("零跑汽车", "非厂家"), page(source).replace("choosePrivice", "menu"),
            page(source).replace("b-address-box", "other"), page(source)[:-12],
        ]:
            with self.subTest(index=len(html)):
                data = check(html)
                self.assertEqual(data["status"], "unverified")
                self.assertFalse(reader.valid_report(data))
                self.assertFalse(data["labels"])
                self.assertNotIn("000-", json.dumps(data))

    def test_full_visible_branch_name_and_duplicate_check_include_inline_markup(self):
        other = card(NAME + "<span>二分店</span>", service=True)
        wrapped = card("<span>" + NAME + "</span>")
        self.assertFalse(reader.valid_report(check(page(other))))
        self.assertFalse(reader.valid_report(check(page(card() + wrapped))))
        self.assertTrue(reader.valid_report(check(page(wrapped))))
        self.assertFalse(check(page(other + card()))["service_contact_listed"])

    def test_hidden_ancestors_and_separate_city_and_card_lists_cannot_supply_evidence(self):
        split = page(card()).replace('<div class="b-address-box',
                                     '</div><div class="b-address-list"><div class="b-address-box')
        for html in [split, page("<section hidden>" + card() + "</section>"),
                     page('<article aria-hidden="true">' + card() + '</article>'),
                     page('<aside style="display: none">' + card() + '</aside>')]:
            with self.subTest(index=len(html)):
                self.assertFalse(reader.valid_report(check(html)))
        visible = check(page(card() + "<article hidden>" + card(service=True) + "</article>"))
        self.assertTrue(reader.valid_report(visible))
        self.assertFalse(visible["service_contact_listed"])

    def test_contact_row_joins_visible_parts_without_publishing_values(self):
        source = card(service=True).replace("服务热线：", "<span>服务</span>热线：")
        source = source.replace("000-1111", "000-<strong>1111</strong>")
        data = check(page(source))
        self.assertTrue(reader.valid_report(data))
        self.assertTrue(data["service_contact_listed"])
        self.assertNotIn("1111", json.dumps(data))
        self.assertNotIn("000-", json.dumps(data))
        self.assertFalse(reader.valid_report(check(page(card().replace("000-0000", "暂无（2025更新）")))))

    def test_report_cannot_smuggle_contacts_claims_or_missing_proof(self):
        data = check(page(card()))
        for edit in [dict(service_status="ok"), dict(appointment_status="ok"), dict(phone="untrusted"),
                     dict(source=reader.SOURCE + "?wrong"), dict(city="别城"), dict(store=NAME + "0000000"),
                     dict(labels=["体验中心", "无售后"]), dict(sales_contact_listed=1), dict(checked_at="2026-12-24")]:
            self.assertFalse(reader.valid_report(dict(data, **edit)))
        self.assertFalse(reader.valid_report(None))

    def test_address_must_match_even_when_it_precedes_the_title(self):
        address = row("门店地址", "示例省样城市不要复制街")
        other = row("门店地址", "示例省别城市不要复制街")
        html = card().replace(address, "").replace('<div class="title">', other + '<div class="title">')
        self.assertFalse(reader.valid_report(check(page(html))))

    def test_incomplete_neighbor_has_no_bearing_on_matching_card(self):
        neighbor = card(NAME + "分店").replace("000-0000", "")
        self.assertTrue(reader.valid_report(check(page(neighbor + card()))))
        self.assertFalse(reader.valid_report(check(page(card().replace("000-0000", "") + card(NAME + "分店")))))

    def test_no_arguments_help_and_sensitive_input_do_not_go_online(self):
        with patch.object(reader, "browser") as browser:
            for args in [[], ["--help"], [CITY], [CITY, NAME, "other"], ["别城", NAME],
                         [CITY, "000-0000"], [CITY, "https://example.org"]]:
                with redirect_stdout(StringIO()) as output:
                    self.assertEqual(reader.main(args), 0 if args == ["--help"] else
                                     1 if len(args) == 2 else 2)
                self.assertNotIn("000-", output.getvalue())
                self.assertNotIn("example.org", output.getvalue())
            browser.assert_not_called()

    def test_fresh_profile_fixed_origin_and_private_failures(self):
        profiles = []

        def fake(command, **kwargs):
            self.assertIn("--headless", command)
            self.assertEqual(command[-1], reader.SOURCE)
            self.assertNotIn(NAME, " ".join(command))
            self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
            profile, = [Path(x.partition("=")[-1]) for x in command if x.startswith("--user-data-dir=")]
            self.assertFalse(list(profile.iterdir()))
            profiles.append(profile)
            return subprocess.CompletedProcess(command, 0, stdout=page(card()).encode())

        with patch.object(reader, "browser", return_value="test"), patch.object(reader.subprocess, "run", side_effect=fake):
            for _ in range(2):
                with redirect_stdout(StringIO()) as output:
                    self.assertEqual(reader.main([CITY, NAME]), 0)
                self.assertTrue(reader.valid_report(json.loads(output.getvalue())))
        self.assertEqual(len(set(profiles)), 2)
        self.assertFalse(any(p.exists() for p in profiles))
        for exe in (None, "test"):
            with patch.object(reader, "browser", return_value=exe), patch.object(
                    reader, "render", side_effect=subprocess.TimeoutExpired("private", 1)):
                with redirect_stdout(StringIO()) as output:
                    self.assertEqual(reader.main([CITY, NAME]), 1)
                self.assertEqual(json.loads(output.getvalue())["status"], "unverified")
                self.assertNotIn("private", output.getvalue())


if __name__ == "__main__":
    unittest.main()
