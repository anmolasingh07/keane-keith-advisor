import re
from collections import defaultdict
from datetime import timedelta
from itertools import combinations
from xml.etree import ElementTree

from close import Close, ZERO, day, money
from engine.base import Fact, Flag


UBL = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}


def _flag(key: str, title: str, detail: str, refs: list[str], *, priority: str = "Review") -> Flag:
    return Flag(key=f"advice_flags.{key}", title=title, detail=detail,
                sources=list(dict.fromkeys(refs)), priority=priority, decision="pending")


def _vat(close: Close) -> Flag | None:
    vat = {row[0]: (money(row[1]), ref) for row, ref in close.workbook.get("VAT", [])
           if isinstance(row[1], (int, float))}
    estimate = vat.get("Estimated Net VAT Due / (Refund)")
    market_estimate = vat.get("Output VAT - Saturday Market")
    if estimate is None or market_estimate is None:
        return None
    output, inputs = (close.entries.get(box, []) for box in (1, 4))
    signed_close = sum((row["amount"] for row in output), ZERO) - sum(
        (row["amount"] for row in inputs), ZERO)
    market = sum((row["amount"] for row in output if row["label"].startswith("Saturday market · ")), ZERO)
    if estimate[0] == signed_close and market_estimate[0] == market:
        return None
    box_five = close.return_boxes[4]
    estimate_direction = "reclaim" if estimate[0] < 0 else "payable"
    direction = "reclaim" if signed_close < 0 else "payable"
    refs = [estimate[1], market_estimate[1], *(ref for row in output + inputs for ref in row["refs"])]
    return _flag(
        "vat-estimate", "Maya's VAT estimate differs from the draft return",
        f"The workbook estimates £{abs(estimate[0]):,.2f} {estimate_direction} with "
        f"£{market_estimate[0]:,.2f} of market output VAT. Close includes £{market:,.2f} of "
        f"Saturday market output VAT and shows £{box_five:,.2f} {direction} in Box 5. "
        "Fiona, can you confirm the market hot-drink VAT treatment before sharing the draft?", refs,
    )


def _bluebell(close: Close) -> tuple[list[Fact], Flag] | None:
    ident = "BCI-5512"
    entries = close.entries.get(4, [])
    posted = [row for row in entries if row["label"] == ident]
    if len(posted) != 1:
        return None
    entry = posted[0]
    xml_path = close.root / "bills" / "e-invoices" / f"{ident}.xml"
    try:
        xml_text = xml_path.read_text(encoding="utf-8")
        xml = ElementTree.fromstring(xml_text)
    except (OSError, UnicodeError, ElementTree.ParseError):
        return None
    if xml.findtext("cbc:ID", namespaces=UBL) != ident or xml.findtext(
        "cbc:DocumentCurrencyCode", namespaces=UBL
    ) != "GBP":
        return None
    xml_vat = xml.findtext("cac:TaxTotal/cbc:TaxAmount", namespaces=UBL)
    xml_rate = xml.findtext("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory/cbc:Percent", namespaces=UBL)
    xml_total = xml.findtext("cac:LegalMonetaryTotal/cbc:PayableAmount", namespaces=UBL)
    if not (xml_vat and xml_rate and xml_total):
        return None
    try:
        vat, rate, xml_payable = map(money, (xml_vat, xml_rate, xml_total))
    except (ArithmeticError, ValueError):
        return None
    category = xml.findtext("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory/cbc:ID", namespaces=UBL)
    if vat != ZERO or rate != ZERO or category != "Z":
        return None

    reduction = entry["amount"]
    if reduction <= ZERO:
        return None
    payments = [(amount, ref) for _, _, amount, ref in close.bank
                if ref in entry["refs"] and amount < ZERO]
    if len(payments) != 1 or -payments[0][0] != xml_payable:
        return None
    xml_ref = close.source(xml_path, "whole file", xml_text)
    workbook_refs = [ref for tab, column in (("Costs", 3), ("Green coffee", 2))
                     for row, ref in close.workbook.get(tab, []) if row[column] == ident]
    precedent = [ref for ref, (file, locator, _) in close.records.items()
                 if file.endswith("/bluebell_coffee_imports_BCI-5478.pdf") and locator == "page 1"
                 and "Zero-rated green coffee beans (UK VAT Notice 701/14)" in close.records[ref][2]]
    precedent_detail = (
        " Bluebell's BCI-5478 PDF also states that green coffee is zero-rated under VAT Notice 701/14."
        if precedent else ""
    )
    reduction_text = f"{reduction:,.2f}".removesuffix(".00")
    flag = _flag(
        "bluebell-bci-5512-vat", "Bluebell BCI-5512 has conflicting VAT bills",
        f"Fiona: Do not reclaim £{reduction_text} on {ident}. "
        "Ask Bluebell for a corrected invoice matching their e-invoice. "
        f"The PDF bill is the basis for the disputed Box 4 input VAT. The Peppol e-invoice "
        f"{xml_path.name} shows zero-rated green coffee (category {category}, {rate.normalize():f}% VAT), "
        f"and its £{xml_payable:,.2f} total matches the bank payment.{precedent_detail}",
        entry["refs"] + [xml_ref, payments[0][1]] + workbook_refs + precedent, priority="Hold",
    )

    refs, terms = [], []
    rates = {ref for _, ref in close.rates.values()}
    for row in (entry, *(row for row in entries if row is not entry)):
        refs.append(row["refs"][0])
        term = f"r{len(refs)}.vat"
        rate = next((ref for ref in row["refs"] if ref in rates), None)
        if rate is not None:
            if rate not in refs:
                refs.append(rate)
            term = f"pennies({term} / r{refs.index(rate) + 1}.usd_per_gbp)"
        terms.append(term)
    if len(refs) == len(terms):
        expression = "sum(vat) - r1.vat"
    else:
        expression = " + ".join(terms) + f" - {terms[0]}"
    box_four = Fact(
        id="advice_flags.box4_excluding_bci_5512",
        label="Corrected Box 4 excluding Bluebell BCI-5512 VAT",
        period=f"{close.start:%Y-%m}/{close.end:%Y-%m}", unit="GBP",
        value=close.return_boxes[3] - reduction, sources=refs, method=f"calc: {expression}",
    )
    return [box_four, _corrected_box_five(close, box_four)], flag


