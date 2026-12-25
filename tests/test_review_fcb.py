"""Synthetic comparison columns and shared benefits. Never call the live site here."""
from datetime import datetime
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import review_fcb as fcb


def page(key, rows):
    payload = escape(json.dumps({key: rows}, ensure_ascii=False))
    return f'<div data-json="{payload}"></div>'


def gift(title, *items):
    return dict(title=title, descList=[dict(content=label, popover=note) for label, note in items])


def offers():
    interval = "a.权益有效期：2030年6月2日（含）起至2030年6月30日（含）"
    personal = "贴息产品仅适用于个人客户"
    filing = "（以金融机构系统提单时间为准）；" + personal
    return [dict(carModel="鲨鱼", carModelCode="FJPAHG2601", content=[
        gift("金融礼", ("0利息：首付50%起，24期0息", interval + filing),
             ("0首付：最低0首付，至高5年超长贷", ""), ("0月供：首付50%尾款50%，至低1年0利息0月供", "")),
        gift("置换礼", ("方程豹先锋车主增/换购补贴5550元", interval + "（以新车销服登记日期为准）；任意品牌皮卡车型换购可享2190元/台置换补贴"),
             ("本品/皮卡置换补贴2190元", ""), ("他品置换补贴1200元", "")),
        gift("其他说明", ("上述权益仅适用于方程豹 鲨鱼车型", ""))]),
        dict(carModel="钛7DM长续航版", carModelCode=" FSQZHSC2602 FSQZHSC2601", content=[
            gift("限时下定礼", ("保险补贴3330元", "在2030年6月1日-2030年6月30日（含）期间成功下定且车辆到店后，"
                                 "在门店通知的提车时间内完成开票即可享3330元保险补贴；")),
            gift("钛享升舱礼", ("至高价值3700元的帝瓦雷音响升级大礼包",
                               "仅限在2030年6月30日（含）前成功签署购车合同的用户可享；")),
            gift("钛享金融礼", ("3年0息，5年低息", "权益有效期2030年6月1日至2030年6月30日（含）" + filing),
                 ("0首付起，至高60期", "")),
            gift("其他说明", ("上述权益仅适用于钛7 DM长续航版车型", ""))])]


def fixtures(series):
    name, route, models = fcb.SERIES[series]
    directory = [dict(seriesCmsId=int(series), seriesName=name, price="全国统一零售价17.50万元起",
                      configurationUrl="/makeOrder.html?type=" + route)]
    items, skus, rows = [], [], []
    for i, (key, (trim, product)) in enumerate(models.items()):
        items.append(dict(goodsId=series, goodsName=name, modelId=key, modelName=trim))
        skus.append(dict(modelId=key, modelName=trim, sku=product + "0000001"))
        cfg = dict(modelCode=key, modelName=trim, price=str(175000 + 3200 * i))
        rows.append(dict(carModelId=key, carModelName=trim, carModelParam=json.dumps(cfg)))
    goods = dict(data=dict(modelList=dict(items=items), modelSkuList=dict(items=skus)))
    group = dict(brandSiteCode="fangchengbao-cn", carSeriesName=name, carModelParamCfgList=rows[::-1])
    return [page("carSeriesList", directory), json.dumps(goods),
            json.dumps(dict(code=0, data=[group])), page("benefits", offers())]


