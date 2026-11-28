"""Screen the public catalog using guidance prices and documented seat counts."""

import argparse
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re

from facts import ROOT, compute_tax, tax_applicable

REF = ROOT / "references" if (ROOT / "SKILL.md").is_file() else ROOT / "source/leapmotor-car-expert/references"
TAX_MODES = {
    "none": ("裸车，不计税", None),
    "half_2026_2027": ("假设 2026–2027 年开票且符合目录减半", "due"),
    "full": ("假设按全额计算、无减免", "original"),
}


@dataclass(frozen=True)
class Trim:
    model: str
    name: str
    price: int
    seats: int | None
    has_configurator: bool
    source: str
    has_public_preview: bool = False

    @property
    def powertrain(self):
        return "增程" if trim_key(self.name).startswith("增程") else "纯电"


def trim_key(name):
    name = name.strip()
    seats_suffix = ""
    if name.startswith(("纵享五座", "从容六座")):
        seats_suffix = "5座" if name.startswith("纵享五座") else "6座"
        name = name[4:].strip()
    power = re.match(r"^(纯电|增程)\s*", name)
    if power:
        name = name[power.end():]
    power_key = power[1] if power else "纯电"
    return power_key + re.sub(r"\s+", "", name).translate(str.maketrans("五六七", "567")) + seats_suffix