def _corrected_box_five(close: Close, box_four: Fact) -> Fact:
    refs = list(box_four["sources"])
    terms = []
    for row in close.entries.get(1, []):
        market = row["label"].startswith("Saturday market · ")
        args = []
        for ref in row["refs"] if market else row["refs"][:1]:
            if ref not in refs:
                refs.append(ref)
            args.append(f"r{refs.index(ref) + 1}")
        terms.append(f"market_vat({', '.join(args)})" if market else f"{args[0]}.vat")
    output = " + ".join(terms) or "zero()"
    value = box_four["value"] - close.return_boxes[0]
    direction = "reclaim" if value > ZERO else "payable"
    return Fact(
        id="advice_flags.box5_excluding_bci_5512",
        label=f"Corrected Box 5 {direction} excluding Bluebell BCI-5512 VAT",
        period=box_four["period"], value=abs(value), unit="GBP", sources=refs,
        method=f'calc: abs(fact("{box_four["id"]}") - ({output}))',
    )


def _stripe(close: Close) -> Flag | None:
    start = close.end - timedelta(days=3)
    bank_dates = {ref: when for when, _, _, ref in close.bank}
    posted = {row["refs"][0] for row in close.entries.get(6, [])}
    payouts = {row["balance_transaction_id"]: (payout, ref)
               for payout in close.payouts for row, ref in payout["rows"]}
    groups = defaultdict(list)
    for ident, (row, ref) in close.activity.items():
        if ref not in posted or row["reporting_category"] != "charge" or not start <= day(row["created"]) <= close.end:
            continue
        payout, payout_ref = payouts.get(ident, (None, None))
        bank_ref = payout["bank"] if payout else None
        if bank_ref:
            when, timing = bank_dates[bank_ref], "bank credit"
        elif payout:
            when, timing = payout["date"], "payout report; bank credit not confirmed"
        elif row.get("available_on"):
            try:
                when = day(row["available_on"])
            except (TypeError, ValueError):
                continue
            timing = "available for payout; bank credit not confirmed"
        else:
            continue
        if when > close.end:
            groups[when, timing].append((row, [r for r in (ref, payout_ref, bank_ref) if r]))
    if not groups:
        return None
    detail, refs = [], []
    for (when, timing), rows in sorted(groups.items()):
        gross = sum((money(row["gross"]) for row, _ in rows), ZERO)
        net = sum((money(row["net"]) for row, _ in rows), ZERO)
        detail.append(f"£{gross:,.2f} in charges (£{net:,.2f} after fees) dated {start:%d %b}"
                      f"–{close.end:%d %b}: {when:%d %b %Y} ({timing}).")
        refs.extend(ref for _, sources in rows for ref in sources)
    return _flag(
        "stripe-cutoff", "Quarter-end Stripe sales and December cash timing",
        " ".join(detail) + " Fiona, can you confirm the settlement date for the cash bridge?", refs,
    )


