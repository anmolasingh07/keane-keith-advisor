import re
from calendar import monthrange
from collections import defaultdict
from copy import copy
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from pypdf import PdfReader

from close import Close, ZERO, day, money
from engine.base import Fact, Flag, load_close


def field_ref(ref, name):
    return f"@{ref}.{name}"


def calc_method(expression, refs, explanation):
    positions = {ref: i for i, ref in enumerate(dict.fromkeys(refs), 1)}
    calculation = re.sub(r"@([a-f0-9]{20})", lambda match: f"r{positions[match[1]]}", expression)
    return f"calc: {calculation} # {explanation}"


@dataclass
class Total:
    value: Decimal = ZERO
    refs: list[str] = field(default_factory=list)
    terms: list[str] = field(default_factory=list)
    recomputable: bool = True

    def add(self, value, refs, expression=None):
        self.value += value
        self.refs.extend(refs)
        if expression:
            self.terms.append(f"({expression})")
        elif value:
            self.recomputable = False

    @property
    def expression(self):
        return " + ".join(self.terms) if self.recomputable else None


@dataclass(frozen=True)
class LoanPayment:
    payment: Decimal
    interest: Decimal
    capital: Decimal
    ref: str


@dataclass(frozen=True)
class Bridge:
    facts: list[Fact]
    flags: list[Flag]
    records: dict


def month(when):
    return when.isoformat()[:7]


def loan_payments(close):
    payments = {}
    for path in sorted((close.root / "loan").glob("Alderway_Loan_Schedule_*.pdf")):
        for page_number, page in enumerate(PdfReader(path).pages, 1):
            content = page.extract_text()
            for found in re.finditer(r"^(\d{2}/\d{2}/\d{4})[ \t]*\n"
                                     r"(?:[ \t]*£[\d,.]+[ \t]*\n){4}"
                                     r"[ \t]*£[\d,.]+", content, re.M):
                when = day(found[1])
                if not close.start <= when <= close.end:
                    continue
                opening, payment, interest, capital, closing = (
                    money(line) for line in found[0].splitlines()[1:]
                )
                period = month(when)
                if opening - capital != closing or interest + capital != payment or period in payments:
                    raise ValueError(f"Invalid or duplicate Alderway schedule row: {period}")
                ref = close.source(path, f"page {page_number}", content)
                payments[period] = LoanPayment(payment, interest, capital, ref)
    return payments


def record_fields(content):
    return dict(field.split(": ", 1) for field in content.split("  ·  ") if ": " in field)


GREEN_BILL = re.compile(r"\b(?:BCI|MGC|ACT)-[\d-]+\b")
SALES_INVOICE = re.compile(r"\bLCR-\d+\b")
FX_DOCUMENT = re.compile(r"^Currency\s+USD\b", re.M)
FX_FEE = re.compile(r"\bLESS (£?[\d.]+) FEE\b")
EQUIPMENT_ASSET = re.compile(r"\bIndustrial Bulk Grinder\s*\(Serial\b", re.I)
SUPPLIERS = ("VOLT & CO", "STOCKWELL ARCHES", "HARBOURSIDE INS", "BREWLINE EQUIPMENT",
             "KEANE & KEITH", "SOUTHBANK ROASTER", "MERTON HYGIENE", "PRESSMARK PACKAGING",
             "DASHLINE COURIERS", "NORTHFOLD LABELS")
BANK_REVIEW_LINES = (
    ("london_direct_card", "London Direct Online debit card payment",
     "Fiona: can Maya identify the London Direct Online purchase and provide its receipt?"),
    ("okonjo_transfer", "D Okonjo transfer (purpose unconfirmed)",
     "Fiona: what was the D Okonjo transfer for, and is there supporting evidence?"),
)