def load_catalog(ref=REF):
    seats = {}
    docs = [ref / "official-trim-specs.md", *sorted(ref.glob("ev-*.md"))]
    for path in docs:
        headers = []
        for row in path.read_text(encoding="utf-8").splitlines():
            if row.startswith(("| 配置 |", "| 项目 |")):
                headers = [col.strip() for col in row.split("|")[2:-1]]
            elif row.startswith("| 车身结构 |"):
                values = [col.strip() for col in row.split("|")[2:-1]]
                for header, value in zip(headers, values, strict=True):
                    match = re.fullmatch(r"([A-Z][0-9]{2}|Lafa5)(?: Ultra)?(增程|纯电)?\s+(.+)", header)
                    seat = re.search(r"(\d+)座", value)
                    if not match or not seat:
                        raise ValueError(f"无法定位座位字段：{header} / {value}")
                    model = match[1]
                    key = (model, trim_key((match[2] or "") + match[3]))
                    number = int(seat[1])
                    if key in seats and seats[key] != number:
                        raise ValueError(f"座位字段冲突：{header}")
                    seats[key] = number

    for line in (ref / "official-buying-catalog.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("| ["):
            continue
        model_col, status, prices = line.strip("|").split("|")
        model, source = re.search(r"\[([^]]+)\]\((https://[^)]+)\)", model_col).groups()
        for entry in prices.strip().split("；"):
            match = re.fullmatch(r"(.+) (\d+[.]\d{2})", entry)
            if not match:
                raise ValueError(f"无法识别指导价：{model} {entry}")
            name = match[1]
            if model == "Lafa5":
                evidence = "ev-lafa5-ultra.md" if name.endswith("Ultra") else "ev-lafa5.md"
                source = f"历史快照：{ref / evidence}"
            yield Trim(model, name, int(Decimal(match[2]) * 10000), seats.get((model, trim_key(name))),
                       "提供选配入口" in status, source, "公开配置预览" in status)


def load_budget_catalog(ref=REF, *, historical_lafa5=False):
    """Use the November launch matrix for new-car screening."""
    for trim in load_catalog(ref):
        if historical_lafa5 or trim.model != "Lafa5":
            yield trim
    if historical_lafa5:
        return
    details = (ref / "order-lafa5.md").read_text(encoding="utf-8")
    table = details.split("### 上市五款价格与门店权益", 1)[1].split("## ", 1)[0]
    rows = re.findall(r"^\| (\d+ (?:Pro|Max|Ultra)) \| ([\d,]+) \| [\d,]+ \|$", table, re.MULTILINE)
    if not rows:
        raise ValueError("无法读取全新 Lafa5 上市版型")
    for name, price in rows:
        yield Trim("Lafa5", f"2027 款 {name}", int(price.replace(",", "")), 5, True,
                   "https://www.leapmotor.cn/parameter-pk-web.html?platform=web&carTypeId=18")


def validate_budget(budget, reserve, tax_mode, invoice_date):
    budget, reserve = Decimal(str(budget)), Decimal(str(reserve))
    if tax_mode not in TAX_MODES:
        raise ValueError("请明确使用裸车、全额购置税或 2026–2027 减半假设")
    if invoice_date is not None:
        in_window = tax_applicable(invoice_date)
        if tax_mode == "half_2026_2027" and not in_window:
            raise ValueError("开票日期不在 2026–2027 减半时段，请核对该日期适用的税收政策")
    if not budget.is_finite() or not reserve.is_finite() or budget <= 0 or reserve < 0 or reserve > budget:
        raise ValueError("预算与预留费用须有效且预留不得超过预算")
    return budget, reserve


def shortlist(trims, budget, reserve=0, min_seats=None, tax_mode="none", *, invoice_date=None, powertrain=None, exact_seats=None):
    """Return affordable guidance-price rows with an explicit confidence label."""
    budget, reserve = validate_budget(budget, reserve, tax_mode, invoice_date)
    if min_seats is not None and exact_seats is not None:
        raise ValueError("至少座位数与指定座位数只能选一个")
    required_seats = exact_seats if exact_seats is not None else min_seats
    if required_seats is not None and required_seats < 1:
        raise ValueError("所需座位数须为正整数")
    if powertrain not in (None, "纯电", "增程"):
        raise ValueError("动力须为纯电或增程")
    _, tax_field = TAX_MODES[tax_mode]
    for trim in sorted(trims, key=lambda row: (row.price, row.model, row.name)):
        if powertrain is not None and trim.powertrain != powertrain:
            continue
        if trim.seats is not None:
            if exact_seats is not None and trim.seats != exact_seats:
                continue
            if min_seats is not None and trim.seats < min_seats:
                continue
        tax = compute_tax(trim.price)[tax_field] if tax_field else Decimal(0)
        if (balance := budget - trim.price - reserve - tax) < 0:
            continue
        pending = []
        if not trim.has_configurator:
            pending.append("有配置预览，订购待核" if trim.has_public_preview else "订购待核")
        if required_seats is not None and trim.seats is None:
            pending.append("座位待核")
        yield trim, tax, balance, "、".join(pending) or "通过指导价初筛"


def invoice_price_ceiling(budget, reserve=0, tax_mode="none", *, invoice_date=None):
    """Highest whole-yuan invoice price whose estimated total stays within budget."""
    budget, reserve = validate_budget(budget, reserve, tax_mode, invoice_date)
    _, tax_field = TAX_MODES[tax_mode]
    low, high = 0, int(budget - reserve)
    while low < high:
        price = (low + high + 1) // 2
        tax = compute_tax(price)[tax_field] if tax_field else Decimal(0)
        if price + tax + reserve <= budget:
            low = price
        else:
            high = price - 1
    return low


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("budget", type=Decimal, help="预算，元")
    parser.add_argument("--reserve", type=Decimal, default=Decimal(0), help="另行预留的费用，元")
    seat_filter = parser.add_mutually_exclusive_group()
    seat_filter.add_argument("--seats", type=int, help="至少几座")
    seat_filter.add_argument("--exact-seats", type=int, help="只看指定座位数")
    parser.add_argument("--historical-lafa5", action="store_true", help="改用 11 月 21 日旧款及旧 Ultra 快照")
    parser.add_argument("--powertrain", choices=("纯电", "增程"), help="只看指定动力")
    parser.add_argument("--tax", choices=TAX_MODES, default="none")
    parser.add_argument("--invoice-date", help="预计开票日期 YYYY-MM-DD，用于检查减半假设的日期范围")
    invoice = parser.add_mutually_exclusive_group()
    invoice.add_argument("--invoice-price", type=Decimal, help="单笔含增值税开票价，元；用于重算特定配置")
    invoice.add_argument("--invoice-ceiling", action="store_true", help="反推预算内的最高含税开票价（整元）")
    args = parser.parse_args()
    seat_filter_active = args.seats is not None or args.exact_seats is not None
    if (args.invoice_ceiling or args.invoice_price is not None) and (seat_filter_active or args.powertrain is not None or args.historical_lafa5):
        parser.error("单笔开票价试算不支持座位或动力筛选")
    if args.invoice_ceiling:
        try:
            ceiling = invoice_price_ceiling(args.budget, args.reserve, args.tax, invoice_date=args.invoice_date)
        except (ValueError, InvalidOperation) as exc:
            parser.error(str(exc))
        print(f"预算 ￥{args.budget:,.2f}，预留费用 ￥{args.reserve:,.2f}，税口径：{TAX_MODES[args.tax][0]}。")
        print(f"最高含税开票价（整元） ￥{ceiling:,}。")
        return
    if args.invoice_price is not None:
        try:
            budget, reserve = validate_budget(args.budget, args.reserve, args.tax, args.invoice_date)
            price = args.invoice_price
            if not price.is_finite() or price <= 0 or price != price.quantize(Decimal("0.01")):
                raise ValueError("含税开票价须为正数，精确到分")
            tax_label, tax_field = TAX_MODES[args.tax]
            tax = compute_tax(price)[tax_field] if tax_field else Decimal(0)
        except (ValueError, InvalidOperation) as exc:
            parser.error(str(exc))
        total = price + reserve + tax
        difference = budget - total
        print(f"单笔开票价假设试算，税口径：{tax_label}。")
        print(f"含税开票价 ￥{price:,.2f}，购置税 ￥{tax:,.2f}，预留费用 ￥{reserve:,.2f}，合计 ￥{total:,.2f}。")
        status = "剩余" if difference >= 0 else "超出"
        print(f"预算 ￥{budget:,.2f}，{status} ￥{abs(difference):,.2f}。")
        return
    try:
        rows = list(shortlist(load_budget_catalog(historical_lafa5=args.historical_lafa5), args.budget, args.reserve, args.seats, args.tax,
                              invoice_date=args.invoice_date, powertrain=args.powertrain,
                              exact_seats=args.exact_seats))
    except (ValueError, InvalidOperation) as exc:
        parser.error(str(exc))
    print("指导价初筛。配置器入口与本地可交付性需分别核对。")
    if args.historical_lafa5:
        print("Lafa5 使用 2026-11-21 旧款快照。")
    else:
        print("Lafa5 使用 2026-11-27 上市版指导价；其他车系使用 2026-11-21 官网快照。")
    print(f"预算 ￥{args.budget:,.2f}，预留费用 ￥{args.reserve:,.2f}。")
    print(f"税口径：{TAX_MODES[args.tax][0]}。")
    print("预算余额已扣指导价、估算税额和预留费用；实际订单的选装与费用需另行核对。")
    if args.exact_seats is not None:
        print(f"座位筛选：仅 {args.exact_seats} 座。")
    elif args.seats is not None:
        print(f"座位筛选：至少 {args.seats} 座。")
    if args.powertrain:
        print(f"动力筛选：{args.powertrain}。")
    if args.invoice_date:
        print(f"预计开票日期：{args.invoice_date}。目录资格与电子减免税标识须另核。")
    confirmed = []
    order_pending = []
    unresolved = []
    for row in rows:
        trim = row[0]
        if seat_filter_active and trim.seats is None:
            unresolved.append(row)
        elif trim.has_configurator:
            confirmed.append(row)
        else:
            order_pending.append(row)
    for heading, group in (
        ("有官网选配入口，符合预算初筛（按指导价）", confirmed),
        ("预算内但订购待核（按历史指导价）", order_pending),
        ("预算内但座位待核", unresolved),
    ):
        if not group:
            continue
        print(heading)
        for trim, tax, balance, status in group:
            estimated_total = args.budget - balance
            print(f"{trim.model}\t{trim.name}\t车价 ￥{trim.price:,}\t税 ￥{tax:,.2f}\t"
                  f"合计 ￥{estimated_total:,.2f}\t剩余 ￥{balance:,.2f}\t{status}\t{trim.source}")
    if not confirmed:
        print("本次预算内没有同时满足已核筛选条件且有官网选配入口的版型。")



if __name__ == "__main__":
    main()
