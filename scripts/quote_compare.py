"""Compare two itemized offers from an explicit cash-flow schedule."""

import argparse
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

from facts import parse_date, q2


def amount(value):
    result = Decimal(str(value))
    if not result.is_finite() or result < 0 or result != q2(result):
        raise ValueError("金额须为非负、精确到分")
    return result


def summarize(quote):
    unquoted = quote["unquoted"]
    if not isinstance(unquoted, list) or any(not isinstance(item, str) or not item.strip() for item in unquoted):
        raise ValueError("待报价须列为项目名称清单，确认无待报价项目时填空清单")
    totals = dict.fromkeys(("paid_before", "today", "future", "delivery_timing_unknown", "received_rebate",
                            "pending_rebate", "received_trade_in", "pending_trade_in"), Decimal(0))
    lines = quote["lines"]
    if not isinstance(lines, list):
        raise ValueError("付款及补贴须以清单提供")
    line_ids = set()
    marked_repayments = None
    for item in lines:
        if "id" in item:
            line_id = item["id"]
            if not isinstance(line_id, str) or not line_id.strip():
                raise ValueError("流水编号须为非空文本")
            line_id = line_id.strip()
            if line_id in line_ids:
                raise ValueError(f"重复流水编号：{line_id}，请核对该笔是否已计入")
            line_ids.add(line_id)
        bucket = item["bucket"]
        if bucket not in totals:
            raise ValueError(f"未定义的现金流类别：{bucket}")
        count = item.get("count", 1)
        if type(count) is not int or count < 1:
            raise ValueError("笔数须为正整数")
        line_total = amount(item["amount"]) * count
        is_repayment = item.get("loan_repayment", False)
        if type(is_repayment) is not bool:
            raise ValueError("贷款还款标记必须为 true 或 false")
        if is_repayment:
            if bucket not in (
                "paid_before", "today", "future", "delivery_timing_unknown"
            ):
                raise ValueError("贷款还款标记仅适用于付款行")
            marked_repayments = (marked_repayments or Decimal(0)) + line_total
        totals[bucket] += line_total
    gross = sum(totals[key] for key in ("paid_before", "today", "future", "delivery_timing_unknown"))
    if gross == 0 and not unquoted:
        raise ValueError("缺少购车付款金额，未确认的费用请列为待报价")
    net_received = gross - totals["received_rebate"] - totals["received_trade_in"]
    return {
        **totals,
        "gross": gross,
        "marked_repayments": marked_repayments,
        "net_received": net_received,
        "net_if_pending_arrives": net_received - totals["pending_rebate"] - totals["pending_trade_in"],
        "unquoted": unquoted,
    }


def compare(cash, credit):
    """Known subtotals; suppress the cheaper verdict when charges are missing."""
    a, b = summarize(cash), summarize(credit)
    difference = b["net_received"] - a["net_received"]
    if a["unquoted"] or b["unquoted"]:
        verdict = "存在待报价金额，仅比较已知小计"
    else:
        verdict = ("现金已核净支出较低" if difference > 0 else
                   "分期已核净支出较低" if difference < 0 else "已核净支出相同")
    return a, b, difference, verdict


def conditional_difference(cash, credit):
    """Compare both offers under the same all-pending-rebates-arrive assumption."""
    return credit["net_if_pending_arrives"] - cash["net_if_pending_arrives"]


