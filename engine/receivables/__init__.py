import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from close import Close, day, money, normalize
from engine.base import Fact, Flag, load_close


INVOICE_REF = re.compile(r"(?<![\w-])LCR-\d+(?![\w-])")
ZERO = Decimal("0.00")


@dataclass
class Invoice:
    number: str
    issued: date
    gross: Decimal
    source: str
    receipts: dict[str, Decimal] = field(default_factory=dict)

    @property
    def outstanding(self) -> Decimal:
        return self.gross - sum(self.receipts.values(), ZERO)


def _cafe_terms(close: Close) -> dict[str, tuple[str, int, str]]:
    cafes = {}
    columns = None
    for row, ref in close.workbook["Cafes"]:
        if "Cafe Name" in row and "Terms (Days)" in row:
            columns = row.index("Cafe Name"), row.index("Terms (Days)")
        elif columns and row[columns[0]]:
            name = row[columns[0]]
            terms = row[columns[1]]
            if type(terms) is not int or terms < 0:
                raise ValueError(f"Invalid workbook payment terms for {name}")
            cafes[normalize(name)] = name, terms, ref
    if not cafes:
        raise ValueError("No cafe payment terms in the Cafes workbook tab")
    return cafes


def _cafe_invoices(close: Close, cafes: dict[str, tuple[str, int, str]]) -> dict[str, list[Invoice]]:
    invoices = defaultdict(list)
    folder = (close.root / "sales-invoices").relative_to(close.data)
    for ref, (file, locator, page) in close.records.items():
        if Path(file).parent != folder or locator != "page 1":
            continue
        customer = re.search(r"^BILL TO\s*\n(?:PAYMENT DETAILS\s*\n)?([^\n]+)", page, re.M)
        if not customer:
            raise ValueError(f"No billed customer in {file}")
        cafe = normalize(customer[1])
        if cafe not in cafes:
            continue
        number = re.search(r"^Number\s+(\S+)", page, re.M)[1].upper()
        issued = day(re.search(r"^Date\s+(\S+)", page, re.M)[1])
        if close.start <= issued <= close.end:
            gross = money(re.search(r"^Total (?:Due|Payable)\s+£([\d,.]+)", page, re.M)[1])
            invoices[cafe].append(Invoice(number, issued, gross, ref))
    return invoices


def _unique_allocation(invoices: list[Invoice], amount: Decimal) -> tuple[Invoice, ...]:
    # None marks subtotals with multiple possible allocations.
    subtotals: dict[Decimal, tuple[Invoice, ...] | None] = {ZERO: ()}
    for invoice in invoices:
        balance = invoice.outstanding
        if not ZERO < balance <= amount:
            continue
        for subtotal, matched in list(subtotals.items()):
            total = subtotal + balance
            if total <= amount:
                subtotals[total] = None if total in subtotals or matched is None else (*matched, invoice)
    return subtotals.get(amount) or ()


def _apply_receipts(close: Close, invoices: dict[str, list[Invoice]]) -> None:
    by_number = {}
    for rows in invoices.values():
        for invoice in rows:
            if invoice.number in by_number:
                raise ValueError(f"Duplicate cafe invoice number: {invoice.number}")
            by_number[invoice.number] = invoice
    remittances = {f"{cafe}_remittance": rows for cafe, rows in invoices.items()}
    for paid, description, amount, ref in sorted(close.bank, key=lambda row: row[0]):
        if not close.start <= paid <= close.end or amount <= ZERO:
            continue
        numbers = set(INVOICE_REF.findall(description.upper()))
        if len(numbers) == 1:
            invoice = by_number.get(next(iter(numbers)))
            if invoice and invoice.issued <= paid and invoice.outstanding > ZERO:
                invoice.receipts[ref] = min(amount, invoice.outstanding)
        elif not numbers and (rows := remittances.get(normalize(description))):
            candidates = [invoice for invoice in rows if invoice.issued <= paid]
            for invoice in _unique_allocation(candidates, amount):
                invoice.receipts[ref] = invoice.outstanding


def _balance_expression(invoices: list[Invoice], positions: dict[str, int]) -> str:
    gross = " + ".join(f"r{positions[invoice.source]}.gross" for invoice in invoices)
    receipts = dict.fromkeys(ref for invoice in invoices for ref in invoice.receipts)
    return gross + "".join(f" - r{positions[ref]}.bank_amount" for ref in receipts)


