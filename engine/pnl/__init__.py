"""Monthly Larkhall management P&L."""

from collections import defaultdict
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal
from pathlib import PurePosixPath
import re
from typing import NamedTuple

from close import Close, day, money
from engine.base import Fact, Flag, load_close


CHANNELS = {
    "wholesale": ("Wholesale", "Sum VAT-exclusive domestic sales invoices by tax point."),
    "stripe": ("Stripe", "Sum GBP charges and signed refunds by activity date, before fees; exclude unresolved disputes."),
    "market": ("Market", "Sum TillPoint card and sourced cash takings by market day, less hot-drinks VAT."),
    "export": ("Halfmoon export", "Sum Halfmoon invoices by tax point, converted at the monthly HMRC rate; require the export waybill."),
}
COSTS = {
    "green_coffee": ("Green coffee purchases", "Sum VAT-exclusive supplier invoices by invoice date; convert USD at the invoice-month HMRC rate. Purchases are not stock-adjusted COGS."),
    "packaging": ("Packaging purchases", "Sum VAT-exclusive packaging and label bills and receipts by document date."),
    "payroll": ("Payroll (gross wages)", "Sum gross employee wages by pay month from the Wages tab; do not add employee deductions again. Employer costs are not included."),
    "rent": ("Premises rent", "Sum VAT-exclusive premises rent bills by invoice date; exclude maintenance recharges."),
    "loan_interest": ("Loan interest", "Sum interest only by scheduled due month, excluding principal."),
    "fx": ("Realized FX on green coffee", "By settlement month, subtract each booked sterling invoice value from the matched bank debit. Exclude separately posted bank fees; gains reduce costs."),
    "other": ("Other evidenced costs", "Sum other VAT-exclusive bills and receipts by document date, Stripe and TillPoint fees by activity date, and identifiable bank fees and stall pitch charges by bank date. Exclude capital purchases."),
}
GREEN_SUPPLIERS = {"Altiplano Coffee Traders", "Bluebell Coffee Imports Ltd", "Meridian Green Coffee"}
PACKAGING_SUPPLIERS = {
    "Northfold Labels", "Pressmark Packaging Ltd", "South London Packaging", "Vauxhall Packaging Co",
}
PACKAGING_ITEMS = re.compile(r"\b(?:packing tape|dispatch labels|mailer boxes)\b", re.I)
DOCUMENT_DATE = re.compile(r"^Date\s+(\S+)", re.M)


class Row(NamedTuple):
    amount: Decimal
    refs: list[str]
    expression: str | None


def _period(value) -> str:
    return day(value).isoformat()[:7]


def _document_period(content: str) -> str:
    return _period(DOCUMENT_DATE.search(content)[1])


def _refs(rows: Iterable[Row]) -> list[str]:
    return list(dict.fromkeys(ref for row in rows for ref in row.refs))


def _sum(rows: Iterable[Row]) -> Decimal:
    return sum((row.amount for row in rows), Decimal("0"))


def _method(added: list[Row], deducted: list[Row], refs: list[str], explanation: str) -> str:
    if any(row.expression is None for row in added + deducted):
        return explanation
    index = {ref: f"r{i}" for i, ref in enumerate(refs, 1)}

    def terms(rows: list[Row]) -> str:
        return " + ".join(row.expression.format(*(index[ref] for ref in row.refs)) for row in rows)

    expression = terms(added)
    if deducted:
        expression += f" - ({terms(deducted)})"
    return f"calc: {expression} # {explanation}"


def _document_row(amount: Decimal, refs: list[str], content: str) -> Row:
    expression = "pennies({0}.net / {1}.usd_per_gbp)" if re.search(r"^Currency\s+USD", content, re.M) else "{0}.net"
    return Row(amount, refs, expression)


def _settled_fx(period_close: Close, settlements: dict[str, tuple[str, Decimal]]) -> Iterable[tuple[str, Row]]:
    for entry in period_close.entries[7]:
        refs = entry["refs"]
        if len(refs) != 3 or refs[-1] not in settlements:
            continue
        file, _, content = period_close.records[refs[0]]
        if PurePosixPath(file).parent.name != "bills" or content.splitlines()[0].strip() not in GREEN_SUPPLIERS:
            continue
        if not re.search(r"^Currency\s+USD", content, re.M):
            continue
        month, debit = settlements[refs[-1]]
        yield month, Row(debit - entry["amount"], refs, "(-{2}.bank_amount - pennies({0}.net / {1}.usd_per_gbp))")


def _flag(key: str, title: str, question: str, refs: Iterable[str] = ()) -> Flag:
    return Flag(key=f"pnl.{key}", title=title, detail=question, sources=list(dict.fromkeys(refs)),
                priority="Review", decision="pending")