class SharedOrderTests(unittest.TestCase):
    def setUp(self):
        # Bind the synthetic notices to the test data, never to production terms.
        financial = "贴息产品仅适用于个人客户"
        fixtures = {("32", "其他说明"): "上述权益仅适用于钛7DM长续航版车型",
                    ("34", "其他说明"): "上述权益仅适用于方程豹鲨鱼车型",
                    ("32", "金融"): financial, ("34", "金融"): financial,
                    ("34", "置换"): "任意品牌皮卡车型换购可享{yuan}元/台置换补贴"}
        notices = patch.dict(fcb.NOTICES, {k: sha256(v.encode()).hexdigest() for k, v in fixtures.items()})
        notices.start()
        self.addCleanup(notices.stop)

    def test_notice_cut_down_to_a_single_condition_does_not_pass(self):
        for series in ("32", "34"):
            full = "贴息产品仅适用于个人客户。并受指定机构限制。"
            with patch.dict(fcb.NOTICES, {(series, "金融"): sha256(full.encode()).hexdigest()}):
                self.rejected(None, series, True)

    def check(self, series="34", change=None, day="2030-06-30"):
        raw = fixtures(series)
        if change:
            change(raw)
        with patch.object(fcb, "read", side_effect=raw) as read, patch.object(
                fcb, "now_cn", return_value=datetime.fromisoformat(day + "T15:55:59+08:00")):
            report = fcb.review(series)
        self.assertTrue(report["checked_at"].endswith("+08:00"))
        self.assertNotIn("PRIVATE", str(report))
        if report["status"] == "ok":
            self.assertEqual([c.args[0] for c in read.call_args_list], list(report["sources"].values()))
            params = read.call_args_list[2].args[1]["carSeriesModelList"]
            self.assertEqual(params[0]["carModelIdList"], list(fcb.SERIES[series][2]))
        return report

    def rejected(self, change, series="34", keep=False, day="2030-06-30"):
        report = self.check(series, change, day)
        self.assertEqual(report["status"], "unverified")
        self.assertNotIn("terms", report)
        self.assertEqual("trims" in report, keep)

    def test_shared_page_and_reversed_parameter_columns(self):
        for series, first in (("32", "2030-06-01"), ("34", "2030-06-02")):
            self.assertEqual(self.check(series, day=first)["status"], "ok")
        tai = self.check("32")
        self.assertEqual({row["model_id"]: row["yuan"] for row in tai["trims"]}, {"70": 175000, "71": 178200})
        self.assertEqual(tai["terms"]["insurance_yuan"], 3330)
        self.assertNotIn("pickup_trade_yuan", tai["terms"])
        shark = self.check()
        self.assertEqual(shark["terms"]["pickup_trade_yuan"], 2190)
        self.assertNotIn("insurance_yuan", shark["terms"])

    def test_name_or_code_alone_and_ambiguous_matches_are_not_evidence(self):
        for field, value in (("carModel", "其他车系"), ("carModelCode", "FJPAHG2602")):
            rows = offers()
            rows[0][field] = value
            for table in (rows, rows + offers()[:1], offers() * 2):
                self.rejected(lambda raw: raw.__setitem__(3, page("benefits", table)), keep=True)
        self.rejected(lambda raw: raw.__setitem__(3, raw[3].replace("FSQZHSC2602", "")), "32", True)

    def test_crossed_sku_directory_and_price_conflict(self):
        for i, old, new in [(0, "17.50", "17.52"), (0, "type=shayu", "type=tai7DM"),
                            (1, "FJPAHG2601", "FSQZHSC2601"), (1, '"34"', '"32"'),
                            (2, "175000", "175000元起"), (2, "175000", "0"), (2, "175000", "175000.1"),
                            (2, '"87"', '"70"'), (2, '"code": 0', '"code": 0, "code": 0')]:
            self.rejected(lambda raw: raw.__setitem__(i, raw[i].replace(old, new)))

    def test_wrong_trim_and_duplicate_ids(self):
        for i in (1, 2):
            for a, b in (('"71"', '"70"'), ("315KM", "300KM")):
                self.rejected(lambda raw: raw.__setitem__(i, raw[i].replace(a, b)), "32")

    def test_missing_rows_conflicting_terms_or_event(self):
        for series, before, after in [("32", "保险补贴3330", "保险补贴3331"), ("32", "升舱礼", "其他"),
                                      ("34", "换购可享2190", "换购可享2910"), ("34", "24期", "12期"),
                                      ("34", "方程豹 鲨鱼车型", "钛7 DM长续航版车型"),
                                      ("34", "个人客户", "个人客户，活动暂停"),
                                      ("34", "以新车销服登记日期", "以提单日期"),
                                      ("34", "6月2日", "6月3日"), ("34", "6月30日", "6月31日")]:
            self.rejected(lambda raw: raw.__setitem__(3, raw[3].replace(before, after, 1)), series, True)

    def test_expiry_and_not_yet_active_preserve_only_prices(self):
        for series in fcb.SERIES:
            for day in ("2030-05-31", "2030-07-01"):
                self.rejected(None, series, True, day)

    def test_shared_code_with_a_different_separator_is_still_a_conflict(self):
        for separator in (",", "、", "/", "，", "|"):
            rows = offers()
            rows[1]["carModelCode"] = separator.join(["FJPAHG2601", "FSQZHSC2602", "FSQZHSC2601"])
            self.rejected(lambda raw: raw.__setitem__(3, page("benefits", rows)), keep=True)
        rows[1]["carModelCode"] = "FJPAHG26010 FSQZHSC2602"
        self.assertEqual(self.check(change=lambda raw: raw.__setitem__(3, page("benefits", rows)))["status"], "ok")

    def test_scope_popup_or_specific_finance_restriction_is_not_dropped(self):
        for series, index, finance in [("34", 0, 0), ("32", 1, 2)]:
            reviewed = "贴息产品仅适用于个人客户，审批结果以贷款方为准。"
            with patch.dict(fcb.NOTICES, {(series, "金融"): sha256(reviewed.encode()).hexdigest()}):
                def change(raw):
                    raw[3] = raw[3].replace("贴息产品仅适用于个人客户", reviewed)

                self.assertEqual(self.check(series, change)["status"], "ok")
                reviewed += "本月金融礼暂停受理。"
                self.rejected(change, series, True)
            for field, slot, text in [
                    ("popover", -1, "本活动已于2030年6月20日提前终止。"),
                    ("content", -1, "仅限上海地区。"),
                    ("popover", finance, "；自2030年6月25日（含）起暂停受理。"),
                    ("popover", finance, "；本期金融礼调整为首付70%起，12期0息。"),
                    ("popover", finance, "；仅适用其他车系。")]:
                rows = offers()
                rows[index]["content"][slot]["descList"][0][field] += text
                self.rejected(lambda raw: raw.__setitem__(3, page("benefits", rows)), series, True)

    def test_audio_bundle_restricting_trim_or_cancelled_is_unverified(self):
        def check(prefix, rejected):
            rows = offers()
            rows[1]["content"][1]["descList"][0]["content"] = prefix + "至高价值3700元的帝瓦雷音响升级大礼包"
            def change(raw):
                raw[3] = page("benefits", rows)
            if rejected:
                self.rejected(change, "32", True)
            else:
                report = self.check("32", change)
                self.assertEqual(report["terms"]["audio_max_value_yuan"], 3700)
        bundle = "至高价值3850元【舒享升级包】：<br>价值150元零压云感头枕*4<br>"
        check(bundle, False)
        for prefix in ("活动暂停，", "仅适用于300KM四驱Ultra版，", bundle.replace("3850", "3900")):
            check(prefix, True)

    def test_trade_in_exclusions_and_unread_conditions_are_not_ignored(self):
        for slot, field, extra in [(0, "popover", "，仅限部分车型。"),
                                   (2, "popover", "本月暂停换购补贴。"),
                                   (0, "content", "仅适用另一车系")]:
            rows = offers()
            rows[0]["content"][1]["descList"][slot][field] += extra
            self.rejected(lambda raw: raw.__setitem__(3, page("benefits", rows)), keep=True)

    def test_unreadable_source_or_unrelated_content_never_escapes(self):
        for i in range(4):
            for bad in ("", OSError("PRIVATE"), "PRIVATE"):
                self.rejected(lambda raw: raw.__setitem__(i, bad), keep=i == 3)
        rows = offers()
        rows[1]["content"] = "PRIVATE"
        self.assertEqual(self.check(change=lambda raw: raw.__setitem__(3, page("benefits", rows)))["status"], "ok")


if __name__ == "__main__":
    unittest.main()
