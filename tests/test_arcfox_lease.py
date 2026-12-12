"""Offline source, eligibility and cost boundaries for the Arcfox lease reader."""
from contextlib import redirect_stdout
from datetime import datetime
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import arcfox_lease as lease


PAGE = """
<title>极狐贝塔 T1</title>预约体验
上市价格 换电版 指导价 限时补贴价
<p>530 PRO</p>电池租用&nbsp;5.20万元<div>5.20</div>万 元
530 MAX 整车购买10.00万元9.10万元
530 PRO 整车购买9.20万元8.30万元
充电版 指导价 限时补贴价
上新权益 电池租用方案
电池租用-家庭尊享礼 电池月租金优惠至399元/月 月里程额度升级为5,000公里
电池租用-畅行尊享礼 电池月租金599元/月 月里程额度不限里程
换电版权益 家庭包399元/月(里程额度5000公里)
备注：整车质保：每12个月为一个周期，每任意一个周期内行驶里程不超过3万公里；《用户权益告知书》；
限时终身免费保养：每12个月为一个周期，每任意一个周期内行驶里程不超过4万公里；2026年12月31日前下定可享；
【充电版】530 PRO 整车购买1.20万元0.30万元
【换电版】1万公里免费换电即20次免单（限非营运）。
2026年12月31日前锁单、2027年1月31日前加入网络，2027年2月5日前可领取；卡券有效期180天；
电池月租金为促销优惠价，原价499元；月里程额度原为3,000公里，升级为5,000公里；
9000元限时整车购买礼遇已包含在530PRO及530MAX整车购买限时补贴价中。即刻预约
"""


def response(html):
    value = BytesIO(html.encode())
    value.geturl = lambda: lease.URL
    return value


class LeaseTests(unittest.TestCase):
    def test_fresh_read_and_no_reuse_after_failure(self):
        with patch.object(lease, "urlopen", side_effect=[response(PAGE), OSError()]) as fetch:
            offer = lease.check_offer()
            self.assertEqual(offer["status"], "ok")
            self.assertEqual(offer["source"], lease.URL)
            self.assertIsNotNone(datetime.fromisoformat(offer["checked_at"]).tzinfo)
            self.assertEqual((offer["lease_yuan"], offer["buy_guide_yuan"], offer["buy_yuan"]),
                             (52000, 92000, 83000))
            self.assertIn("2027年1月31日前加入", offer["notes"]["swap"])
            self.assertIn("180天", offer["notes"]["swap"])
            self.assertEqual(offer["km_limits_per_12_months"], {"warranty": 30000, "maintenance": 40000})
            pending = lease.check_offer()
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(pending["status"], "unverified")
            self.assertNotIn("buy_yuan", pending)

    def test_incomplete_cross_model_or_conflicting_sources_are_unverified(self):
        for old, new in (("T1", "S3"), ("530 PRO", "530 MAX"), ("8.30", "8.00"),
                         ("不限里程", "额度待核"), ("5000公里", "3000公里"),
                         ("180天", "待定"), ("限时终身免费保养", "保养"),
                         ("530 PRO 整车购买", "530 PRO整车购买9.20万元8.30万元530 PRO整车购买")):
            with self.subTest(old=old), patch.object(lease, "urlopen", return_value=response(PAGE.replace(old, new))):
                result = lease.check_offer()
                self.assertEqual(result["status"], "unverified")
                with self.assertRaises(ValueError):
                    lease.estimate(result, 36, 5500)

    def test_cli_exposes_conditional_totals_without_overage_quote(self):
        output = StringIO()
        with patch.object(lease, "urlopen", return_value=response(PAGE)), redirect_stdout(output), \
                patch.object(sys, "argv", ["arcfox_lease.py", "--months", "36", "--km", "5500"]):
            self.assertEqual(lease.main(), 0)
        self.assertEqual(len(output.getvalue().splitlines()), 1)
        costs = json.loads(output.getvalue())["estimate"]
        self.assertEqual((costs["family_base_yuan"], costs["unlimited_base_yuan"]), (66364, 73564))
        self.assertEqual((costs["buy_minus_family_base_yuan"], costs["buy_minus_unlimited_base_yuan"]), (16636, 9436))
        self.assertEqual((costs["buy_yuan"], costs["included_purchase_discount_yuan"]), (83000, 9000))
        self.assertIn("已含9,000元", costs["comparison"])
        self.assertEqual((costs["family_excess_km_monthly"], costs["family_excess_km_total"]), (500, 18000))
        self.assertEqual(costs["family_extra_to_equal_unlimited_monthly_yuan"], 200)
        self.assertEqual(costs["family_extra_to_equal_unlimited_total_yuan"], 7200)
        self.assertIn("实际超额费", costs["scope"])

    def test_exact_mileage_limits_and_revised_fees(self):
        offer = dict(status="ok", **lease.parse_offer(PAGE.replace("399", "409")))
        self.assertEqual(lease.estimate(offer, 1, 5000)["family_excess_km_monthly"], 0)
        self.assertEqual(lease.estimate(offer, 1, 5001)["family_excess_km_monthly"], 1)
        self.assertEqual(lease.estimate(offer, 1, 0)["family_base_yuan"], 52409)
        self.assertFalse(lease.estimate(offer, 12, 2500)["over_12_month_limit"]["warranty"])
        self.assertEqual(lease.estimate(offer, 12, 2501)["over_12_month_limit"],
                         {"warranty": True, "maintenance": False})
        for months, km in ((0, 5000), (36, -1)):
            with self.assertRaises(ValueError):
                lease.estimate(offer, months, km)