def build(close: Close | None = None) -> tuple[list[Fact], list[Flag]]:
    """Return open-quarter facts and flags; the caller writes combined engine outputs."""
    close = close if close is not None else load_close("open")
    if close.period != "open":
        raise ValueError("P&L requires the open Larkhall period")
    months = [f"{close.start.year}-{month:02d}" for month in range(close.start.month, close.end.month + 1)]
    revenue: dict[tuple[str, str], list[Row]] = defaultdict(list)
    costs: dict[tuple[str, str], list[Row]] = defaultdict(list)
    direct_costs: dict[tuple[str, str], list[Row]] = defaultdict(list)
    flags: list[Flag] = []
    activity = {ref: row for row, ref in close.activity.values()}
    bank_refs = {ref for _, _, _, ref in close.bank}
    posted: dict[str, Row] = {}

    for entry in close.entries[6]:
        refs = entry["refs"]
        file, _, content = close.records[refs[0]]
        folder = PurePosixPath(file).parent.name
        if refs[0] in activity:
            month, channel = _period(activity[refs[0]]["created"]), "stripe"
            row = Row(entry["amount"], refs[:1], "{0}.gross")
        elif entry["label"].startswith("Saturday market · "):
            month, channel = _period(entry["label"].rsplit(" · ", 1)[1]), "market"
            row = Row(entry["amount"], refs, None)
        elif folder == "sales-invoices":
            month = _document_period(content)
            channel = "export" if "Halfmoon Coffee Bar" in content else "wholesale"
            row = _document_row(entry["amount"], refs, content)
        else:
            continue
        revenue[month, channel].append(row)

    for entry in close.entries[7]:
        refs, label = entry["refs"], entry["label"]
        file, _, content = close.records[refs[0]]
        folder = PurePosixPath(file).parent.name
        kind, channel = "other", None
        if refs[0] in activity:
            month, channel = _period(activity[refs[0]]["created"]), "stripe"
            row = Row(entry["amount"], refs[:1], "{0}.fee")
        elif label.startswith("TillPoint fee · "):
            month, channel = _period(label.rsplit(" · ", 1)[1]), "market"
            card = [ref for ref in refs if ref not in bank_refs]
            settlements = [ref for ref in refs if ref in bank_refs]
            expression = None
            if len(settlements) == 1:
                takings = " + ".join(f"{{{i}}}.net_sales" for i in range(len(card)))
                expression = f"({takings} - {{{len(card)}}}.bank_amount)"
            row = Row(entry["amount"], card + settlements, expression)
        elif folder in {"bills", "receipts"}:
            month = _document_period(content)
            supplier = content.splitlines()[0].strip()
            row = _document_row(entry["amount"], refs, content)
            posted[label] = row
            if supplier in GREEN_SUPPLIERS:
                kind = "green_coffee"
            elif supplier in PACKAGING_SUPPLIERS or (
                folder == "receipts" and supplier == "Supplies Online" and PACKAGING_ITEMS.search(content)
            ):
                kind = "packaging"
            elif supplier == "Stockwell Arches Ltd" and label.startswith("SA-RENT-"):
                kind = "rent"
            elif supplier == "Dashline Couriers" and "Halfmoon" in content:
                channel = "export"
            elif supplier == "Brewline Equipment Ltd" and "Cafe Espresso Machine" in content:
                channel = "wholesale"
            elif supplier == "Brewline Equipment Ltd" and "Industrial Bulk Grinder" in content:
                flags.append(_flag(f"{month}.depreciation", "Depreciation not sourced",
                                   "The grinder purchase is capital, not a running cost. Fiona: what depreciation should be recognized for this asset?", refs))
                continue
        else:
            continue
        costs[month, kind].append(row)
        if channel:
            direct_costs[month, channel].append(row)

    for when, label, amount, ref in close.bank:
        if not close.start <= when <= close.end or amount >= 0:
            continue
        month = _period(when)
        if label.endswith(" BRIXTON MARKET PITCH"):
            row = Row(-amount, [ref], "-{0}.bank_amount")
            costs[month, "other"].append(row)
            direct_costs[month, "market"].append(row)
        elif label == "MONTHLY ACCOUNT FEE" or label.startswith("INTL PAY FEE "):
            costs[month, "other"].append(Row(-amount, [ref], "-{0}.bank_amount"))

    settlements = {ref: (_period(when), -amount) for when, _, amount, ref in close.bank
                   if close.start <= when <= close.end and amount < 0}
    fx = list(_settled_fx(close, settlements))
    worked_only_refs = set()
    if (close.data / "worked-examples/larkhall/bank").is_dir():
        worked_fx = list(_settled_fx(load_close("worked", data=close.data), settlements))
        worked_only_refs.update(ref for _, row in worked_fx for ref in row.refs if ref not in close.records)
        fx.extend(worked_fx)
    for month, row in fx:
        costs[month, "fx"].append(row)

    for row, ref in close.workbook.get("Wages", []):
        if len(row) >= 6 and row[2] is not None and row[5] not in {None, "Pay Date"}:
            costs[_period(row[5]), "payroll"].append(Row(money(row[2]), [ref], "{0}.C"))

    loan_refs = defaultdict(list)
    unmatched_cards = defaultdict(list)
    green_tracker_refs = {row[2]: ref for row, ref in close.workbook.get("Green coffee", [])
                          if len(row) > 2 and row[2]}
    for row, ref in close.workbook.get("Costs", []):
        if len(row) < 4:
            continue
        when, _, kind, ident = row[:4]
        if kind == "Loan Repayment":
            loan_refs[_period(when)].append(ref)
        elif kind == "Card Spend" and ident not in posted:
            unmatched_cards[_period(when)].append(ref)
        elif kind == "Insurance":
            flags.append(_flag(f"{_period(when)}.insurance", "Insurance accrual not sourced",
                               "The tracker shows an annual premium, not the monthly expense. Fiona: what insurance accrual is supported by the policy?",
                               [ref]))
        elif kind == "Green Coffee" and ident in posted:
            price, refs, _ = posted[ident]
            tracker_vat = money(row[4])
            if money(row[5]) - tracker_vat != price or tracker_vat:
                evidence = refs + [ref]
                if ident in green_tracker_refs:
                    evidence.append(green_tracker_refs[ident])
                xml = close.root / "bills" / "e-invoices" / f"{ident}.xml"
                xml_evidence = (f" Compare `{xml.relative_to(close.data).as_posix()}` "
                                "(TaxTotal and LegalMonetaryTotal; not indexed by Close)."
                                if re.fullmatch(r"[A-Za-z0-9-]+", ident) and xml.is_file() else "")
                flags.append(_flag(f"{_period(when)}.{ident.lower()}", "Green coffee VAT treatment needs review",
                                   f"The Costs tab shows £{tracker_vat:,.2f} VAT on {ident}. The P&L includes only "
                                   f"the supplier PDF's £{price:,.2f} net.{xml_evidence} "
                                   "Fiona: which VAT treatment should apply to this invoice?",
                                   evidence))

    for issue in close.issues.values():
        if issue["title"] not in {"Invoice contains embedded instructions", "Document could not be posted"}:
            continue
        refs = issue["refs"]
        if any(PurePosixPath(close.records[ref][0]).parent.name in {"bills", "receipts"} for ref in refs):
            flags.append(_flag(f"cost.{issue['key']}", "Cost document not posted",
                               f"{issue['detail']} Fiona: what amount, if any, is supported for the P&L?", refs))

    facts: list[Fact] = []

    def emit(key: str, label: str, month: str, rows: list[Row], explanation: str,
             deducted: list[Row] | None = None) -> None:
        deducted = deducted if deducted is not None else []
        refs = _refs(rows + deducted)
        if worked_only_refs.intersection(refs):
            explanation += (" Opening invoice page refs resolve in Close(data, 'worked'); the rate, settlement "
                            "and current-quarter refs resolve in Close(data, 'open').")
        facts.append(Fact(id=f"pnl.{month}.{key}", label=label, period=month, value=_sum(rows) - _sum(deducted),
                          unit="GBP", sources=refs, method=_method(rows, deducted, refs, explanation)))

    for month in months:
        sales, expenses = [], []
        for channel, (label, method) in CHANNELS.items():
            rows = revenue[month, channel]
            attributable = direct_costs[month, channel]
            if rows:
                sales.extend(rows)
                emit(f"revenue.{channel}", f"{label} revenue", month, rows, method)
            else:
                flags.append(_flag(f"{month}.revenue.{channel}", f"{label} revenue not sourced",
                                   "No supported revenue was posted. Fiona: is there a missing sales source?"))
            if attributable:
                emit(f"direct_cost.{channel}", f"{label} directly traced costs", month,
                     attributable,
                     "Sum identifiable channel costs: payment fees, stall pitch charges, export freight or wholesale cafe machine servicing, as evidenced.")
            if rows:
                emit(f"contribution.{channel}", f"{label} revenue after directly traced costs", month,
                     rows,
                     "Subtract only other costs identifiable to this channel, if any. Shared costs and stock usage are not allocated; this is not channel profit.",
                     deducted=attributable)
        for kind, (label, method) in COSTS.items():
            rows = costs[month, kind]
            if rows:
                expenses.extend(rows)
                emit(f"cost.{kind}", label, month, rows, method)
            elif kind == "loan_interest":
                flags.append(_flag(f"{month}.cost.loan_interest", "Loan interest not sourced",
                                   "The repayment tracker does not split principal and interest. Fiona: can the loan schedule be made available as citable evidence?",
                                   loan_refs[month]))
            elif kind == "fx":
                continue
            else:
                flags.append(_flag(f"{month}.cost.{kind}", f"{label} not sourced",
                                   "No supported cost was posted. Fiona: is there a missing cost source?"))
        if costs[month, "payroll"]:
            flags.append(_flag(f"{month}.payroll_on_costs", "Employer payroll costs not sourced",
                               "The Wages tab provides gross wages only. Fiona: can the payroll summary confirm whether employer costs need adding?",
                               _refs(costs[month, "payroll"])))
        if unmatched_cards[month]:
            flags.append(_flag(f"{month}.card_receipts", "Tracker card spends not supported by posted receipts",
                               "These amounts were excluded rather than assumed to be business costs. Fiona: which lines have supporting business receipts?",
                               unmatched_cards[month]))
        if costs[month, "green_coffee"] or costs[month, "packaging"]:
            flags.append(_flag(f"{month}.inventory", "Stock usage not sourced",
                               "Coffee and packaging purchases are shown without stock adjustment. Fiona: what opening and closing stock evidence supports consumed costs?",
                               _refs(costs[month, "green_coffee"] + costs[month, "packaging"])))
        if sales:
            emit("revenue.total", "Total sourced revenue", month, sales,
                 "Sum the four sourced sales channels, net of VAT. Includes Close's market hot-drinks VAT calculation.")
        if expenses:
            emit("cost.total", "Total sourced costs before stock adjustments", month, expenses,
                 "Sum evidenced costs across the cost types. Exclude flagged unsupported amounts.")
        if sales and expenses:
            emit("result", "Provisional P&L before stock adjustments and unsupported costs", month,
                 sales,
                 "Subtract total sourced costs from total sourced revenue, including Close's market hot-drinks VAT. This is not final accrual profit.",
                 deducted=expenses)
    facts.extend(_quarter_facts(facts, months))
    return facts, flags