def build_receivables(close: Close | None = None) -> tuple[list[Fact], list[Flag]]:
    """Return cafe receivables for the supplied Close period, as of its end date."""
    if close is None:
        close = load_close("open")
    cafes = _cafe_terms(close)
    invoices = _cafe_invoices(close, cafes)
    _apply_receipts(close, invoices)
    bank_amounts = {ref: amount for _, _, amount, ref in close.bank}
    facts: list[Fact] = []
    flags: list[Flag] = []
    cutoff = close.end.isoformat()
    cohort = f"Invoices dated {close.start.isoformat()} through {cutoff}; no opening balance."
    allocation = (
        " Apply positive bank credits through the cutoff by a single invoice reference, capped at the invoice "
        "balance. For a named cafe remittance without a reference, apply only a unique exact sum of open "
        "invoice balances on its bank date."
    )
    for cafe, (name, terms, terms_ref) in cafes.items():
        rows = invoices.get(cafe, [])
        unpaid = [invoice for invoice in rows if invoice.outstanding > ZERO]
        current = [invoice for invoice in unpaid if invoice.issued + timedelta(days=terms) >= close.end]
        overdue = [invoice for invoice in unpaid if invoice.issued + timedelta(days=terms) < close.end]
        invoiced = sum((invoice.gross for invoice in rows), ZERO)
        applied = defaultdict(Decimal)
        for invoice in rows:
            for ref, amount in invoice.receipts.items():
                applied[ref] += amount
        received = sum(applied.values(), ZERO)
        outstanding = sum((invoice.outstanding for invoice in unpaid), ZERO)
        overdue_amount = sum((invoice.outstanding for invoice in overdue), ZERO)
        oldest = min(unpaid, key=lambda invoice: invoice.issued, default=None)
        invoice_refs = [invoice.source for invoice in rows]
        refs = [terms_ref, *invoice_refs, *applied]
        positions = {ref: index for index, ref in enumerate(refs, 1)}
        age = (close.end - oldest.issued).days if oldest else 0
        age_method = f"days: {cutoff} - r{positions[oldest.source]}.date" if oldest else "No open invoice."
        full_receipts = all(amount == bank_amounts[ref] for ref, amount in applied.items())
        invoice_method = f"calc: sum(gross) # {cohort}" if rows else f"{cohort} No cafe invoices."
        receipt_method = f"{cohort} Sum applied GBP credits.{allocation}"
        if applied and full_receipts:
            bank_sum = " + ".join(f"r{positions[ref]}.bank_amount" for ref in applied)
            receipt_method = f"calc: {bank_sum} # {cohort}{allocation}"
        open_balance = _balance_expression(unpaid, positions)
        if not open_balance and rows and full_receipts:
            open_balance = _balance_expression(rows, positions)
        balance_method = f"{cohort} Gross invoiced less applied credits.{allocation}"
        if open_balance:
            balance_method = f"calc: {open_balance} # {balance_method}"
        overdue_method = (
            f"{cohort} Open balances less current open balances; current means not past the workbook Cafes terms."
        )
        if open_balance:
            current_balance = _balance_expression(current, positions)
            overdue_expression = f"({open_balance}) - ({current_balance})" if current else open_balance
            overdue_method = f"calc: {overdue_expression} # {overdue_method}{allocation}"
        key = f"receivables.{cafe}.{cutoff}"
        for metric, label, value, unit, sources, method in (
            ("invoiced", "gross invoiced", invoiced, "GBP", invoice_refs or [terms_ref], invoice_method),
            ("received", "receipts applied", received, "GBP", refs, receipt_method),
            ("outstanding", "outstanding", outstanding, "GBP", refs, balance_method),
            ("days-outstanding", "age of oldest open invoice", age, "days", refs, age_method),
            ("overdue", "overdue", overdue_amount, "GBP", refs, overdue_method),
        ):
            facts.append(Fact(id=f"{key}.{metric}", label=f"{name}: {label}", period=cutoff,
                              value=value, unit=unit, sources=sources, method=method))
        if overdue:
            numbers = ", ".join(invoice.number for invoice in overdue)
            flags.append(Flag(key=f"{key}.overdue", title=f"{name}: overdue invoices",
                              detail=(f"£{overdue_amount:,.2f} remains past the workbook's {terms}-day terms "
                                      f"at {cutoff} ({numbers}). Maya: have any of these invoices since been paid?"),
                              sources=refs, priority="Review", decision="pending"))
    return facts, flags