def effective_annual_rate(net_proceeds, monthly_payments=None, *, disbursement_date=None,
                          dated_payments=None):
    """Estimate a compounded annual rate from one complete payment schedule."""
    principal = amount(net_proceeds)
    if principal <= 0:
        raise ValueError("年化试算需要正数净放款额")
    if dated_payments is not None or disbursement_date is not None:
        if monthly_payments is not None or not isinstance(dated_payments, list) or not dated_payments:
            raise ValueError("实际日期试算需要放款日和完整付款清单，请只选一种还款表")
        start = parse_date(disbursement_date)
        schedule = [
            ((parse_date(item["date"]) - start).days, amount(item["amount"]))
            for item in dated_payments
        ]
        if any(days <= 0 for days, _ in schedule):
            raise ValueError("还款须晚于放款日，放款日贷款费用应从净放款额扣除")
        periods_per_year = 365
    else:
        if not isinstance(monthly_payments, list) or not monthly_payments:
            raise ValueError("年化试算需要按月排列的完整还款表")
        schedule = [(month, amount(payment)) for month, payment in enumerate(monthly_payments, 1)]
        periods_per_year = 12

    total = sum(payment for _, payment in schedule)
    if total == 0:
        raise ValueError("年化试算至少需要一笔正数还款")
    if total == principal:
        return Decimal(0)

    def discounted_value(discount):
        return sum(payment * discount ** period for period, payment in schedule)

    low, high = Decimal(0), Decimal(1)
    while discounted_value(high) < principal:
        high *= 2
    for _ in range(100):
        midpoint = (low + high) / 2
        if discounted_value(midpoint) < principal:
            low = midpoint
        else:
            high = midpoint
    discount = (low + high) / 2
    if not discount:
        raise ValueError("现金流超出年化试算范围")
    return discount ** -periods_per_year - 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("quotes", type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.quotes.read_text(encoding="utf-8"))
        same_configuration = data.get("same_configuration", True)
        if type(same_configuration) is not bool:
            raise ValueError("same_configuration 须为 true 或 false")
        a, b, diff, verdict = compare(data["cash"], data["credit"])
        rate = None
        if "loan_rate_estimate" in data:
            estimate = data["loan_rate_estimate"]
            rate = effective_annual_rate(**estimate)
            dated = estimate.get("dated_payments")
            if dated is not None:
                rate_basis = "实际日期，按 365 天折算"
                repayment_total = sum(amount(row["amount"]) for row in dated)
            else:
                rate_basis = "放款后每满一个月还款"
                repayment_total = sum(amount(payment) for payment in estimate["monthly_payments"])
    except (OSError, InvalidOperation, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    labels = {"paid_before": "已付", "today": "提车当天", "future": "提车后",
              "delivery_timing_unknown": "与提车日的先后待核", "gross": "总支出", "received_rebate": "已到补贴",
              "pending_rebate": "待到补贴", "net_received": "扣已到补贴",
              "net_if_pending_arrives": "仅假设待到补贴全到账"}
    pending_label = "补贴"
    if any(row["received_trade_in"] or row["pending_trade_in"] for row in (a, b)):
        labels.update(received_trade_in="已到旧车卖价", pending_trade_in="待到旧车卖价")
        labels["net_received"] = "扣已到账补贴与旧车卖价"
        labels["net_if_pending_arrives"] = "仅假设待到账补贴与旧车卖价全到账"
        pending_label = "款项"
    for name, result in (("现金", a), ("分期", b)):
        print(name)
        for key, label in labels.items():
            if key == "delivery_timing_unknown" and not result[key]:
                continue
            if key in {"today", "future"} and result["delivery_timing_unknown"]:
                if not result[key]:
                    print(f"  {label}金额待核")
                    continue
                label = f"{label}（已知小计）"
            elif result["unquoted"] and key in {"paid_before", "today", "future", "gross",
                                               "net_received", "net_if_pending_arrives"}:
                label = f"{label}（已知小计）"
            print(f"  {label} ￥{result[key]:,.2f}")
        if result["unquoted"]:
            print("  待报价 " + "、".join(result["unquoted"]))
    quote_repayments = b["marked_repayments"]
    comparison_label = "分期报价的已标记贷款还款"
    if quote_repayments is None:
        quote_repayments = b["future"]
        comparison_label = "分期报价的提车后已列款项"
    repayment_mismatch = rate is not None and repayment_total != quote_repayments
    if repayment_mismatch:
        verdict = "贷款还款与报价不一致，仅比较已知小计"
    if not same_configuration:
        verdict = "配置不同或尚未确认一致，差额包含配置影响，不能判断付款方式哪个更省"
    print(f"分期减现金（已知） ￥{diff:,.2f}，{verdict}")
    if rate is not None:
        if repayment_mismatch or b["unquoted"]:
            rate_basis += "，仅按已填现金流试算，最终融资成本待核"
        print(f"按所填贷款现金流估算的复利年化：{rate:.2%}（{rate_basis}）")
        if b["unquoted"]:
            print("分期仍有款项待报价；最终融资成本须核对这些款项与贷款的关系及完整还款表。")
        if repayment_mismatch:
            repayment_gap = repayment_total - quote_repayments
            direction = "少" if repayment_gap > 0 else "多"
            print(f"贷款还款表合计 ￥{repayment_total:,.2f}，{comparison_label} ￥{quote_repayments:,.2f}。"
                  f"报价已列金额比还款表{direction} ￥{abs(repayment_gap):,.2f}。"
                  "请核对独立尾款、贷款费用与其他款项；年化仅对应所填还款表。")
    if any(row["pending_rebate"] or row["pending_trade_in"] for row in (a, b)):
        conditional = conditional_difference(a, b)
        print(f"两方案的待到账{pending_label}均全额到账时，分期减现金（已知项目） ￥{conditional:,.2f}")
        if not (a["unquoted"] or b["unquoted"]) and not repayment_mismatch and same_configuration and diff:
            higher, lower = ("分期", "现金") if diff > 0 else ("现金", "分期")
            higher_quote = b if diff > 0 else a
            higher_pending = higher_quote["pending_rebate"] + higher_quote["pending_trade_in"]
            gap = abs(diff)
            if higher_pending < gap:
                print(f"{higher}已列待到账{pending_label}最多 ￥{higher_pending:,.2f}，仍差 ￥{gap - higher_pending:,.2f} 才能追平当前差额。")
            else:
                print(f"其余金额固定时，{higher}待到账{pending_label}需比{lower}多到账 ￥{gap:,.2f} 才打平")


if __name__ == "__main__":
    main()