def _quarter_facts(facts: list[Fact], months: list[str]) -> list[Fact]:
    by_id = {fact["id"]: fact for fact in facts}
    first, last = months[0], months[-1]
    period = f"{first}/{last}"
    names = {channel: label for channel, (label, _) in CHANNELS.items()} | {"total": "Total sourced"}
    quarter: list[Fact] = []

    def add(key: str, label: str, value: Decimal, unit: str, inputs: list[str], expression: str,
            explanation: str) -> None:
        refs = list(dict.fromkeys(ref for fact_id in inputs for ref in by_id[fact_id]["sources"]))
        quarter.append(Fact(id=f"pnl.quarter.{key}", label=label, period=period, value=value, unit=unit,
                            sources=refs, method=f"calc: {expression} # {explanation}"))
        by_id[f"pnl.quarter.{key}"] = quarter[-1]

    def ref(fact_id: str) -> str:
        return f'fact("{fact_id}")'

    def percent(numerator: Decimal, denominator: Decimal) -> Decimal:
        return (numerator / denominator * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)

    for channel, name in names.items():
        monthly = [f"pnl.{month}.revenue.{channel}" for month in months]
        if not all(fact_id in by_id for fact_id in monthly):
            continue
        add(f"revenue.{channel}", f"{name} revenue, {first} to {last}",
            sum((by_id[fact_id]["value"] for fact_id in monthly), Decimal("0")), "GBP", monthly,
            " + ".join(map(ref, monthly)), "Sum the monthly sourced revenue facts, net of VAT.")
        start, end = by_id[monthly[0]]["value"], by_id[monthly[-1]]["value"]
        add(f"change.{channel}", f"{name} revenue change, {first} to {last}", end - start, "GBP",
            [monthly[-1], monthly[0]], f"{ref(monthly[-1])} - {ref(monthly[0])}",
            f"Subtract {first} revenue from {last} revenue.")
        add(f"growth.{channel}", f"{name} revenue growth, {first} to {last}", percent(end - start, start),
            "percent", [monthly[-1], monthly[0]],
            f"pennies(({ref(monthly[-1])} - {ref(monthly[0])}) / percent({ref(monthly[0])}))",
            f"Change from {first} to {last} as a percentage of {first} revenue, rounded half up to 2dp.")

    total = "pnl.quarter.revenue.total"
    if total in by_id:
        for channel, name in names.items():
            revenue = f"pnl.quarter.revenue.{channel}"
            if channel == "total" or revenue not in by_id:
                continue
            add(f"share.{channel}", f"{name} share of revenue, {first} to {last}",
                percent(by_id[revenue]["value"], by_id[total]["value"]), "percent", [revenue, total],
                f"pennies({ref(revenue)} / percent({ref(total)}))",
                "Channel quarter revenue as a percentage of total quarter revenue, rounded half up to 2dp.")
    return quarter


run = build