def classify(description, amount):
    title = description.upper()
    if amount > 0:
        if SALES_INVOICE.search(title) or "REMITTANCE" in title:
            return "customer_receipts"
        if title.startswith(("STRIPE", "TILLPOINT SETTLEMENT", "CASH DEPOSIT BRANCH MARKET")):
            return "platform_and_market"
    if amount < 0:
        if title == "HMRC VAT":
            return "vat_paid"
        if title.startswith("ALDERWAY BUSINESS FIN"):
            return "loan_payment"
        if title.startswith("INTL PAY FEE"):
            return "transfer_fees"
        if GREEN_BILL.search(title):
            return "green_suppliers"
        if title.startswith(SUPPLIERS):
            return "suppliers"
        if title == "HMRC PAYE NIC" or title.endswith(" SALARY"):
            return "payroll"
        if title == "MONTHLY ACCOUNT FEE" or (title.startswith("CARD ") and "BRIXTON MARKET PITCH" in title):
            return "direct_expenses"
        if title.startswith("THAMESIDE CARD SERVICES"):
            return "card_settlement"
        if title == "D OKONJO REF THANKS":
            return "okonjo_transfer"
        if title.startswith("CARD "):
            if title.endswith(" LONDON DIRECT ONLINE"):
                return "london_direct_card"
            return "debit_card"
        if title.startswith("CASH WITHDRAWAL"):
            return "cash_withdrawal"
    return "unidentified"


def entry_kind(close, entry):
    path, _, content = close.records[entry["refs"][0]]
    folder = Path(path).parent.name
    if folder == "stripe":
        return "platform", day(record_fields(content)["created"])
    if folder == "till":
        return "platform", day(entry["label"].rsplit(" · ", 1)[1])
    when = day(re.search(r"^Date\s+(\S+)", content, re.M)[1])
    if folder == "bills":
        if GREEN_BILL.fullmatch(entry["label"]):
            return "green", when
        if EQUIPMENT_ASSET.search(content):
            return "equipment", when
    return folder, when


def posted(close):
    ledger = defaultdict(lambda: defaultdict(Total))
    invoices, capital_bills = {}, {}
    vat = {entry["refs"][0]: entry["amount"] for box in (1, 4) for entry in close.entries[box]}
    for box in (1, 4, 6, 7):
        for entry in close.entries[box]:
            kind, when = entry_kind(close, entry)
            refs = entry["refs"]
            expression = None
            source_path, _, content = close.records[refs[0]]
            usd = FX_DOCUMENT.search(content) if kind != "platform" else None
            if kind != "platform":
                expression = field_ref(refs[0], "vat" if box in (1, 4) else "net")
                if usd:
                    expression = f"pennies({expression} / {field_ref(refs[1], 'usd_per_gbp')})"
            elif Path(source_path).parent.name == "stripe":
                expression = field_ref(refs[0], "gross" if box == 6 else "fee")
            else:
                operation = {1: "market_vat", 6: "market_net", 7: "market_fee"}[box]
                inputs = (refs if box != 7 else
                          [ref for ref in refs if Path(close.records[ref][0]).parent.name == "till"])
                expression = f"{operation}({', '.join(f'@{ref}' for ref in inputs)})"
            ledger[month(when)][box, kind].add(entry["amount"], refs, expression)
            if box in (6, 7) and kind in ("green", "sales-invoices"):
                vat_value = vat.get(refs[0], ZERO)
                if vat_value and usd:
                    expression += f" + pennies({field_ref(refs[0], 'vat')} / {field_ref(refs[1], 'usd_per_gbp')})"
                elif vat_value:
                    expression += f" + {field_ref(refs[0], 'vat')}"
                invoices[entry["label"]] = (entry["amount"] + vat_value, refs, expression)
            elif box == 7 and kind == "equipment":
                capital_bills[entry["label"]] = refs
    return ledger, invoices, capital_bills


