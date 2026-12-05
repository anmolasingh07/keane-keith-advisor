"""Café receivables: match each sales-sheet invoice to a bank credit, then list overdue invoices.

The bank outranks Maya's "Paid?" column. A bank credit pays an invoice when its description quotes the
invoice number, or when it is a remittance whose email lists the invoice numbers and the same amount.
"""
import re
from datetime import timedelta
from decimal import Decimal
from email import policy
from email.parser import BytesParser

from close import day, money
from engine.base import Fact, Flag, load_close
from engine.cash_bridge import bank_rows

PERIOD = "2026-09/2026-11"
INV = re.compile(r"LCR-\d{4}")


def _table(close, sheet, header):
    rows = close.workbook[sheet]
    names = rows[header - 1][0]
    return [(dict(zip(names, row)), ref) for row, ref in rows[header:] if any(v is not None for v in row)]


def _remittances(close):
    found = []
    for path in sorted((close.root / "email").glob("*remittance*.eml")):
        mail = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        body = mail.get_body(preferencelist=("plain",))
        text = body.get_content() if body else ""
        amount = re.search(r"£([\d,]+\.\d{2})", text)
        if amount and INV.search(text):
            ref = close.source(path, "plain-text body", f"{mail['Subject']}\n\n{text}")
            found.append((money(amount[1]), INV.findall(text), ref))
    return found


def match(close):
    remits = _remittances(close)
    paid = {}
    for r in bank_rows(close):
        if r["amount"] <= 0:
            continue
        invs, refs = INV.findall(r["desc"]), [r["ref"]]
        if not invs and "REMITTANCE" in r["desc"]:
            for amount, listed, ref in remits:
                if amount == r["amount"]:
                    invs, refs = listed, [r["ref"], ref]
        for inv in invs:
            paid.setdefault(inv, refs)
    return paid


def run(close=None):
    close = close or load_close()
    paid = match(close)
    terms = {v["Cafe Name"]: (int(v["Terms (Days)"] or 30), ref) for v, ref in _table(close, "Cafes", 3) if v.get("Cafe Name")}
    facts, flags, overdue = [], [], []
    for v, ref in _table(close, "Sales", 4):
        inv = v.get("Invoice No")
        if not inv or not INV.fullmatch(str(inv)):
            continue
        is_paid = inv in paid
        if (v.get("Paid?") == "Paid") != is_paid:
            said = v.get("Paid?") or "blank"
            truth = "a bank receipt" if is_paid else "no bank receipt"
            flags.append(Flag(key=f"receivables.sheet-vs-bank.{inv}", title=f"{inv}: sheet says {said}, bank shows {truth}",
                              detail=f"{v['Customer']} £{money(v['Gross']):,.2f}. The bank line wins. "
                                     f"Fiona: update Maya's Sales sheet for {inv}?",
                              sources=[ref] + paid.get(inv, []), priority="Review", decision="pending"))
        if is_paid or v["Currency"] != "GBP":
            continue
        days, term_ref = terms.get(v["Customer"], (30, None))
        due = day(v["Date"]) + timedelta(days=days)
        if due < close.end:
            overdue.append((inv, v, ref, term_ref, due))
    total = Decimal(0)
    for inv, v, ref, term_ref, due in overdue:
        gross = money(v["Gross"])
        total += gross
        facts.append(Fact(id=f"receivables.overdue.{inv}", label=f"{inv} {v['Customer']}, due {due:%d %b}",
                          period=PERIOD, value=gross, unit="GBP", sources=[ref] + ([term_ref] if term_ref else []),
                          method="Sales sheet gross; no matching bank credit by 30 Nov; due = invoice date + café terms."))
    facts.append(Fact(id="receivables.overdue-total", label="Overdue café invoices at 30 Nov 2026", period=PERIOD,
                      value=total, unit="GBP", sources=[s for f in facts for s in f["sources"]],
                      method="Sum of the overdue invoices above."))
    if overdue:
        flags.append(Flag(key="receivables.chase-overdue", title=f"£{total:,.2f} overdue from {len(overdue)} café invoices",
                          detail="No bank receipt past terms: " + ", ".join(i for i, *_ in overdue)
                                 + ". Maya: chase these this week?",
                          sources=[s for f in facts[:-1] for s in f["sources"]], priority="Review", decision="pending"))
    return facts, flags
