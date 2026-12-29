"""Answer-side checks for explicitly linked seat counts and order availability."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from session_review import family_scope_hints, seat_layout_conflict


class LayoutClaimTests(unittest.TestCase):
    def test_price_uncertainty_does_not_qualify_the_seat_count(self):
        for text in ("2+3+2 是5座（净加价待核）。", "2+3+2 可选，为五座。",
                     "二加三加二，合计五座。", "２＋３＋２ 可选布局为五座（费用待确认）。"):
            with self.subTest(text=text):
                self.assertTrue(seat_layout_conflict(text))

    def test_do_not_infer_a_seat_claim_from_price_or_a_different_trim(self):
        for text in ("2+3+2 是五座（此说法待核）。", "2+3+2 可选，另有五座。",
                     "2+3+2 可选，五座版 130000 元。", "2+3+2 是七座（净加价待核）。",
                     "另有 2+3+2，乙版为5座。", "2+3+2 为五座（座位数待核）。"):
            with self.subTest(text=text):
                self.assertFalse(seat_layout_conflict(text))

    def test_table_checks_one_explicit_layout_capacity_pair_in_the_same_row(self):
        for header, row in (("版型|布局|座位数", "甲|2+3+2|五座"),
                            ("款式|核载人数|座椅布局", "乙|七人|二加三"),
                            ("车型|标配座位|标配布局", "丙|**5**|2+2+3")):
            with self.subTest(header=header):
                self.assertTrue(seat_layout_conflict(f"|{header}|\n|:--|---:|---|\n|{row}|"))

    def test_table_never_pairs_different_scopes_or_guesses_columns(self):
        for text in ("| 五座 | 2+3+2 |", "标配座位|可选布局\n---|---\n7座|2+3",
                     "布局|座位数\n---|---\n2+3+2|五座待核", "布局|座位数\n---|---\n2+3+2|五座|甲",
                     "布局|人数\n---|---\n2+3+2|5人", "布局|座位数\n---|---\n2+3+2|5/7座",
                     "布局|座位数\n---|---\n2+3+2|七座\n2+3|五座",
                     "座位数|布局|选装布局\n---|---|---\n七座|2+2+3|2+3",
                     "布局|座位数\n---|---\n\n2+3+2|5座"):
            with self.subTest(text=text):
                self.assertFalse(seat_layout_conflict(text))

    def test_order_denial_can_precede_or_follow_the_missing_entry(self):
        for text in ("官网未见订单入口。现在不能直接下单。", "官网未见入口，因此暂时不可订。",
                     "目前不能直接下单：官网未见订购入口，当地是否接单仍待核。",
                     "没有订购入口，当前无法直接下单。", "未见下单入口所以不能下单。"):
            with self.subTest(text=text):
                self.assertEqual(family_scope_hints(text), ["negative_order_claim"])

    def test_order_uncertainty_and_direct_refusals_are_separate(self):
        for text in ("未见下单入口，所以不能判断能否下单。", "没有订购入口，不代表无法下单。",
                     "有没有订购入口，当前是否可以下单？", "未见下单入口，不能下单吗？",
                     "没有订购入口。销售说现在不能直接下单。", "未见入口。另一款厂家明示停订，无法下单。",
                     "只查到五座，没看到配置表。店内不能直接下单。", "官网未见订购入口，当地接单待核。"):
            with self.subTest(text=text):
                self.assertFalse(family_scope_hints(text))