def build_bridge(close: Close | None = None) -> Bridge:
    close = load_close("open") if close is None else close
    if close.period != "open":
        raise ValueError("The cash bridge needs the open September–November Close")
    worked = load_close("worked", data=close.data)
    _, prior_invoices, prior_capital = posted(worked)
    ledger, current_invoices, current_capital = posted(close)
    invoices = prior_invoices | current_invoices
    capital_bills = prior_capital | current_capital
    snapshot = copy(close)
    snapshot.records = worked.records | close.records
    capital_payments = {ref: refs[0] for refs in capital_bills.values() for ref in refs
                        if Path(snapshot.records[ref][0]).parent.name == "bank"}
    schedule = loan_payments(snapshot)
    facts, flags = [], []
    previous = None

    def fact(key, label, value, refs, method, unit="GBP"):
        facts.append(Fact(id=f"cash_bridge:{period}:{key}", label=label, period=period, value=value,
                          unit=unit, sources=list(dict.fromkeys(refs)), method=method))
        return value

    def flag(key, title, detail, refs):
        flags.append(Flag(key=f"cash_bridge:{period}:{key}", title=title,
                          detail=detail, sources=list(dict.fromkeys(refs)),
                          priority="Review", decision="pending"))

    bank = defaultdict(list)
    for when, title, amount, ref in sorted(close.bank, key=lambda row: row[0]):
        if when > close.end:
            continue
        fields = record_fields(close.records[ref][2])
        balance = money(fields["balance"])
        if when < close.start:
            previous = (balance, ref)
        else:
            bank[month(when)].append((title, amount, balance, ref))
    if previous is None:
        raise ValueError("The bank bridge needs the preceding statement closing balance")

    for month_number in range(close.start.month, close.end.month + 1):
        period = month(date(close.start.year, month_number, 1))
        lines = bank[period]
        if not lines:
            raise ValueError(f"No bank lines for {period}")
        opening, opening_ref = previous
        closing, closing_ref = lines[-1][2:]
        bank_refs = [line[3] for line in lines]
        boundaries = [opening_ref, closing_ref]
        last_day = monthrange(close.start.year, month_number)[1]
        month_end = date(close.start.year, month_number, last_day)
        bank_change_expression = f"{field_ref(closing_ref, 'balance')} - {field_ref(opening_ref, 'balance')}"
        movement = fact("bank_movement", "Change in bank cash", closing - opening,
                        boundaries, calc_method(bank_change_expression, boundaries, "Change in running balance."))
        fact("opening", "Opening bank balance", opening, [opening_ref],
             "calc: r1.balance # Prior statement's final Balance column.")
        fact("closing", f"Closing bank balance · {month_end}", closing, [closing_ref], "bank.month_end_balance")

        categories = defaultdict(Total)
        fx, transfer_fees = Total(), Total()
        running = opening
        previous_ref = opening_ref
        for title, amount, balance, ref in lines:
            category = classify(title, amount)
            supporting_refs = [ref]
            if category == "suppliers" and ref in capital_payments:
                category = "capital_spend"
                supporting_refs.append(capital_payments[ref])
            elif (category == "cash_withdrawal" and close.float_evidence
                  and "BRIXTON" in title and amount == Decimal("-300")):
                category = "market_float"
                supporting_refs.append(close.float_evidence)
            if category == "london_direct_card" and (note := close.notes.get("london-direct")):
                supporting_refs.append(note)
            fact(f"bank:{ref}", f"{category.replace('_', ' ').capitalize()} · {title}", amount, supporting_refs,
                 f"calc: r1.bank_amount # Signed bank movement classified as {category}.")
            if running + amount != balance:
                flag(f"balance:{ref}", "Bank running balance does not reconcile",
                     "Fiona: which statement line explains the difference from the previous balance plus this movement?",
                     [previous_ref, ref])
            running, previous_ref = balance, ref
            bank_amount = field_ref(ref, "bank_amount")
            if category not in ("customer_receipts", "green_suppliers"):
                categories[category].add(amount, supporting_refs, bank_amount)
                continue
            fee_match = FX_FEE.search(title)
            fee = money(fee_match[1]) if fee_match else ZERO
            settlement_expression = bank_amount
            if fee_match:
                fee_expression = field_ref(ref, "fx_fee")
                transfer_fees.add(-fee, [ref], f"-{fee_expression}")
                settlement_expression = f"{bank_amount} + {fee_expression}"
            match = (SALES_INVOICE if category == "customer_receipts" else GREEN_BILL).search(title)
            if match and match[0] in invoices:
                booked, refs, booked_expression = invoices[match[0]]
                if FX_DOCUMENT.search(snapshot.records[refs[0]][2]):
                    if amount < 0:
                        booked, booked_expression = -booked, f"-({booked_expression})"
                    fx.add(amount + fee - booked, [*refs, ref], f"{settlement_expression} - ({booked_expression})")
                    categories[category].add(booked, [ref, *refs], booked_expression)
                    continue
                elif category == "green_suppliers" and -amount != booked:
                    flag(f"bill:{ref}", f"{match[0]} bank payment differs from the bill",
                         f"Fiona: why does the bill total £{booked:,.2f} but the bank debit is £{-amount:,.2f}?",
                         [*refs, ref])
            categories[category].add(amount + fee, [ref], settlement_expression)

        classified = sum((amount for _, amount, _, _ in lines), ZERO)
        fact("bank_line_sum", "Net of classified bank lines", classified, bank_refs,
             "calc: sum(bank_amount) # Independent of the running balance.")
        reconciliation_refs = [opening_ref, *bank_refs]
        bank_amounts = " + ".join(field_ref(ref, "bank_amount") for ref in bank_refs)
        reconciliation_expression = f"{bank_change_expression} - ({bank_amounts})"
        fact("bank_reconciliation", "Bank reconciliation difference", movement - classified,
             reconciliation_refs,
             calc_method(reconciliation_expression, reconciliation_refs, "Balance movement less classified bank movements."))
        previous = (closing, closing_ref)

        posted_month = ledger[period]
        wages = Total()
        for row, ref in close.workbook.get("Wages", []):
            if isinstance(row[2], (int, float, Decimal)) and month(day(row[5])) == period:
                wages.add(money(row[2]), [ref], field_ref(ref, "C"))
        if not wages.refs:
            flag("payroll", "Gross payroll evidence is missing",
                 "Fiona: can you supply gross payroll for the month?", bank_refs)
        net_sales = [total for (box, _), total in posted_month.items() if box == 6]
        net_costs = [total for (box, kind), total in posted_month.items() if box == 7 and kind != "equipment"]
        vat_out = [total for (box, _), total in posted_month.items() if box == 1]
        vat_in = [total for (box, _), total in posted_month.items() if box == 4]
        profit = Total()
        for total in net_sales:
            profit.add(total.value, total.refs, total.expression)
        for total in [*net_costs, wages]:
            expression = f"-({total.expression})" if total.expression else None
            profit.add(-total.value, total.refs, expression)
        direct = categories["direct_expenses"]
        profit.add(direct.value, direct.refs, direct.expression)

        def line(key, label, method, *, plus=(), minus=()):
            value = sum((total.value for total in plus), ZERO) - sum((total.value for total in minus), ZERO)
            refs = [ref for total in (*plus, *minus) for ref in total.refs]
            if all(total.recomputable for total in (*plus, *minus)):
                terms = [f"({total.expression})" for total in plus if total.expression]
                terms += [f"-({total.expression})" for total in minus if total.expression]
                if terms:
                    method = calc_method(" + ".join(terms), refs, method)
            return fact(key, label, value, refs or bank_refs, method)

        components = [
            line("operating_profit", "Evidenced operating profit proxy",
                 "Close Box 6 net sales less supported Box 7 costs excluding evidenced capital equipment, gross "
                 "workbook wages, bank fees and market pitch debits. Before interest and depreciation; green "
                 "coffee purchases expensed without stock valuation.",
                 plus=(profit,)),
            line("debtors", "Customer debtor timing",
                 "Invoice customer receipts, including combined remittances, at booked GBP where matched, "
                 "less gross invoices dated this month. Positive means releases cash.",
                 plus=(categories["customer_receipts"],),
                 minus=(posted_month[6, "sales-invoices"], posted_month[1, "sales-invoices"])),
            line("settlement", "Stripe and market settlement timing / coverage",
                 "Stripe, TillPoint and market deposits less evidenced gross sales after processing fees; "
                 "includes incomplete settlement evidence, not an independently verified receivable.",
                 plus=(categories["platform_and_market"], posted_month[7, "platform"]),
                 minus=(posted_month[6, "platform"], posted_month[1, "platform"])),
            line("creditors", "Non-green creditor and payroll timing / coverage",
                 "Gross supported non-green bills and gross wages less supplier, payroll and PAYE bank debits. "
                 "Includes coverage differences, not an independently verified opening or closing creditor balance.",
                 plus=(posted_month[7, "bills"], posted_month[4, "bills"], wages,
                       categories["suppliers"], categories["payroll"])),
            line("vat_accrual", "VAT accrued on evidenced trading",
                 "Evidenced output VAT less evidenced input VAT; converts net trading amounts to gross.",
                 plus=vat_out, minus=vat_in),
            fact("vat_paid", "VAT paid to HMRC", categories["vat_paid"].value,
                 categories["vat_paid"].refs or bank_refs, "bank.vat_paid"),
            line("green_coffee", "Green coffee supplier timing",
                 "Gross supported green coffee bills less green supplier payments at booked GBP for matched "
                 "USD bills. Excludes FX, bank fees and stock valuation.",
                 plus=(posted_month[7, "green"], posted_month[4, "green"], categories["green_suppliers"])),
            line("fx", "Realised FX on matched USD invoices and bills",
                 "Signed GBP bank settlement before explicit fees less signed invoice value at its Close HMRC rate.",
                 plus=(fx,)),
            line("transfer_fees", "International transfer fees",
                 "Signed bank fee lines and fees explicitly deducted from Halfmoon receipts.",
                 plus=(transfer_fees, categories["transfer_fees"])),
            line("card", "Card and receipt timing / coverage",
                 "Gross evidenced receipts less debit-card purchases and credit-card repayments. Includes "
                 "missing receipts and statement timing; this is not a VAT claim or measured card liability.",
                 plus=(posted_month[7, "receipts"], posted_month[4, "receipts"],
                       categories["debit_card"], categories["card_settlement"])),
        ]
        if categories["capital_spend"].refs or posted_month[4, "equipment"].refs:
            components.append(line("capital_spend", "Capital equipment cash outflow",
                                   "Bank payment matched to the invoiced grinder, net of separately accrued input VAT.",
                                   plus=(categories["capital_spend"], posted_month[4, "equipment"])))
        if categories["market_float"].refs:
            components.append(line("market_float", "Transfer from bank to market float",
                                   "Cash withdrawal linked by Maya's transcript to stall change, not an expense.",
                                   plus=(categories["market_float"],)))
        for key, label, question in BANK_REVIEW_LINES:
            total = categories[key]
            if total.refs:
                components.append(line(key, label, "Signed bank debit; no expense or VAT treatment inferred.",
                                       plus=(total,)))
                flag(key, f"{label} needs review", question, total.refs)
        loan = schedule.get(period)
        paid = categories["loan_payment"]
        if loan and -paid.value == loan.payment:
            refs = [*paid.refs, loan.ref]
            inputs = ", ".join(f"@{ref}" for ref in refs)
            components.extend([
                fact("loan_interest", "Loan interest paid", -loan.interest, refs,
                     calc_method(f'loan_interest("{period}", {inputs})', refs, "Bank-matched Alderway interest.")),
                fact("loan_capital", "Loan capital repaid", -loan.capital, refs,
                     calc_method(f'loan_capital("{period}", {inputs})', refs, "Bank-matched Alderway principal.")),
            ])
        else:
            flag("loan", "Loan principal and interest could not be split",
                 "Fiona: can you reconcile the loan schedule to the bank repayment?", paid.refs or bank_refs)

        green_refs = posted_month[7, "green"].refs or bank_refs
        fact("stock", "Stock movement", "Not quantified", green_refs,
             "assumption: r1.stock_movement # Not quantified; purchases do not declare stock movement.",
             unit="status")
        flag("stock", "Stock evidence needed to finalise operating profit",
             "Fiona: what were the opening and closing inventory values for the month?", green_refs)
        unexplained = movement - sum(components, ZERO)
        unmodelled = [categories["unidentified"], categories["cash_withdrawal"]]
        if not loan or -paid.value != loan.payment:
            unmodelled.append(paid)
        explanation = ("Bank change less all quantified bridge lines; independently equals the unmodelled "
                       "bank lines plus any statement reconciliation difference.")
        if unexplained == movement - classified + sum((total.value for total in unmodelled), ZERO):
            terms = [total.expression for total in unmodelled if total.expression]
            expression = " + ".join([f"({reconciliation_expression})", *terms])
            refs = reconciliation_refs
            method = calc_method(expression, refs, explanation)
        else:
            refs = [ref for row in facts if row["period"] == period for ref in row["sources"]]
            method = "Bank change less all quantified bridge lines; not allocated to profit or working capital."
        if unexplained:
            fact("unexplained", "Unexplained / unmodelled cash movement", unexplained, refs, method)
        if unexplained or categories["unidentified"].refs or categories["cash_withdrawal"].refs:
            flag("unexplained", "Unexplained / unmodelled cash movement",
                 f"Fiona: what accounts for the remaining net movement ({unexplained:,.2f} GBP)?",
                 [ref for total in unmodelled for ref in total.refs] or refs)
    return Bridge(facts, flags, snapshot.records)
