"""Regression checks for the curated official configuration tables."""
from pathlib import Path
import re
import unittest

REF = Path(__file__).resolve().parents[1] / "source/leapmotor-car-expert/references"


class OfficialSpecsTests(unittest.TestCase):
    def test_all_linked_extracts_have_aligned_trim_columns(self):
        index = (REF / "official-trim-specs.md").read_text(encoding="utf-8")
        links = re.findall(r"\((options-[a-z0-9]+[.]md)\)", index)
        self.assertEqual(len(set(links)), 9)
        column_count = 0
        for link in links:
            spec = (REF / link).read_text(encoding="utf-8")
            tables = re.findall(r"(?m)(?:^\|[^\n]*\n?)+", spec)
            for table in tables:
                widths = {row.count("|") for row in table.splitlines()}
                self.assertEqual(len(widths), 1, link)
            rows = tables[0].splitlines()
            width = rows[0].count("|")
            self.assertGreater(width, 3)
            self.assertTrue(all(row.count("|") == width for row in rows), link)
            column_count += width - 2
        self.assertEqual(column_count, 34)

    def test_d99_technology_package_distinguishes_option_and_standard(self):
        spec = (REF / "options-d99.md").read_text(encoding="utf-8")
        row = next(line for line in spec.splitlines() if line.startswith("| 科技套装"))
        self.assertEqual([cell.strip() for cell in row.split("|")[2:-1]],
                         ["选配", "标配", "标配"])

    def test_c11_range_preserves_both_rated_ranges(self):
        spec = (REF / "official-trim-specs.md").read_text(encoding="utf-8")
        self.assertIn("| CLTC综合工况纯电续航里程(km) | 300 | 300 |", spec)
        self.assertIn("| CLTC综合工况续航里程(km) | 1220 | 1220 |", spec)

    def test_ev_tables_have_aligned_columns_and_keep_powertrain_specific_values(self):
        index = (REF / "official-ev-specs.md").read_text(encoding="utf-8")
        links = re.findall(r"\((ev-[a-z0-9-]+[.]md)\)", index)
        self.assertEqual(len(set(links)), 7)
        total = 0
        for link in links:
            doc = (REF / link).read_text(encoding="utf-8")
            rows = [row for row in doc.splitlines() if row.startswith("|")]
            width = rows[0].count("|")
            self.assertTrue(all(row.count("|") == width for row in rows), link)
            total += width - 2
        self.assertEqual(total, 23)
        d99 = (REF / "ev-d99.md").read_text(encoding="utf-8")
        self.assertIn("| 电池能量(kWh) | 115 | 115 | 115 |", d99)
        self.assertIn("| 电池能量(kWh) | 80.3 | 80.3 | 80.3 |",
                      (REF / "official-trim-specs.md").read_text(encoding="utf-8"))

    def test_lafa5_catalog_has_seven_prices_and_unconfirmed_order_status(self):
        catalog = (REF / "official-buying-catalog.md").read_text(encoding="utf-8")
        row = next(line for line in catalog.splitlines() if line.startswith("| [Lafa5]"))
        self.assertIn("公开配置预览", row)
        self.assertIn("资源与成交待核", row)
        self.assertEqual(len(re.findall(r"\d+[.]\d{2}", row)), 7)

    def test_configurator_prices_keep_same_named_packages_separate(self):
        doc = (REF / "official-order-prices.md").read_text(encoding="utf-8")
        rows = {line.split("](", 1)[0][3:]: line for line in doc.splitlines()
                if line.startswith("| [")}
        self.assertEqual(set(rows), {"A05", "A10", "B01", "B10", "C10", "C11",
                                     "C16", "D19", "D99"})
        self.assertIn("590悦享版 | 双零重力舒适套装 10,000 → 4,000", rows["B01"])
        self.assertIn("540悦享版 | 双零重力舒适套装 10,000；", rows["B10"])
        self.assertNotIn("4,000", rows["B10"])

    def test_official_eligibility_windows_remain_separate(self):
        doc = (REF / "official-offer-terms.md").read_text(encoding="utf-8")
        rows = {line.split("|")[1].strip(): line for line in doc.splitlines()
                if line.startswith(("| A10 505S ", "| 其他 A10 "))}
        self.assertIn("2026-11-30", rows["A10 505S"])
        self.assertIn("2026-12-31", rows["A10 505S"])
        self.assertIn("2026-10-31", rows["其他 A10"])
        self.assertNotIn("2026-11-30", rows["其他 A10"])

    def test_a10_finance_ad_scopes_amount_and_payment_example(self):
        doc = (REF / "official-offer-terms.md").read_text(encoding="utf-8")
        for expected in ("**官网「金融礼」展示区**。页面宣传最高 43,000 元两年零息",
                         "**订购细则第 7 条**。2026-11-27 复查，该条列出",
                         "贴息按实际车贷利息与合作机构上限核算",
                         "**买家核验**。已读页面未说明两项能否同用",
                         "利息和费用为零、无尾款", "1,791.67 元"):
            self.assertIn(expected, doc)
        self.assertEqual(f"{43000 / 24:,.2f}", "1,791.67")

    def test_a10_wait_points_use_order_dates_and_cap(self):
        terms = (REF / "official-offer-terms.md").read_text(encoding="utf-8")
        for phrase in ("物流到店日期减锁单日期", "从变更确认日起算",
                       "大客户直销订单不适用", "超期 6 天，预计发 3,000 积分",
                       "超期 25 天，按上限发 10,000 积分"):
            self.assertIn(phrase, terms)

    def test_order_matrix_keeps_base_quote_and_default_options_separate(self):
        index = (REF / "official-order-matrix.md").read_text(encoding="utf-8")
        links = re.findall(r"^- .*\((order-[a-z0-9]+[.]md)\)", index, re.MULTILINE)
        self.assertEqual(len(set(links)), 9)
        total = 0
        for link in links:
            rows = [line for line in (REF / link).read_text(encoding="utf-8").split("\n## ", 1)[0].splitlines()
                    if line.startswith("| ")][1:]
            self.assertTrue(all(row.count("|") == 6 for row in rows), link)
            self.assertEqual(len({tuple(row.split("|")[1:3]) for row in rows}), len(rows))
            total += len(rows)
        self.assertEqual(total, 50)
        c16 = (REF / "order-c16.md").read_text(encoding="utf-8")
        self.assertIn("630尊享版 6座 | 155,800 → 153,350 | 165,800 → 158,350", c16)
        d99 = (REF / "order-d99.md").read_text(encoding="utf-8")
        self.assertIn("10,000（同时标注限时免费升级，订单条件待核）", d99)

    def test_lafa5_preview_scopes_discount_to_selected_trim(self):
        doc = (REF / "order-lafa5.md").read_text(encoding="utf-8")
        for code, selected, guidance, saving, preview in (
            ("Lafa5", "515Pro", 105800, 9000, 96800),
            ("Lafa5_Ultra", "600Ultra", 129800, 7000, 122800),
        ):
            row = next(line for line in doc.splitlines()
                       if f"carCode={code}&" in line and line.startswith("|"))
            self.assertIn(f"已选 {selected}", row)
            self.assertIn(f"{selected} {guidance:,}", row)
            self.assertIn(f"优惠 {saving:,}，显示 {preview:,}", row)
            self.assertEqual(guidance - saving, preview)
        self.assertIn("资源供应", doc)
        self.assertIn("优惠推广到同系列其他版本", doc)

    def test_lafa5_option_prices_follow_successful_selection(self):
        doc = (REF / "order-lafa5.md").read_text(encoding="utf-8")
        self.assertIn("竞速灰内饰加 6,000，试算由 96,800 变为 102,800", doc)
        self.assertIn("已选外观仍为液态银", doc)
        self.assertIn("605Max、500Ultra 时，页面提示“暂不提供”", doc)
        self.assertIn("具体门店或 App 能否订购仍需核实", doc)

    def test_a05_roof_addition_preserves_default_package(self):
        doc = (REF / "order-a05.md").read_text(encoding="utf-8")
        self.assertIn("该轮毂绑定悦享套装", doc)
        self.assertIn("默认试算为 69,900 元", doc)
        self.assertIn("试算变为 70,900 元", doc)
        self.assertEqual(67900 + 2000 + 1000, 70900)

    def test_d19_two_option_preview_matches_combined_price(self):
        doc = (REF / "order-d19.md").read_text(encoding="utf-8")
        self.assertIn("| 保留智影套装，再加森野氧舱 | 269,800 | 259,300 |", doc)
        self.assertEqual(248300 + 5000 + 6000, 259300)
        self.assertEqual(269800 - 259300, 10500)

    def test_d99_combined_preview_includes_chip_and_deadline(self):
        doc = (REF / "order-d99.md").read_text(encoding="utf-8").split("## 增程 480 智尊版", 1)[1]
        self.assertIn("双8797至尊芯片显示“价格已包含”", doc)
        self.assertIn("2026-11-30 24:00 前定购", doc)
        self.assertEqual(279800 + 10000 + 5000 + 5000, 299800)

    def test_november_breakdown_does_not_project_deadline_or_double_count_chip(self):
        doc = (REF / "november-configurator-offers.md").read_text(encoding="utf-8")
        rows = [line for line in doc.splitlines() if line.startswith("| [")]
        self.assertEqual(len(rows), 9)
        self.assertIn("本次配置明细未显示限时截止", next(row for row in rows if "[B10 " in row))
        d99 = next(row for row in rows if "[D99 " in row)
        self.assertIn("双8797至尊芯片显示价格已包含", d99)
        original, quoted = (int(x.strip().replace(",", "")) for x in d99.split("|")[2:4])
        self.assertEqual((original, quoted, original - quoted), (271800, 265800, 6000))

    def test_c01_historical_reservation_does_not_establish_order_availability(self):
        doc = (REF / "t03-c01-buying.md").read_text(encoding="utf-8")
        section = doc.split("## 搜到 C01 0 元预订页面，还能参加吗", 1)[1].split("## 到店怎么问", 1)[0]
        for expected in ("0元预订活动已结束", "定金金额", "退款条件", "当前是否能订仍需单独核实", "https://lpact.leapmotor.com/C01ZeroBuy"):
            self.assertIn(expected, section)

    def test_finance_example_checks_lender_and_reconciles_balloon(self):
        doc = (REF / "official-offer-terms.md").read_text(encoding="utf-8")
        self.assertIn("https://cn.leapmotor.com/info-share-explain.html", doc)
        self.assertIn("合同写的年化利率", doc)
        installments = 36 * 2300
        subtotal = 20000 + installments + 2000
        self.assertIn(f"按 {subtotal:,} 元对账", doc)
        total = subtotal + 18000
        self.assertIn(f"共付 {total:,} 元，比全款多 {total - 100000:,} 元", doc)

    def test_recall_routes_buyer_to_vehicle_specific_check(self):
        doc = (REF / "recalls.md").read_text(encoding="utf-8")
        for expected in ("S2026M0100V", "| C01 | 2022-08-07 至 2025-11-29 | 48,625 |",
                         "| C11 | 2021-09-20 至 2026-04-21 | 322,575 |",
                         "按车辆识别代号（VIN", "警示标识与车窗软件升级的完成状态"):
            self.assertIn(expected, doc)
        entry = (REF.parent / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("(references/recalls.md)", entry)

    def test_zero_down_payment_policy_and_dealer_dates_are_separate(self):
        doc = (REF / "official-offer-terms.md").read_text(encoding="utf-8")
        section = doc.split("### 零首付和两年零息能一起用吗", 1)[1].split("### 贷款机构", 1)[0]
        for phrase in ("贷款最高发放比例由金融机构自主确定", "贷款方实际批复和合同",
                       "11 月促销区间", "8 月 31 日锁单条件", "摘要只能作为找门店原件的线索"):
            self.assertIn(phrase, section)

    def test_t03_overseas_charging_claim_is_market_bound(self):
        doc = (REF / "t03-c01-buying.md").read_text(encoding="utf-8")
        section = doc.split("## T03 官网有人说 36 分钟快充", 1)[1].split("## C01", 1)[0]
        for phrase in ("英国市场", "37.3 kWh", "CCS2", "WLTP", "55／80 kW", "CLTC",
                       "快充耗时请查同年款、同版型原表"):
            self.assertIn(phrase, section)

    def test_c01_vehicle_code_does_not_identify_retail_battery_configuration(self):
        doc = (REF / "t03-c01-buying.md").read_text(encoding="utf-8")
        section = doc.split("## 为什么 C01 的车辆型号一样", 1)[1].split("## 搜到", 1)[0]
        for phrase in ("FZ7000BEVC01E", "NC023931", "三元锂", "LP-PBP325-AA",
                       "磷酸铁锂", "匹配具体车辆", "525 舒享或尊享零售名"):
            self.assertIn(phrase, section)

    def test_delivery_documents_route_from_entry(self):
        doc = (REF / "ownership-and-order.md").read_text(encoding="utf-8")
        section = doc.split("## 提车要拿哪些随车文件", 1)[1]
        for phrase in ("第八条", "第十二条", "三包凭证", "维修保养手册",
                       "儿童约束系统", "快充测试区间", "未核实 T03、C01 各零售版型的公共手册直链"):
            self.assertIn(phrase, section)
        entry = (REF.parent / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("ownership-and-order.md#提车要拿哪些随车文件", entry)

    def test_cross_year_tax_checks_invoice_and_specific_vehicle(self):
        doc = (REF / "purchase-cost.md").read_text(encoding="utf-8")
        self.assertIn("2026 年 12 月下定、2027 年 1 月开票", doc)
        self.assertIn("同一减半时段", doc)
        self.assertIn("车辆电子信息中减免税标识为“是”", doc)
        self.assertIn("其他适用批次及撤销状态", doc)

    def test_trade_in_route_and_rounded_estimates(self):
        doc = (REF / "trade-in.md").read_text(encoding="utf-8")
        self.assertIn("2025-01-08 前登记在申请人名下", doc)
        self.assertIn("每人可享一次报废更新或一次置换更新", doc)
        for percent, cap in ((12, 20000), (8, 15000)):
            estimate = min((139801 * percent + 99) // 100, cap)
            self.assertIn(f"**{estimate:,} 元**", doc)
        self.assertIn("(references/trade-in.md)", (REF.parent / "SKILL.md").read_text(encoding="utf-8"))

    def test_hangzhou_trade_in_does_not_extend_registration_window(self):
        doc = (REF / "trade-in.md").read_text(encoding="utf-8")
        section = doc.split("## 杭州买车", 1)[1]
        for phrase in ("2027 年 1 月 10 日 24 时", "2027 年 1 月 20 日 24 时",
                       "2026 年 1 月 1 日至 12 月 31 日", "新车登记日期超出该批材料窗口",
                       "购置税减半仍按新车发票日期", "宁波不发"):
            self.assertIn(phrase, section)

    def test_ningbo_trade_in_routes_by_invoice_and_local_entry(self):
        doc = (REF / "trade-in.md").read_text(encoding="utf-8")
        section = doc.split("## 宁波买车用杭州的入口吗", 1)[1]
        for phrase in ("主管税务机关", "首次登记地", "云闪付", "2027 年 1 月 10 日 24 时",
                       "均须落在 2026 年内", "年度资金用完可提前结束"):
            self.assertIn(phrase, section)

    def test_catalog_distinguishes_company_sales_list_from_web_preview(self):
        doc = (REF / "official-buying-catalog.md").read_text(encoding="utf-8")
        section = doc.split("## 官网菜单与公司披露的交叉核对", 1)[1].split("## 使用时先核对", 1)[0]
        disclosed = re.search(r"共列 (\d+) 个产品名，分别为 ([^。]+)。", section)
        self.assertIsNotNone(disclosed)
        names = disclosed[2].split("、")
        self.assertEqual(int(disclosed[1]), len(names))
        self.assertCountEqual(names, [
            "A05", "A10", "A10s", "Lafa5", "Lafa5 Ultra", "B01", "B10",
            "D19", "D99", "C16", "C10", "C11", "T03",
        ])
        for phrase in ("列入 T03、A10s", "未列出 C01", "厂家新订单", "11 月 27 日",
                       "11 月 27 日上市后的五款见页首"):
            self.assertIn(phrase, section)

    def test_current_lafa5_catalog_prices_match_launch_evidence(self):
        catalog = (REF / "official-buying-catalog.md").read_text(encoding="utf-8")
        current, historical = catalog.split("## 2026-11-21 全系官网快照", 1)
        order = (REF / "order-lafa5.md").read_text(encoding="utf-8")
        launch = order.split("### 上市五款价格与门店权益", 1)[1]
        expected = []
        for line in launch.splitlines():
            if not line.startswith(("| 560 ", "| 640 ", "| 630 Ultra |")):
                continue
            trim, list_price, offer_price = (cell.strip() for cell in line.strip("|").split("|"))
            prices = [f"{int(price.replace(',', '')) / 10000:.2f}" for price in (list_price, offer_price)]
            expected.append(f"| {trim} | {prices[0]} | {prices[1]} |")
            if len(expected) == 5:
                break
        self.assertEqual(len(expected), 5)
        actual = [line for line in current.splitlines() if line.startswith(("| 560 ", "| 640 ", "| 630 Ultra |"))]
        self.assertEqual(actual, expected)
        self.assertNotIn("515Pro", current)
        self.assertIn("515Pro", historical)

    def test_lafa5_presale_price_is_separate_from_matching_old_trim_price(self):
        doc = (REF / "order-lafa5.md").read_text(encoding="utf-8")
        section = doc.split("## 全新 Lafa5 预售和现款怎么分", 1)[1]
        for phrase in ("预售起价", "515Pro 的 105,800 元为旧版指导价", "99 元盲订订金可按条件原路退回", "待上市后查官方订单"):
            self.assertIn(phrase, section)

    def test_lafa5_blind_order_refund_has_distinct_conversion_state(self):
        doc = (REF / "official-offer-terms.md").read_text(encoding="utf-8")
        section = doc.split("**99 元什么时候退？**", 1)[1].split("## ", 1)[0]
        for phrase in ("2026-12-31 24:00", "5 个工作日内原路退回",
                       "到期自动解除", "已确认定购并付定金余款", "定金不可退"):
            self.assertIn(phrase, section)

    def test_lafa5_preview_does_not_assign_hero_specs_to_base_trim(self):
        doc = (REF / "order-lafa5.md").read_text(encoding="utf-8")
        section = doc.split("### 10.58 万元起", 1)[1].split("### 盲订", 1)[0]
        for phrase in ("69.7 kWh", "640 公里 CLTC", "30% 到 80% 最快 16 分钟",
                       "非全系标配", "分别核对 640 公里、快充、座椅和 HUD 所属版型"):
            self.assertIn(phrase, section)

    def test_d99_dealer_finance_has_separate_amount_meanings(self):
        doc = (REF / "official-offer-terms.md").read_text(encoding="utf-8")
        section = doc.split("### D99 广告里的", 1)[1].split("## 分期比较", 1)[0]
        for phrase in ("正文回读超时", "零息贷款本金上限", "贴息如何结算", "具名报价",
                       f"**{150000 // 24:,} 元**"):
            self.assertIn(phrase, section)

    def test_november_offer_rollover_uses_order_and_delivery_separately(self):
        doc = (REF / "november-configurator-offers.md").read_text(encoding="utf-8")
        section = doc.split("## 月底以后还能按这个价下单吗", 1)[1]
        for phrase in ("2026-12-01", "2026-11-30 24:00 前定购", "当前应付金额待报价",
                       "B10 540 悦享版样本没有显示下定截止", "提车节点和兑现期限"):
            self.assertIn(phrase, section)

    def test_a05_roof_budget_does_not_depend_on_finance_promotion(self):
        doc = (REF / "order-a05.md").read_text(encoding="utf-8")
        section = doc.split("## 七万元车价", 1)[1]
        for total in (67900 + 1000, 67900 + 1000 + 2000):
            self.assertIn(f"**{total:,} 元**", section)
            self.assertIn(f"**{abs(70000-total):,} 元**", section)
        self.assertIn("拟下定日", section)
