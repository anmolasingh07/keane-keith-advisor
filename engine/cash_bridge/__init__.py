"""Sep–Nov 2026 cash bridge: opening bank balance, grouped receipts and payments, closing balance.

Every group cites the bank rows it sums. The bridge must tie to the closing bank balance to the penny.
"""
from decimal import Decimal

from close import money
from engine.base import Fact, Flag, load_close

from .monthly import build_bridge

PERIOD = "2026-09/2026-11"
BANK_DIR = "clients/larkhall/bank/"


def _has(*words):
    return lambda r: any(w in r["desc"] for w in words)


RECEIPTS = [
    ("wholesale-cafes", "Wholesale café receipts", lambda r: r["type"] == "FPI"),
    ("export", "Export receipts (Halfmoon, USD)", _has("HALFMOON")),
    ("online-shop", "Online shop (Stripe payouts)", _has("STRIPE")),
    ("market", "Saturday market (TillPoint card + cash banked)", _has("TILLPOINT", "CASH DEPOSIT")),
    ("unclassified-receipts", "Unclassified bank receipts", lambda r: True),
]
ONE_OFFS = [
    ("grinder", "Espresso grinder (Brewline BE-4102)", _has("BE-4102")),
    ("insurance", "Annual insurance paid upfront (Harbourside)", _has("HARBOURSIDE")),
    ("vat-q2", "Prior-quarter VAT paid to HMRC", lambda r: r["desc"].startswith("HMRC VAT")),
]
PAYMENTS = [
    ("green-coffee", "Green coffee (Meridian, Altiplano, Bluebell incl. FX fees)", _has("MERIDIAN", "ALTIPLANO", "BLUEBELL")),
    ("staff", "Staff (salaries + PAYE/NIC)", _has("SALARY", "HMRC PAYE")),
    ("card", "Card spend (Thameside card bill + debit card)", lambda r: "THAMESIDE CARD" in r["desc"] or r["type"] == "DEB"),
    ("rent", "Rent (Stockwell Arches)", _has("STOCKWELL ARCHES")),
    ("operating", "Packaging, labels, couriers, parts, energy, hygiene",
     _has("PRESSMARK", "NORTHFOLD", "DASHLINE", "SOUTHBANK", "VOLT", "MERTON", "BREWLINE")),
    ("loan", "Loan repayments (Alderway)", _has("ALDERWAY")),
    ("accountancy", "Accountancy payments", _has("KEANE & KEITH")),
    ("bank-fees", "Monthly account fees", _has("MONTHLY ACCOUNT FEE")),
    ("cash-withdrawals", "Cash withdrawals", _has("CASH WITHDRAWAL")),
    ("okonjo-transfer", "D Okonjo transfer (purpose unconfirmed)", _has("D OKONJO")),
    ("unclassified-payments", "Unclassified bank payments", lambda r: True),
]


def _fields(content):
    return dict(part.split(": ", 1) for part in content.split("  ·  ") if ": " in part)


def bank_rows(close):
    rows = []
    for when, desc, amount, ref in close.bank:
        file, locator, content = close.records[ref]
        if file.startswith(BANK_DIR) and close.start <= when <= close.end:
            f = _fields(content)
            rows.append(dict(date=when, desc=desc, amount=amount, ref=ref, type=f.get("transaction_type", ""),
                             balance=money(f["balance"]), line=int(locator.split()[-1]), file=file))
    rows.sort(key=lambda r: (r["date"], r["file"], r["line"]))
    return rows


def _fact(key, label, value, refs, method):
    return Fact(id=f"cash_bridge.{key}", label=label, period=PERIOD, value=value, unit="GBP",
                sources=refs, method=method)


def run(close=None):
    close = close or load_close()
    rows = bank_rows(close)
    first, last = rows[0], rows[-1]
    opening = first["balance"] - first["amount"]
    facts = [_fact("opening", "Bank balance 31 Aug 2026", opening, [first["ref"]],
                   "calc: r1.balance - r1.bank_amount # Opening before the first September line.")]
    used = set()
    totals = {}
    for section, groups, sign in (("receipts", RECEIPTS, 1), ("one-offs", ONE_OFFS, -1), ("payments", PAYMENTS, -1)):
        for key, label, pred in groups:
            sel = [r for r in rows if r["ref"] not in used and r["amount"] * sign > 0 and pred(r)]
            if not sel:
                continue
            used.update(r["ref"] for r in sel)
            value = sum((r["amount"] for r in sel), Decimal(0))
            totals[section] = totals.get(section, Decimal(0)) + value
            facts.append(_fact(f"{section}.{key}", label, value, [r["ref"] for r in sel],
                               "calc: sum(bank_amount) # Sep–Nov bank lines matched by description."))
    for section, value in totals.items():
        facts.append(_fact(f"total.{section}", f"Total {section}", value,
                           [ref for f in facts if f["id"].startswith(f"cash_bridge.{section}.") for ref in f["sources"]],
                           f"calc: sum(bank_amount) # All bank lines in the {section} groups."))
    closing = opening + sum(totals.values(), Decimal(0))
    flags = []
    if closing != last["balance"]:
        flags.append(Flag(key="cash_bridge.does-not-tie", title="Cash bridge does not tie to the bank",
                          detail=f"Bridge gives £{closing:,.2f}; bank shows £{last['balance']:,.2f}. Fiona: which lines are missing?",
                          sources=[first["ref"], last["ref"]], priority="Hold", decision="pending"))
    facts.append(_fact("closing", "Bank balance 30 Nov 2026", last["balance"], [last["ref"]],
                       "calc: r1.balance # Last November running balance."))
    facts.append(_fact("movement", "Change in bank balance, Sep–Nov", last["balance"] - opening,
                       [first["ref"], last["ref"]],
                       "calc: r2.balance - (r1.balance - r1.bank_amount) # Closing less opening."))
    return facts, flags