def _invoice_refs(close: Close) -> dict[str, str]:
    return {match[1].upper(): ref for ref, (file, locator, _) in close.records.items()
            if (match := re.search(r"/sales-invoices/(LCR-\d+)\.pdf$", file, re.I))
            and locator in {"", "page 1"}}


def _sequence(invoices: dict[str, str]) -> Flag | None:
    before, missing, after = "LCR-1246", "LCR-1247", "LCR-1248"
    if missing in invoices or before not in invoices or after not in invoices:
        return None
    return _flag(
        "missing-lcr-1247", "Invoice LCR-1247 missing from the sales invoice sequence",
        f"The available invoice files jump from {before} to {after}. "
        f"Maya, what happened to {missing}?", [invoices[before], invoices[after]],
    )


def _overdue(close: Close, invoices: dict[str, str]) -> list[Flag]:
    cafes = {row[0]: (row[3], ref) for row, ref in close.workbook.get("Cafes", [])
             if isinstance(row[3], int)}
    balances = defaultdict(dict)
    for row, ref in close.workbook.get("Sales", []):
        ident, invoice_date, cafe, currency, _, _, gross, *_ = row
        if cafe not in cafes or currency != "GBP" or ident not in invoices:
            continue
        issued = day(invoice_date)
        if close.start <= issued <= close.end:
            balances[cafe][ident] = (issued, money(gross), ref)

    credits = [(when, label.upper(), amount, ref) for when, label, amount, ref in close.bank
               if close.start <= when <= close.end and amount > 0]
    statement_ends = {}
    for when, _, _, ref in sorted(close.bank, key=lambda line: line[0]):
        if close.start <= when <= close.end:
            statement_ends[close.records[ref][0]] = ref
    results = []
    for cafe, sales in sorted(balances.items()):
        terms, terms_ref = cafes[cafe]
        open_items = {}
        for ident, (issued, gross, ref) in sales.items():
            matched = [(amount, bank_ref) for when, label, amount, bank_ref in credits
                       if when >= issued and re.search(rf"(?<![\w-]){re.escape(ident)}(?![\w-])", label)]
            balance = gross - sum((amount for amount, _ in matched), ZERO)
            if balance > 0:
                open_items[ident] = (issued, balance, ref, [bank_ref for _, bank_ref in matched])
        for when, label, amount, _ in credits:
            if label != f"{cafe.upper()} REMITTANCE":
                continue
            eligible = [ident for ident, (issued, _, _, _) in open_items.items() if issued <= when]
            allocations = (ids for count in range(1, len(eligible) + 1) for ids in combinations(eligible, count)
                           if sum((open_items[ident][1] for ident in ids), ZERO) == amount)
            allocation = next(allocations, None)
            if allocation and next(allocations, None) is None:
                for ident in allocation:
                    del open_items[ident]
        lines, refs = [], [terms_ref]
        for ident, (issued, balance, ref, matched) in sorted(open_items.items()):
            due = issued + timedelta(days=terms)
            if due >= close.end:
                continue
            lines.append(f"{ident}: £{balance:,.2f} unmatched, due {due:%d %b %Y}")
            refs.extend([ref, invoices[ident], *matched])
        if lines:
            key = re.sub(r"[^a-z0-9]+", "-", cafe.lower()).strip("-")
            results.append(_flag(
                f"overdue-{key}", f"Overdue café invoices to confirm: {cafe}",
                f"As of {close.end:%d %b %Y}, on {terms}-day workbook terms, the available bank credits "
                f"do not fully cover: {'; '.join(lines)}. Maya, can you confirm the outstanding balance?",
                refs + list(statement_ends.values()),
            ))
    return results


def build(close: Close) -> tuple[list[Fact], list[Flag]]:
    if close.period != "open":
        return [], []
    invoices = _invoice_refs(close)
    facts = []
    flags = [flag for flag in (_vat(close), _stripe(close), _sequence(invoices)) if flag is not None]
    if bluebell := _bluebell(close):
        facts, flag = bluebell
        flags.append(flag)
    return facts, flags + _overdue(close, invoices)


def build_flags(close: Close) -> list[Flag]:
    return build(close)[1]
